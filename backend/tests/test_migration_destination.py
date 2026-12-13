"""Destination schema preparation and application-level read verification.

A migration that copies rows into a destination whose schema is behind is not a
migration: it is a data loss that reports success. These tests pin the two
guards that prevent it:

* the destination schema is brought to the current version *before* any row is
  written (``ensure_sqlite_schema`` -> ``schema_sync.sync_sqlite_schema``);
* after the copy the application must be able to read every migrated table
  through its own models, which is what ``review_executions.diff_text`` broke.

Every fixture is a disposable database under ``tmp_path`` plus the workspace
directory isolated by ``conftest.py``; nothing touches a real installation.
"""

from __future__ import annotations

import sqlite3
import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models  # noqa: F401 - register every table
from app.db import schema_sync
from app.db.base import Base
from app.models.execution import ReviewExecution
from app.models.github import PullRequest, Repository
from app.models.review import Review
from app.models.user import User
from app.storage import json_pg_migrate, relational_migrate


def _now() -> datetime:
    return datetime.now(UTC)


async def _populated_source(tmp_path, *, name: str = "source.db"):
    """A Revora schema with one of everything a review path touches."""
    engine = create_async_engine(f"sqlite+aiosqlite:///{(tmp_path / name).as_posix()}")
    report = await schema_sync.sync_sqlite_schema(engine, backup=False)
    assert report.ok, report.problems

    factory = async_sessionmaker(engine, expire_on_commit=False)
    user_id, repo_id, pr_id, review_id, execution_id = (
        uuid.uuid4() for _ in range(5)
    )
    async with factory() as session:
        session.add(User(id=user_id, name="Ada", email="ada@example.com", github_id=4242))
        session.add(
            Repository(
                id=repo_id,
                owner_id=user_id,
                source_kind="github",
                name="revora",
                full_name="ada/revora",
            )
        )
        session.add(
            PullRequest(
                id=pr_id,
                repo_id=repo_id,
                pr_number=7,
                title="Fix the thing",
                author="ada",
                head_sha="a" * 40,
                base_branch="main",
                head_branch="fix",
            )
        )
        session.add(Review(id=review_id, pr_id=pr_id, status="completed"))
        session.add(
            ReviewExecution(
                id=execution_id,
                review_id=review_id,
                execution_number=1,
                trigger="webhook",
                source="github",
                status="completed",
                summary="one finding",
                diff_text="diff --git a/x.py b/x.py",
                diff_digest="0" * 64,
            )
        )
        await session.commit()
    return engine, {
        "user_id": user_id,
        "repo_id": repo_id,
        "pr_id": pr_id,
        "review_id": review_id,
        "execution_id": execution_id,
    }


async def _drop_columns(path: str) -> None:
    with sqlite3.connect(path) as connection:
        connection.execute("ALTER TABLE review_executions DROP COLUMN diff_digest")
        connection.execute("ALTER TABLE review_executions DROP COLUMN diff_text")
        connection.commit()


# ---------------------------------------------------------------------------
# Destination preparation
# ---------------------------------------------------------------------------
async def test_destination_schema_is_prepared_before_a_copy(tmp_path):
    destination_url = f"sqlite+aiosqlite:///{(tmp_path / 'dest.db').as_posix()}"
    destination = create_async_engine(destination_url)
    try:
        report = await relational_migrate.ensure_sqlite_schema(destination)
        assert report.ok
        # Simulate an older local installation: the two rrdiff001 columns gone.
        await destination.dispose()
        await _drop_columns(tmp_path / "dest.db")

        reopened = create_async_engine(destination_url)
        try:
            prepared = await relational_migrate.ensure_sqlite_schema(reopened)
            assert prepared.ok, prepared.problems
            assert any("diff_text" in item for item in prepared.added_columns)
            probe = await schema_sync.probe_essential_queries(reopened)
            assert probe.ok, probe.failures
        finally:
            await reopened.dispose()
    finally:
        pass


async def test_copy_all_refuses_an_out_of_date_destination(tmp_path):
    """The copy fails closed *before* writing, and says what is missing."""
    source, _ids = await _populated_source(tmp_path, name="src.db")
    destination_path = tmp_path / "stale.db"
    destination = create_async_engine(f"sqlite+aiosqlite:///{destination_path.as_posix()}")
    try:
        await schema_sync.sync_sqlite_schema(destination, backup=False)
        await destination.dispose()
        await _drop_columns(destination_path)
        stale = create_async_engine(f"sqlite+aiosqlite:///{destination_path.as_posix()}")
        try:
            # ``allow_upgrade`` is off here on purpose: assert_compatible must
            # report, not silently repair, when the caller asked it not to.
            with pytest.raises(schema_sync.SchemaIncompatibleError) as excinfo:
                await schema_sync.assert_compatible(stale, role="destination")
            assert "review_executions.diff_text" in str(excinfo.value)

            # And the real copier repairs it, because a SQLite destination is
            # allowed to be upgraded before rows are written.
            result = await relational_migrate.copy_all(
                source, stale, direction="sqlite->sqlite", conflict_policy="merge"
            )
            assert result.verified is True
            async with stale.connect() as connection:
                assert (
                    await connection.scalar(
                        select(func.count()).select_from(ReviewExecution)
                    )
                    == 1
                )
        finally:
            await stale.dispose()
    finally:
        await source.dispose()


async def test_copy_all_verifies_the_application_can_read_every_table(tmp_path):
    source, ids = await _populated_source(tmp_path, name="src2.db")
    destination = create_async_engine(
        f"sqlite+aiosqlite:///{(tmp_path / 'dest2.db').as_posix()}"
    )
    try:
        await relational_migrate.ensure_sqlite_schema(destination)
        result = await relational_migrate.copy_all(
            source, destination, direction="sqlite->postgres", conflict_policy="merge"
        )
        assert result.verified is True
        # Read the migrated execution back through the ORM, diff columns included.
        factory = async_sessionmaker(destination, expire_on_commit=False)
        async with factory() as session:
            execution = await session.get(ReviewExecution, ids["execution_id"])
            assert execution is not None
            assert execution.diff_text == "diff --git a/x.py b/x.py"
            assert execution.diff_digest == "0" * 64
    finally:
        await destination.dispose()
        await source.dispose()


# ---------------------------------------------------------------------------
# Full PostgreSQL -> SQLite restore against a stale local database
# ---------------------------------------------------------------------------
@pytest.mark.anyio
async def test_import_into_a_stale_local_database_restores_readable_rows(tmp_path):
    """The end-to-end shape of the reported bug.

    A previous PostgreSQL installation is exported into a local SQLite file
    that predates two model columns. Before the fix the restore either failed
    or produced a database the application could not read.
    """
    from app.storage.local_workspace_store import local_database_url

    source, ids = await _populated_source(tmp_path, name="remote.db")

    local_path = tmp_path / "workspace.db"
    local = create_async_engine(f"sqlite+aiosqlite:///{local_path.as_posix()}")
    try:
        await schema_sync.sync_sqlite_schema(local, backup=False)
    finally:
        await local.dispose()
    await _drop_columns(local_path)

    try:
        result = await json_pg_migrate.import_from_postgres(
            "postgresql://alice:secret@db.internal:5432/revora",
            engine_factory=lambda _url: source,
        )
    finally:
        await source.dispose()

    assert result.relational is not None
    assert result.relational["verified"] is True
    assert any("upgraded" in warning for warning in result.warnings)

    local = create_async_engine(local_database_url())
    try:
        probe = await schema_sync.probe_essential_queries(local)
        assert probe.ok, probe.failures
        factory = async_sessionmaker(local, expire_on_commit=False)
        async with factory() as session:
            assert await session.scalar(select(func.count()).select_from(User)) == 1
            execution = await session.get(ReviewExecution, ids["execution_id"])
            assert execution is not None
            assert execution.diff_text == "diff --git a/x.py b/x.py"
    finally:
        await local.dispose()


@pytest.mark.anyio
async def test_sqlite_to_postgres_upgrades_the_local_source_first(tmp_path):
    """A stale local source is upgraded so the copy moves the model's columns."""
    from app.storage.local_workspace_store import local_database_url

    local = create_async_engine(local_database_url())
    try:
        await schema_sync.sync_sqlite_schema(local, backup=False)
    finally:
        await local.dispose()

    local_path = local_database_url().split("///", 1)[1]
    await _drop_columns(local_path)

    destination_url = f"sqlite+aiosqlite:///{(tmp_path / 'pg-like.db').as_posix()}"
    destination = create_async_engine(destination_url)
    try:
        await schema_sync.sync_sqlite_schema(destination, backup=False)
    finally:
        await destination.dispose()

    result = await json_pg_migrate.migrate_sqlite_to_postgres(destination_url)
    # The local source was upgraded before anything was copied. (It holds no
    # rows here, so the copy itself is a no-op - the preparation is the point.)
    assert result.warnings and any("upgraded" in warning for warning in result.warnings)


# ---------------------------------------------------------------------------
# Round trip
# ---------------------------------------------------------------------------
@pytest.mark.anyio
async def test_round_trip_preserves_rows_columns_and_relationships(tmp_path):
    """SQLite -> (relational copy) -> SQLite -> back again, with no loss."""
    first, ids = await _populated_source(tmp_path, name="hop1.db")
    second_path = tmp_path / "hop2.db"
    third_path = tmp_path / "hop3.db"

    second = create_async_engine(f"sqlite+aiosqlite:///{second_path.as_posix()}")
    try:
        await relational_migrate.ensure_sqlite_schema(second)
        first_leg = await relational_migrate.copy_all(
            first, second, direction="sqlite->postgres", conflict_policy="merge"
        )
        assert first_leg.verified is True
    finally:
        await second.dispose()

    third = create_async_engine(f"sqlite+aiosqlite:///{third_path.as_posix()}")
    try:
        await relational_migrate.ensure_sqlite_schema(third)
        second_leg = await relational_migrate.copy_all(
            create_async_engine(f"sqlite+aiosqlite:///{second_path.as_posix()}"),
            third,
            direction="postgres->sqlite",
            conflict_policy="merge",
        )
        assert second_leg.verified is True
        factory = async_sessionmaker(third, expire_on_commit=False)
        async with factory() as session:
            execution = await session.get(ReviewExecution, ids["execution_id"])
            assert execution is not None
            assert execution.diff_text == "diff --git a/x.py b/x.py"
            assert execution.review_id == ids["review_id"]
            review = await session.get(Review, ids["review_id"])
            assert review is not None and review.pr_id == ids["pr_id"]
            repo = await session.get(Repository, ids["repo_id"])
            assert repo is not None and repo.owner_id == ids["user_id"]
    finally:
        await third.dispose()
        await first.dispose()


def test_required_tables_are_derived_from_the_models():
    """The contract is metadata-driven, not a hand-maintained column list."""
    declared = set(Base.metadata.tables)
    assert set(schema_sync.ESSENTIAL_TABLES) <= declared
    table = Base.metadata.tables["review_executions"]
    assert "diff_text" in table.c and "diff_digest" in table.c
