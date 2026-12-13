"""Regression: raw-SQL job claims must yield a dict payload on SQLite.

PostgreSQL returns the JSONB ``payload`` column as a dict; SQLite returns
JSON text. The worker claimed rows with raw SQL and immediately called
``payload.get(...)``, so every job on a local (SQLite) install — including
migrated ones — died with ``'str' object has no attribute 'get'`` before
any review stage ran. These tests exercise the real claim path on SQLite.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from unittest.mock import AsyncMock

import pytest_asyncio
from sqlalchemy import event as sa_event
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.queue.models import JobStatus, ReviewJob


@pytest_asyncio.fixture
async def claim_factory(tmp_path, monkeypatch):
    import app.queue.worker as worker_mod
    from app.db.base import Base

    path = tmp_path / "claim-payload.sqlite"
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{path}",
        connect_args={"check_same_thread": False, "timeout": 30},
    )

    @sa_event.listens_for(engine.sync_engine, "connect")
    def _configure(dbapi_connection, _record):
        import datetime as _dt

        dbapi_connection.create_function(
            "now", 0, lambda: _dt.datetime.now(UTC).isoformat()
        )

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    factory = async_sessionmaker(
        bind=engine, class_=AsyncSession, expire_on_commit=False, autoflush=False
    )
    monkeypatch.setattr("app.db.session.AsyncSessionLocal", factory)
    monkeypatch.setattr(worker_mod, "AsyncSessionLocal", factory)
    worker_mod._shutdown = False
    yield factory
    await engine.dispose()


async def _seed_queued_job(factory, payload: dict) -> uuid.UUID:
    job_id = uuid.uuid4()
    async with factory() as db:
        db.add(
            ReviewJob(
                id=job_id,
                repo_id=uuid.uuid4(),
                pr_number=0,
                head_sha="e" * 40,
                delivery_id=f"local-{job_id}",
                status=JobStatus.QUEUED,
                payload=payload,
                created_at=datetime.now(UTC),
            )
        )
        await db.commit()
    return job_id


async def test_claim_returns_dict_payload_on_sqlite(claim_factory):
    from app.queue import worker as worker_mod

    payload = {
        "_local": {"review_id": str(uuid.uuid4()), "execution_id": str(uuid.uuid4())},
        "pull_request": {"title": "t"},
    }
    job_id = await _seed_queued_job(claim_factory, payload)

    async with claim_factory() as db:
        claimed = await worker_mod._claim_next_job_locked(db)

    assert claimed is not None
    assert claimed[0] == job_id
    assert isinstance(claimed[5], dict), f"payload arrived as {type(claimed[5]).__name__}"
    assert claimed[5]["_local"] == payload["_local"]


async def test_process_job_accepts_json_text_payload(claim_factory, monkeypatch):
    """Rows produced before the claim fix (or by other raw producers) may
    still carry JSON text; process_job must normalize, not crash."""
    from app.queue import worker as worker_mod

    payload = {"_local": {"review_id": str(uuid.uuid4())}, "_lifecycle": {}}
    executed = AsyncMock(return_value=True)
    monkeypatch.setattr(worker_mod, "_execute_local_review", executed)

    row = (
        uuid.uuid4(),
        uuid.uuid4(),
        0,
        "e" * 40,
        "local-x",
        json.dumps(payload),
        0,
        datetime.now(UTC),
    )
    assert await worker_mod.process_job(row) is True
    executed.assert_awaited_once()
    # Downstream sees the normalized dict, not the raw text.
    assert isinstance(executed.await_args.args[0][5], dict)


def test_coerce_job_payload_shapes():
    from app.queue.worker import _coerce_job_payload

    assert _coerce_job_payload({"a": 1}) == {"a": 1}
    assert _coerce_job_payload('{"a": 1}') == {"a": 1}
    assert _coerce_job_payload("not json") == {}
    assert _coerce_job_payload('["x"]') == {}
    assert _coerce_job_payload(None) == {}
    assert _coerce_job_payload("") == {}


async def test_record_usage_accepts_string_ids(test_db):
    """Legacy usage rows were silently dropped on SQLite when callers
    passed id strings (the pipeline's api_key_id is a str)."""
    from app.services.token_manager import token_manager

    record = await token_manager.record_usage(
        test_db,
        user_id=str(uuid.uuid4()),
        provider="groq",
        model="groq/openai/gpt-oss-20b",
        input_tokens=3,
        output_tokens=2,
        input_cost_usd=0.0,
        output_cost_usd=0.0,
        feature="code_review",
        latency_ms=1.0,
        api_key_id=str(uuid.uuid4()),
        review_id=str(uuid.uuid4()),
    )
    assert record is not None
    assert isinstance(record.api_key_id, uuid.UUID)
