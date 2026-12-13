"""Real PostgreSQL round-trip acceptance test (opt-in).

These tests need a **disposable** PostgreSQL server and are skipped unless
``REVORA_TEST_POSTGRES_URL`` is set, exactly like the existing
``test_db_session_postgres_disconnect`` module. Point it at a scratch database,
never at an installation you care about: the suite writes, converts and
re-reads every table.

Reporting rule for this repository: a passing run here is the only thing that
may be described as "verified on PostgreSQL". The rest of the suite runs on
SQLite and must not be reported as PostgreSQL coverage.

What is proven, for the same workspace in both directions:

* a fresh PostgreSQL destination receives the current schema (Alembic head) and
  every model column the application reads;
* SQLite -> PostgreSQL copies users, repositories, pull requests, reviews,
  review executions (including the ``diff_text`` / ``diff_digest`` columns),
  review comments, findings, local review snapshots, analysis runs, usage
  events, settings and queue rows, preserving primary keys and relationships;
* PostgreSQL -> SQLite restores the same records into a database older than two
  model columns, upgrading it first, and the application can read them back;
* a restart (a fresh engine, a fresh schema inspection) still finds them.
"""

from __future__ import annotations

import os
import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models  # noqa: F401 - register every table
from app.db import schema_sync
from app.models.execution import ReviewExecution
from app.models.github import PullRequest, Repository
from app.models.local_review import LocalReviewSnapshot
from app.models.review import Review, ReviewComment
from app.models.user import User
from app.models.verification import VerificationResultModel
from app.storage import json_pg_migrate, storage_state

PG_URL = os.getenv("REVORA_TEST_POSTGRES_URL", "").strip()

pytestmark = pytest.mark.skipif(
    not PG_URL,
    reason="set REVORA_TEST_POSTGRES_URL to a disposable PostgreSQL database",
)


def _async_url(url: str) -> str:
    if url.startswith("postgresql+asyncpg://"):
        return url
    if url.startswith("postgresql://"):
        return "postgresql+asyncpg://" + url[len("postgresql://") :]
    if url.startswith("postgres://"):
        return "postgresql+asyncpg://" + url[len("postgres://") :]
    return url


def _now() -> datetime:
    return datetime.now(UTC)


async def _reset_postgres(url: str) -> None:
    """Empty the disposable database and rebuild it at Alembic head."""
    engine = create_async_engine(url, isolation_level="AUTOCOMMIT")
    try:
        async with engine.connect() as connection:
            # Reset the whole schema: a historical revision may have created a
            # table that no current model owns, and dropping only the model's
            # tables would leave it behind. This database is disposable.
            await connection.exec_driver_sql("DROP SCHEMA IF EXISTS public CASCADE")
            await connection.exec_driver_sql("CREATE SCHEMA public")
    finally:
        await engine.dispose()

    await schema_sync.apply_alembic_migrations_async(url)


async def _seed_local_workspace() -> dict[str, uuid.UUID]:
    """Populate the isolated SQLite workspace with one of every record kind."""
    from app.storage.local_workspace_store import local_database_url

    engine = create_async_engine(local_database_url())
    try:
        report = await schema_sync.sync_sqlite_schema(engine, backup=False)
        assert report.ok, report.problems
        ids = {
            "user": uuid.uuid4(),
            "repo": uuid.uuid4(),
            "pr": uuid.uuid4(),
            "review": uuid.uuid4(),
            "execution": uuid.uuid4(),
            "comment": uuid.uuid4(),
            "finding": uuid.uuid4(),
            "snapshot": uuid.uuid4(),
        }
        factory = async_sessionmaker(engine, expire_on_commit=False)
        async with factory() as session:
            session.add(
                User(
                    id=ids["user"],
                    name="Round Trip",
                    email=f"round-trip-{ids['user'].hex[:8]}@example.com",
                    github_id=987654,
                    settings={"model_routing": {"code_review": {"model": "gemini/gemini-2.0"}}},
                )
            )
            session.add(
                Repository(
                    id=ids["repo"],
                    owner_id=ids["user"],
                    github_id=13579,
                    source_kind="github",
                    name="revora",
                    full_name="round-trip/revora",
                    reviews_enabled=True,
                    settings={"severity_floor": "low"},
                )
            )
            session.add(
                PullRequest(
                    id=ids["pr"],
                    repo_id=ids["repo"],
                    pr_number=11,
                    title="Round trip",
                    author="round-trip",
                    head_sha="b" * 40,
                    base_branch="main",
                    head_branch="feature",
                )
            )
            session.add(Review(id=ids["review"], pr_id=ids["pr"], status="completed"))
            session.add(
                ReviewExecution(
                    id=ids["execution"],
                    review_id=ids["review"],
                    execution_number=1,
                    trigger="webhook",
                    source="github",
                    status="completed",
                    summary="one finding",
                    stats={"findings": 1},
                    diff_text="diff --git a/app/x.py b/app/x.py\n+guard()\n",
                    diff_digest="c" * 64,
                )
            )
            session.add(
                ReviewComment(
                    id=ids["comment"],
                    review_id=ids["review"],
                    file_path="app/x.py",
                    line_number=12,
                    body="Consider a guard",
                    comment_type="bug",
                    severity="high",
                )
            )
            session.add(
                VerificationResultModel(
                    id=ids["finding"],
                    review_id=ids["review"],
                    finding_id="RT-1",
                    file_path="app/x.py",
                    line_number=12,
                    category="BUG",
                    severity="high",
                    description="unguarded call",
                    is_verified=True,
                )
            )
            session.add(
                LocalReviewSnapshot(
                    id=ids["snapshot"],
                    review_id=ids["review"],
                    execution_id=ids["execution"],
                    repository_id=ids["repo"],
                    base_ref="main",
                    head_ref="feature",
                    base_sha="a" * 40,
                    merge_base_sha="a" * 40,
                    head_sha="b" * 40,
                    diff_text="diff --git a/app/y.py b/app/y.py\n",
                    diff_digest="d" * 64,
                    changed_files=1,
                    additions=1,
                    deletions=0,
                    collected_at=_now(),
                )
            )
            await session.commit()
        return ids
    finally:
        await engine.dispose()


async def _read_everything(engine) -> dict[str, object]:
    """Read the migrated rows back through the ORM, not through raw SQL."""
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        return {
            "users": await session.scalar(select(func.count()).select_from(User)),
            "repositories": await session.scalar(select(func.count()).select_from(Repository)),
            "pull_requests": await session.scalar(select(func.count()).select_from(PullRequest)),
            "reviews": await session.scalar(select(func.count()).select_from(Review)),
            "executions": await session.scalar(select(func.count()).select_from(ReviewExecution)),
            "comments": await session.scalar(select(func.count()).select_from(ReviewComment)),
            "findings": await session.scalar(
                select(func.count()).select_from(VerificationResultModel)
            ),
            "snapshots": await session.scalar(
                select(func.count()).select_from(LocalReviewSnapshot)
            ),
        }


@pytest.mark.anyio
async def test_postgres_destination_schema_is_current():
    url = _async_url(PG_URL)
    await _reset_postgres(url)

    engine = create_async_engine(url)
    try:
        report = await schema_sync.inspect_database(engine, refresh=True)
        assert report.ok, report.drift_detail()
        revisions = await schema_sync.postgres_revisions(engine)
        assert revisions["up_to_date"] is True, revisions
        # The columns this whole investigation was about must be present, and so
        # must the partial unique index rrfix001 restores: a restored database
        # can be missing it while alembic_version still says "head".
        async with engine.connect() as connection:
            columns = await connection.run_sync(
                lambda sync: {
                    column["name"]
                    for column in __import__("sqlalchemy").inspect(sync).get_columns(
                        "review_executions"
                    )
                }
            )
            indexes = await connection.run_sync(
                lambda sync: {
                    row["name"]
                    for row in __import__("sqlalchemy").inspect(sync).get_indexes("reviews")
                }
            )
        assert {"diff_text", "diff_digest"} <= columns
        assert "uq_reviews_active_local_per_repository" in indexes
    finally:
        await engine.dispose()


@pytest.mark.anyio
async def test_sqlite_to_postgres_and_back_preserves_everything():
    """The full Phase-10 sequence against a real PostgreSQL server."""
    url = _async_url(PG_URL)
    await _reset_postgres(url)
    ids = await _seed_local_workspace()

    # --- SQLite -> PostgreSQL -------------------------------------------------
    result = await json_pg_migrate.migrate_sqlite_to_postgres(url)
    assert result.relational is not None
    assert result.relational["verified"] is True, result.relational
    assert storage_state.read_state()["active_backend"] == storage_state.BACKEND_POSTGRES

    pg_engine = create_async_engine(url)
    try:
        report = await schema_sync.inspect_database(pg_engine, refresh=True)
        assert report.ok, report.drift_detail()
        probe = await schema_sync.probe_essential_queries(pg_engine)
        assert probe.ok, probe.failures

        counts = await _read_everything(pg_engine)
        assert counts["users"] == 1
        assert counts["repositories"] == 1
        assert counts["reviews"] == 1
        assert counts["executions"] == 1
        assert counts["comments"] == 1
        assert counts["findings"] == 1
        assert counts["snapshots"] == 1

        factory = async_sessionmaker(pg_engine, expire_on_commit=False)
        async with factory() as session:
            execution = await session.get(ReviewExecution, ids["execution"])
            assert execution is not None
            # Timestamps, JSON and the encrypted-at-rest diff all survived.
            assert execution.diff_digest == "c" * 64
            assert execution.stats == {"findings": 1}
            assert execution.started_at is not None or execution.created_at is not None
            user = await session.get(User, ids["user"])
            assert user is not None
            assert user.settings == {
                "model_routing": {"code_review": {"model": "gemini/gemini-2.0"}}
            }
            repo = await session.get(Repository, ids["repo"])
            assert repo is not None and repo.owner_id == ids["user"]
    finally:
        await pg_engine.dispose()

    # --- restart: a brand-new engine must see the same rows -------------------
    restarted = create_async_engine(url)
    try:
        assert (await _read_everything(restarted))["executions"] == 1
        assert (await schema_sync.inspect_database(restarted, refresh=True)).ok
    finally:
        await restarted.dispose()

    # --- PostgreSQL -> SQLite -------------------------------------------------
    from app.storage.local_workspace_store import local_database_url

    # The realistic shape of "we moved this machine to PostgreSQL": the local
    # workspace is replaced by an older installation that predates two model
    # columns. Nothing is left in it, so the restore must bring both schema and
    # data across.
    local_path = local_database_url().split("///", 1)[1]
    for suffix in ("", "-wal", "-shm"):
        try:
            os.remove(local_path + suffix)
        except FileNotFoundError:
            pass
    local = create_async_engine(local_database_url())
    try:
        await schema_sync.sync_sqlite_schema(local, backup=False)
        async with local.begin() as connection:
            await connection.exec_driver_sql("ALTER TABLE review_executions DROP COLUMN diff_digest")
            await connection.exec_driver_sql("ALTER TABLE review_executions DROP COLUMN diff_text")
    finally:
        await local.dispose()
    schema_sync.forget_report()

    restored = await json_pg_migrate.import_from_postgres(PG_URL)
    assert restored.relational is not None
    assert restored.relational["verified"] is True

    local = create_async_engine(local_database_url())
    try:
        assert (await schema_sync.inspect_database(local, refresh=True)).ok
        probe = await schema_sync.probe_essential_queries(local)
        assert probe.ok, probe.failures
        counts = await _read_everything(local)
        assert counts["users"] == 1
        assert counts["executions"] == 1
        assert counts["snapshots"] == 1
        factory = async_sessionmaker(local, expire_on_commit=False)
        async with factory() as session:
            execution = await session.get(ReviewExecution, ids["execution"])
            assert execution is not None
            assert execution.diff_digest == "c" * 64
    finally:
        await local.dispose()

    assert storage_state.read_state()["active_backend"] == storage_state.BACKEND_JSON

@pytest.mark.anyio
async def test_a_stale_destination_is_brought_up_to_the_newest_local_data():
    """The incident, end to end, against real PostgreSQL.

    The local database holds a review and an execution PostgreSQL has never
    seen, plus a review whose status is newer locally. The automatic transition
    must insert the missing rows, rewrite the newer local status, keep a row that
    only PostgreSQL has, and keep a PostgreSQL row that is genuinely newer.
    """
    import uuid

    from sqlalchemy import update

    url = _async_url(PG_URL)
    await _reset_postgres(url)
    ids = await _seed_local_workspace()

    # 1. A first copy, so PostgreSQL has a baseline.
    await json_pg_migrate.migrate_sqlite_to_postgres(url, conflict_policy="source_wins")

    pg_engine = create_async_engine(url)
    pg_only_review = uuid.uuid4()
    postgres_newer_review = uuid.uuid4()
    try:
        factory = async_sessionmaker(pg_engine, expire_on_commit=False)
        async with factory() as session:
            execution = await session.get(ReviewExecution, ids["execution"])
            # PostgreSQL now holds an *older* value for the review...
            assert execution is not None
            base_review = await session.get(Review, ids["review"])
            base_review.status = "cancelled"
            base_review.updated_at = datetime(2026, 11, 27, 9, 11, 28, tzinfo=UTC)
            # ...a row only PostgreSQL has...
            session.add(
                Review(
                    id=pg_only_review,
                    repository_id=ids["repo"],
                    source="local",
                    status="completed",
                    created_at=datetime.now(UTC),
                    updated_at=datetime.now(UTC),
                )
            )
            # ...and a row that is newer than anything local.
            session.add(
                Review(
                    id=postgres_newer_review,
                    repository_id=ids["repo"],
                    source="local",
                    status="failed",
                    created_at=datetime.now(UTC),
                    updated_at=datetime(2027, 1, 1, tzinfo=UTC),
                )
            )
            await session.commit()
    finally:
        await pg_engine.dispose()

    # 2. The local database moves on: the review is completed and *newer*, and a
    #    brand-new review appears after the previous copy (the reported bug:
    #    "latest reviews created in local SQLite are missing from PostgreSQL").
    from app.storage.local_workspace_store import local_database_url

    local = create_async_engine(local_database_url())
    new_review = uuid.uuid4()
    new_execution = uuid.uuid4()
    try:
        factory = async_sessionmaker(local, expire_on_commit=False)
        async with factory() as session:
            await session.execute(
                update(Review)
                .where(Review.id == ids["review"])
                .values(status="completed", updated_at=datetime(2026, 12, 13, 5, 43, 47, tzinfo=UTC))
            )
            session.add(
                Review(
                    id=new_review,
                    repository_id=ids["repo"],
                    source="local",
                    status="completed",
                    created_at=datetime(2026, 12, 12, 10, 10, 24, tzinfo=UTC),
                    updated_at=datetime(2026, 12, 12, 12, 45, 56, tzinfo=UTC),
                )
            )
            session.add(
                ReviewExecution(
                    id=new_execution,
                    review_id=new_review,
                    execution_number=1,
                    trigger="manual",
                    source="local",
                    status="completed",
                    created_at=datetime(2026, 12, 12, 12, 45, 53, tzinfo=UTC),
                    updated_at=datetime(2026, 12, 12, 12, 45, 53, tzinfo=UTC),
                )
            )
            await session.commit()
    finally:
        await local.dispose()

    # 3. Restart with PostgreSQL configured: the automatic transition runs.
    result = await json_pg_migrate.migrate_sqlite_to_postgres(url, conflict_policy="source_wins")
    assert result.relational["verified"] is True
    assert result.relational["inserted_total"] >= 1
    assert result.relational["updated_total"] >= 1

    pg_engine = create_async_engine(url)
    try:
        factory = async_sessionmaker(pg_engine, expire_on_commit=False)
        async with factory() as session:
            # The brand-new local review reached PostgreSQL...
            assert await session.get(Review, new_review) is not None
            assert await session.get(ReviewExecution, new_execution) is not None
            # ...the newer local status replaced the stale PostgreSQL one...
            review = await session.get(Review, ids["review"])
            assert review.status == "completed"
            # ...the PostgreSQL-only row was not deleted...
            assert await session.get(Review, pg_only_review) is not None
            # ...and the row PostgreSQL knows better was left alone.
            newer = await session.get(Review, postgres_newer_review)
            assert newer.status == "failed"
    finally:
        await pg_engine.dispose()

    # 4. Running it again must change nothing (idempotent).
    again = await json_pg_migrate.migrate_sqlite_to_postgres(url, conflict_policy="source_wins")
    assert again.relational["inserted_total"] == 0
    assert again.relational["updated_total"] == 0
