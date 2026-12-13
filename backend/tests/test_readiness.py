"""Readiness and storage-state authority.

``/readyz`` used to answer ``{"status": "ready"}`` from a bare ``SELECT 1``.
That is a connectivity probe, not a readiness probe: on the installation this
work started from it reported ready while every ``/api/v1/reviews`` request
returned 500 because ``review_executions.diff_text`` did not exist.

The other half is the storage state: ``DATABASE_URL`` alone must never decide
which backend a process is really using.
"""

from __future__ import annotations

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app import main as app_main
from app.core import config as config_module
from app.db import schema_sync
from app.db import session as db_session


@pytest.fixture
async def app_engine(tmp_path, monkeypatch):
    """Point the process at a disposable SQLite database for the duration."""
    path = tmp_path / "ready.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{path.as_posix()}")
    report = await schema_sync.sync_sqlite_schema(engine, backup=False)
    assert report.ok, report.problems

    saved = (db_session._engine, db_session._sessionmaker, dict(db_session._engine_state))
    db_session._engine = engine
    db_session._sessionmaker = async_sessionmaker(
        bind=engine, class_=AsyncSession, expire_on_commit=False
    )
    db_session._engine_state.update(
        backend="sqlite", source="local", degraded=False, reason="", schema=report, migrations=None
    )
    monkeypatch.setattr(config_module.settings, "DATABASE_URL", "", raising=False)

    yield path, engine

    schema_sync.forget_report(engine)
    await engine.dispose()
    db_session._engine, db_session._sessionmaker = saved[0], saved[1]
    db_session._engine_state.clear()
    db_session._engine_state.update(saved[2])


async def test_ready_when_the_schema_matches(app_engine):
    response = await app_main.readiness()
    assert isinstance(response, dict)
    assert response["status"] == "ready"
    assert response["schema"] == "current"
    assert response["backend"] == "sqlite"


async def test_not_ready_when_the_schema_is_out_of_date(app_engine):
    path, engine = app_engine
    import sqlite3

    connection = sqlite3.connect(str(path))
    connection.execute("ALTER TABLE review_executions DROP COLUMN diff_digest")
    connection.execute("ALTER TABLE review_executions DROP COLUMN diff_text")
    connection.commit()
    connection.close()
    schema_sync.forget_report(engine)
    db_session._engine_state["schema"] = None

    response = await app_main.readiness()
    # A 503 JSONResponse, not a dict.
    assert response.status_code == 503
    import json

    body = json.loads(response.body)
    assert body["status"] == "not_ready"
    assert body["reason"] == "out_of_date"
    assert body["schema"] == "out_of_date"
    assert any("diff_text" in item for item in body.get("schema_detail", []))


async def test_not_ready_when_an_essential_query_fails(app_engine, monkeypatch):
    """Schema looks fine, but the read the application needs still fails."""
    _path, _engine = app_engine

    async def broken_probe(*_args, **_kwargs):
        return schema_sync.ProbeResult(
            ok=False, checked=[], failures=[{"table": "review_executions", "error": "boom"}]
        )

    monkeypatch.setattr(schema_sync, "probe_essential_queries", broken_probe)
    monkeypatch.setattr(app_main.schema_sync, "probe_essential_queries", broken_probe)

    response = await app_main.readiness()
    assert response.status_code == 503
    import json

    body = json.loads(response.body)
    assert body["reason"] == "essential_query_failed"
    assert body["failing_tables"] == ["review_executions"]


async def test_not_ready_when_the_database_is_unreachable(app_engine, monkeypatch):
    def exploding_session():
        raise RuntimeError("connection refused")

    monkeypatch.setattr(app_main, "AsyncSessionLocal", exploding_session)

    response = await app_main.readiness()
    assert response.status_code == 503
    import json

    body = json.loads(response.body)
    assert body["reason"] == "database_unreachable"
    assert body["database"] == "disconnected"


async def test_not_ready_when_postgres_is_configured_but_not_selected(app_engine, monkeypatch):
    """A configured PostgreSQL and a SQLite engine must never look healthy."""
    monkeypatch.setattr(
        config_module.settings,
        "DATABASE_URL",
        "postgresql+asyncpg://user:secret@127.0.0.1:5432/revora",
        raising=False,
    )
    response = await app_main.readiness()
    assert response.status_code == 503
    import json

    body = json.loads(response.body)
    assert body["reason"] == "configured_database_not_selected"
    # The configured URL (with its password) never reaches the response.
    assert "secret" not in response.body.decode()


# ---------------------------------------------------------------------------
# No silent fallback
# ---------------------------------------------------------------------------
async def test_unreachable_configured_database_does_not_switch_to_sqlite(tmp_path, monkeypatch):
    from app.storage.local_workspace_store import local_data_dir

    await db_session.dispose_engine()
    monkeypatch.setattr(
        config_module.settings,
        "DATABASE_URL",
        "postgresql+asyncpg://user:secret@127.0.0.1:1/nothing",
        raising=False,
    )
    try:
        await db_session.get_engine_and_sessionmaker()
        state = db_session.engine_state()
        assert db_session.resolved_backend() == "postgresql"
        assert state["source"] == "configured"
        # Unreachable, and reported as such instead of quietly reading SQLite.
        assert state["degraded"] is True
        assert "postgres" in str(state["reason"]).lower()
        assert not (local_data_dir() / "revora.db").exists()
    finally:
        await db_session.dispose_engine()


async def test_empty_database_url_selects_the_local_workspace(tmp_path, monkeypatch):
    await db_session.dispose_engine()
    monkeypatch.setattr(config_module.settings, "DATABASE_URL", "", raising=False)
    try:
        await db_session.get_engine_and_sessionmaker()
        assert db_session.resolved_backend() == "sqlite"
        assert db_session.engine_state()["source"] == "local"
        # The embedded database is current, because startup upgraded it.
        assert db_session.engine_state()["schema"].ok is True
    finally:
        await db_session.dispose_engine()


async def test_dispose_clears_the_resolved_state():
    await db_session.dispose_engine()
    assert db_session.resolved_backend() is None
    assert db_session.engine_state()["degraded"] is False


def test_advisory_locks_are_postgresql_only():
    class _Sqlite:
        class dialect:
            name = "sqlite"

    class _Pg:
        class dialect:
            name = "postgresql"

    assert db_session.supports_advisory_locks(_Sqlite()) is False
    assert db_session.supports_advisory_locks(_Pg()) is True
    assert db_session.session_dialect(object()) == ""
