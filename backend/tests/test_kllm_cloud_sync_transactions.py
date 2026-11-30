"""Catalogue reconciliation owns its transaction (F-06).

Discovery can run inside a request that already holds pending chat writes or an
approval, so the catalogue sync must never commit or roll back the caller's
session. These tests use a disposable in-memory database for the sync itself;
the caller session (and its spies) is the assembled test fixture session.
"""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.core import config as config_module
from app.models.discovered_model import DiscoveredModel
from app.services import kllm_cloud_service as cloud

IDS = ("qwen3.8-27b", "kllm")


@pytest.fixture(autouse=True)
def _fresh_sync_state(monkeypatch):
    monkeypatch.setattr(cloud, "_synced_ids", ())
    monkeypatch.setattr(cloud, "_sync_lock", None)


async def _disposable_factory():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", poolclass=StaticPool)
    async with engine.begin() as conn:
        await conn.run_sync(DiscoveredModel.__table__.create)
    return engine, async_sessionmaker(engine, expire_on_commit=False)


async def _count_rows(factory) -> int:
    async with factory() as session:
        return await session.scalar(
            select(func.count()).select_from(DiscoveredModel)
        )


async def test_sync_commits_in_its_own_session(test_db, monkeypatch):
    engine, factory = await _disposable_factory()
    try:
        monkeypatch.setattr(cloud, "_catalog_session_factory", lambda: factory)

        async def forbidden(*_args, **_kwargs):
            raise AssertionError("catalogue sync touched the caller session")

        monkeypatch.setattr(test_db, "commit", forbidden)
        monkeypatch.setattr(test_db, "rollback", forbidden)

        await cloud._sync_catalog(IDS)

        assert cloud._synced_ids == IDS
        assert await _count_rows(factory) == len(IDS)
    finally:
        await engine.dispose()


async def test_sync_never_commits_pending_caller_work(test_db, monkeypatch):
    engine, factory = await _disposable_factory()
    try:
        monkeypatch.setattr(cloud, "_catalog_session_factory", lambda: factory)
        pending = DiscoveredModel(
            provider_slug="sentinel-provider",
            model_id="caller-pending",
            display_name="pending",
            raw_metadata={},
            last_synced_at=datetime.now(UTC),
        )
        test_db.add(pending)
        await test_db.flush()

        await cloud._sync_catalog(IDS)

        # The caller's uncommitted row is still pending in its own transaction,
        # and the sync wrote only to its own session.
        assert pending in test_db
        assert test_db.in_transaction()
        async with factory() as session:
            sentinel = await session.scalar(
                select(func.count())
                .select_from(DiscoveredModel)
                .where(DiscoveredModel.provider_slug == "sentinel-provider")
            )
            assert sentinel == 0
    finally:
        await engine.dispose()


async def test_sync_failure_leaves_the_caller_session_alone(test_db, monkeypatch):
    engine, factory = await _disposable_factory()

    class _FailingSession:
        def __init__(self, inner):
            self._inner = inner

        async def __aenter__(self):
            await self._inner.__aenter__()
            return self

        async def __aexit__(self, *exc):
            return await self._inner.__aexit__(*exc)

        def add(self, obj):
            self._inner.add(obj)

        async def execute(self, statement):
            return await self._inner.execute(statement)

        async def commit(self):
            raise RuntimeError("catalogue commit failed")

    def failing_factory():
        return _FailingSession(factory())

    try:
        monkeypatch.setattr(cloud, "_catalog_session_factory", lambda: failing_factory)

        async def forbidden(*_args, **_kwargs):
            raise AssertionError("catalogue sync touched the caller session")

        monkeypatch.setattr(test_db, "commit", forbidden)
        monkeypatch.setattr(test_db, "rollback", forbidden)

        with pytest.raises(RuntimeError, match="catalogue commit failed"):
            await cloud._sync_catalog(IDS)

        # Nothing advanced, so the next call retries instead of caching failure.
        assert cloud._synced_ids == ()
        assert await _count_rows(factory) == 0
    finally:
        await engine.dispose()


async def test_sync_retries_after_a_failed_commit(test_db, monkeypatch):
    engine, factory = await _disposable_factory()
    state = {"fail": True}

    class _FlakySession:
        def __init__(self, inner):
            self._inner = inner

        async def __aenter__(self):
            await self._inner.__aenter__()
            return self

        async def __aexit__(self, *exc):
            return await self._inner.__aexit__(*exc)

        def add(self, obj):
            self._inner.add(obj)

        async def execute(self, statement):
            return await self._inner.execute(statement)

        async def commit(self):
            if state["fail"]:
                raise RuntimeError("transient commit failure")
            return await self._inner.commit()

    def flaky_factory():
        return _FlakySession(factory())

    try:
        monkeypatch.setattr(cloud, "_catalog_session_factory", lambda: flaky_factory)
        with pytest.raises(RuntimeError):
            await cloud._sync_catalog(IDS)
        assert cloud._synced_ids == ()

        state["fail"] = False
        await cloud._sync_catalog(IDS)
        assert cloud._synced_ids == IDS
        assert await _count_rows(factory) == len(IDS)
    finally:
        await engine.dispose()


async def test_concurrent_syncs_write_the_catalogue_once(test_db, monkeypatch):
    import asyncio

    engine, factory = await _disposable_factory()
    try:
        monkeypatch.setattr(cloud, "_catalog_session_factory", lambda: factory)
        await asyncio.gather(cloud._sync_catalog(IDS), cloud._sync_catalog(IDS))
        assert cloud._synced_ids == IDS
        assert await _count_rows(factory) == len(IDS)
    finally:
        await engine.dispose()


async def test_snapshot_survives_a_sync_failure(test_db, monkeypatch):
    monkeypatch.setattr(config_module.settings, "KLLM_CLOUD_ENABLED", True, raising=False)
    monkeypatch.setattr(cloud, "is_configured", lambda: True)

    async def fake_provider_row(_db):
        return SimpleNamespace(is_managed=True, is_enabled=True, status="available")

    monkeypatch.setattr(cloud, "_provider_row", fake_provider_row)

    async def fake_raw(*, force: bool = False):
        return cloud._RawCatalog(
            ok=True,
            ids=IDS,
            fetched_at=1.0,
            fetched_at_dt=cloud.datetime.now(cloud.UTC),
        )

    async def failing_sync(_ids):
        raise RuntimeError("catalogue store unavailable")

    monkeypatch.setattr(cloud, "_read_raw", fake_raw)
    monkeypatch.setattr(cloud, "_sync_catalog", failing_sync)

    snapshot = await cloud.get_snapshot(test_db)

    # The snapshot still reports the live catalogue and reachability; only the
    # local reconciliation is skipped and will be retried next time.
    assert snapshot.reachable is True
    assert snapshot.catalog_ids == IDS
    assert {model.model_id for model in snapshot.models} == set(IDS)

