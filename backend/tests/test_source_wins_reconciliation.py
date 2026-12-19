"""Reconciliation policy for SQLite ↔ PostgreSQL copies.

The failure this module pins down: a real installation had 15 local reviews and
PostgreSQL ended up with 14, one review stuck at an older status and 7 review
executions missing. The startup "upgrade" copied the **JSON mirror** documents
instead of the embedded SQLite database, and the mirror is only written by a
previous PostgreSQL export - so anything created after it, and every table with
no mirror at all, never arrived.

`source_wins` is the policy that makes the local database the source of truth
in one direction and the local row the winner only when it is genuinely newer.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models  # noqa: F401 - register every table
from app.db import schema_sync
from app.models.execution import ReviewExecution
from app.models.github import Repository
from app.models.review import Review
from app.models.user import User
from app.storage import json_pg_migrate, relational_migrate, storage_state


def _now() -> datetime:
    return datetime.now(UTC).replace(microsecond=0)


async def _dest_engine(path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{path.as_posix()}")
    report = await schema_sync.sync_sqlite_schema(engine, backup=False)
    assert report.ok, report.problems
    return engine


async def _seed_source(reviews: int = 3):
    """Populate the isolated local workspace database directly (the real source)."""
    from app.storage.local_workspace_store import local_database_url

    engine = create_async_engine(local_database_url())
    try:
        assert (await schema_sync.sync_sqlite_schema(engine, backup=False)).ok
        ids: dict[str, uuid.UUID] = {
            "user": uuid.uuid4(),
            "repo": uuid.uuid4(),
            "review": uuid.uuid4(),
            "execution": uuid.uuid4(),
        }
        factory = async_sessionmaker(engine, expire_on_commit=False)
        async with factory() as session:
            session.add(User(id=ids["user"], name="Source", email="source@example.com"))
            session.add(
                Repository(
                    id=ids["repo"],
                    owner_id=ids["user"],
                    name="local",
                    full_name="local/repo",
                    source_kind="local_fs",
                )
            )
            for index in range(reviews):
                review_id = ids["review"] if index == 0 else uuid.uuid4()
                session.add(
                    Review(
                        id=review_id,
                        repository_id=ids["repo"],
                        source="local",
                        status="completed",
                        created_at=_now() - timedelta(minutes=30 - index),
                        updated_at=_now() - timedelta(minutes=30 - index),
                    )
                )
                session.add(
                    ReviewExecution(
                        id=ids["execution"] if index == 0 else uuid.uuid4(),
                        review_id=review_id,
                        execution_number=1,
                        trigger="manual",
                        source="local",
                        status="completed",
                        created_at=_now() - timedelta(minutes=30 - index),
                        updated_at=_now() - timedelta(minutes=30 - index),
                    )
                )
            await session.commit()
        return ids
    finally:
        await engine.dispose()


async def _count(engine, model) -> int:
    async with engine.connect() as connection:
        return await connection.scalar(select(func.count()).select_from(model))


# ---------------------------------------------------------------------------
# The reported failure
# ---------------------------------------------------------------------------
@pytest.mark.anyio
async def test_copy_reads_the_database_not_the_stale_json_mirror(tmp_path):
    """A review created after the mirror was written must still arrive."""
    ids = await _seed_source(reviews=3)

    # A stale mirror: one review, exactly what a previous export left behind.
    store_documents = {
        "reviews.json": {
            "version": 1,
            "reviews": [
                {
                    "id": str(ids["review"]),
                    "status": "completed",
                    "source": "local",
                    "comments": [],
                }
            ],
        },
        "users.json": {"version": 1, "users": []},
        "github_repositories.json": {"version": 1, "repositories": []},
        "settings.json": {"version": 1, "settings": []},
    }
    for name, payload in store_documents.items():
        (storage_state.local_data_dir() / name).write_text(json.dumps(payload), encoding="utf-8")

    destination = await _dest_engine(tmp_path / "dest.db")
    try:
        result = await json_pg_migrate.migrate_sqlite_to_postgres(
            "postgresql://u:p@localhost:5432/revora",
            conflict_policy="source_wins",
            engine_factory=lambda _url: destination,
        )
        assert result.relational is not None
        # All three reviews and all three executions, not the mirror's one row.
        assert await _count(destination, Review) == 3
        assert await _count(destination, ReviewExecution) == 3
        assert await _count(destination, User) == 1
    finally:
        await destination.dispose()


@pytest.mark.anyio
async def test_a_newer_local_update_overwrites_a_stale_destination_row(tmp_path):
    """review 40199392 in the real incident: local completed, destination cancelled."""
    ids = await _seed_source(reviews=1)
    destination = await _dest_engine(tmp_path / "dest.db")
    try:
        # First copy, then make the destination stale and the source newer.
        await json_pg_migrate.migrate_sqlite_to_postgres(
            "postgresql://u:p@localhost:5432/revora",
            conflict_policy="source_wins",
            engine_factory=lambda _url: destination,
        )
        factory = async_sessionmaker(destination, expire_on_commit=False)
        async with factory() as session:
            row = await session.get(Review, ids["review"])
            row.status = "cancelled"
            row.updated_at = _now() - timedelta(days=16)
            await session.commit()

        from app.storage.local_workspace_store import local_database_url

        source = create_async_engine(local_database_url())
        try:
            src_factory = async_sessionmaker(source, expire_on_commit=False)
            async with src_factory() as session:
                review = await session.get(Review, ids["review"])
                review.status = "completed"
                review.updated_at = _now()
                await session.commit()
        finally:
            await source.dispose()

        result = await json_pg_migrate.migrate_sqlite_to_postgres(
            "postgresql://u:p@localhost:5432/revora",
            conflict_policy="source_wins",
            engine_factory=lambda _url: destination,
        )
        assert result.relational["updated_total"] >= 1

        async with factory() as session:
            row = await session.get(Review, ids["review"])
            assert row.status == "completed"
    finally:
        await destination.dispose()


@pytest.mark.anyio
async def test_a_newer_destination_row_is_kept_and_reported(tmp_path):
    ids = await _seed_source(reviews=1)
    destination = await _dest_engine(tmp_path / "dest.db")
    try:
        await json_pg_migrate.migrate_sqlite_to_postgres(
            "postgresql://u:p@localhost:5432/revora",
            conflict_policy="source_wins",
            engine_factory=lambda _url: destination,
        )
        factory = async_sessionmaker(destination, expire_on_commit=False)
        async with factory() as session:
            row = await session.get(Review, ids["review"])
            row.status = "failed"
            row.updated_at = _now() + timedelta(days=1)  # written while on PostgreSQL
            await session.commit()

        result = await json_pg_migrate.migrate_sqlite_to_postgres(
            "postgresql://u:p@localhost:5432/revora",
            conflict_policy="source_wins",
            engine_factory=lambda _url: destination,
        )
        assert result.relational["destination_newer_total"] >= 1
        assert any("already newer" in warning for warning in result.warnings)

        async with factory() as session:
            row = await session.get(Review, ids["review"])
            assert row.status == "failed", "a newer destination value must survive"
    finally:
        await destination.dispose()


@pytest.mark.anyio
async def test_destination_only_rows_are_never_deleted(tmp_path):
    ids = await _seed_source(reviews=1)
    destination = await _dest_engine(tmp_path / "dest.db")
    try:
        extra_review = uuid.uuid4()
        factory = async_sessionmaker(destination, expire_on_commit=False)
        async with factory() as session:
            session.add(
                Review(
                    id=extra_review,
                    repository_id=ids["repo"],
                    source="local",
                    status="completed",
                    created_at=_now(),
                    updated_at=_now(),
                )
            )
            await session.commit()

        await json_pg_migrate.migrate_sqlite_to_postgres(
            "postgresql://u:p@localhost:5432/revora",
            conflict_policy="source_wins",
            engine_factory=lambda _url: destination,
        )
        async with factory() as session:
            assert await session.get(Review, extra_review) is not None
    finally:
        await destination.dispose()


@pytest.mark.anyio
async def test_second_run_is_idempotent(tmp_path):
    await _seed_source(reviews=2)
    destination = await _dest_engine(tmp_path / "dest.db")
    try:
        first = await json_pg_migrate.migrate_sqlite_to_postgres(
            "postgresql://u:p@localhost:5432/revora",
            conflict_policy="source_wins",
            engine_factory=lambda _url: destination,
        )
        assert first.relational["inserted_total"] > 0
        second = await json_pg_migrate.migrate_sqlite_to_postgres(
            "postgresql://u:p@localhost:5432/revora",
            conflict_policy="source_wins",
            engine_factory=lambda _url: destination,
        )
        assert second.relational["inserted_total"] == 0
        assert second.relational["updated_total"] == 0
        assert second.relational["verified"] is True
        assert await _count(destination, Review) == 2
    finally:
        await destination.dispose()


# ---------------------------------------------------------------------------
# Policy unit tests
# ---------------------------------------------------------------------------
def test_reconcile_prefers_the_newer_timestamp():
    older = {"updated_at": "2026-11-27 09:11:28"}
    newer = {"updated_at": "2026-12-13 05:43:47"}
    assert relational_migrate._reconcile_row(newer, older)[0] == "source"
    assert relational_migrate._reconcile_row(older, newer)[0] == "destination"


def test_reconcile_uses_created_at_when_updated_at_is_missing():
    decision, reason = relational_migrate._reconcile_row(
        {"created_at": "2026-12-13 05:00:00"}, {"created_at": "2026-01-01 00:00:00"}
    )
    assert decision == "source" and "created_at" in reason


def test_reconcile_refuses_to_guess_without_timestamps():
    assert relational_migrate._reconcile_row({}, {})[0] == "unresolved"


def test_reconcile_treats_equal_timestamps_with_different_values_as_unresolved():
    stamp = "2026-12-13 05:00:00"
    assert relational_migrate._reconcile_row({"updated_at": stamp}, {"updated_at": stamp})[0] == (
        "unresolved"
    )


@pytest.mark.anyio
async def test_unresolved_difference_fails_closed_and_changes_nothing(tmp_path):
    stamp = _now().replace(tzinfo=None)
    source = await _dest_engine(tmp_path / "source.db")
    destination = await _dest_engine(tmp_path / "dest.db")
    try:
        async def seed(engine, status):
            factory = async_sessionmaker(engine, expire_on_commit=False)
            async with factory() as session:
                session.add(
                    Review(
                        id=uuid.UUID("11111111-1111-1111-1111-111111111111"),
                        source="local",
                        status=status,
                        created_at=stamp,
                        updated_at=stamp,
                    )
                )
                await session.commit()

        await seed(source, "completed")
        await seed(destination, "cancelled")

        with pytest.raises(relational_migrate.RelationalMigrationError) as excinfo:
            await relational_migrate.copy_all(
                source, destination, direction="sqlite->postgres", conflict_policy="source_wins"
            )
        assert "no comparable timestamp" in str(excinfo.value)

        factory = async_sessionmaker(destination, expire_on_commit=False)
        async with factory() as session:
            row = await session.get(
                Review, uuid.UUID("11111111-1111-1111-1111-111111111111")
            )
            assert row.status == "cancelled", "nothing may be overwritten on failure"
    finally:
        await source.dispose()
        await destination.dispose()


# ---------------------------------------------------------------------------
# The "is PostgreSQL already in sync?" marker
# ---------------------------------------------------------------------------
def test_the_sync_marker_tracks_the_database_not_the_json_mirror():
    from app.storage.local_workspace_store import local_database_url

    storage_state.write_state({"active_backend": "json"})
    # The marker is about the embedded database; a JSON document alone must not
    # make the app think there is something to copy.
    assert storage_state.local_database_signature()
    storage_state.mark_sqlite_synced()
    assert storage_state.sqlite_needs_sync() is False

    # A new row changes the fingerprint, so the next boot copies again.
    import asyncio

    async def add_review():
        engine = create_async_engine(local_database_url())
        try:
            assert (await schema_sync.sync_sqlite_schema(engine, backup=False)).ok
            factory = async_sessionmaker(engine, expire_on_commit=False)
            async with factory() as session:
                session.add(
                    Review(id=uuid.uuid4(), source="local", status="queued", updated_at=_now())
                )
                await session.commit()
        finally:
            await engine.dispose()

    asyncio.get_event_loop_policy()
    asyncio.run(add_review())
    assert storage_state.sqlite_needs_sync() is True

# ---------------------------------------------------------------------------
# Fidelity problems that made a second restart fail, found on the real data
# ---------------------------------------------------------------------------
def test_uuid_text_and_uuid_objects_compare_equal():
    """SQLite keeps ``UUID(as_uuid=False)`` as bare hex; PostgreSQL adds dashes."""
    dashed = "31b9af68-460e-445a-9d22-8cb85097ca73"
    assert relational_migrate._canonical("31b9af68460e445a9d228cb85097ca73") == (
        relational_migrate._canonical(uuid.UUID(dashed))
    )
    assert relational_migrate._canonical("31b9af68460e445a9d228cb85097ca73") == (
        relational_migrate._canonical(dashed)
    )
    # Ordinary text of the same length is left alone.
    assert relational_migrate._canonical("x" * 32) == {"text": "x" * 32}


def test_a_cascade_nulled_foreign_key_is_restored_from_the_source():
    """A NULL cannot be "newer" information, so the side that has the value wins."""
    source = {"review_id": uuid.uuid4(), "updated_at": "2026-12-12 12:00:00"}
    destination = {"review_id": None, "updated_at": "2026-12-12 12:00:00"}
    decision, reason = relational_migrate._null_preference(source, destination, ["review_id"])
    assert decision == "source" and "NULL" in reason


def test_two_different_values_are_still_unresolved():
    source = {"severity": "high", "updated_at": "2026-12-12 12:00:00"}
    destination = {"severity": "low", "updated_at": "2026-12-12 12:00:00"}
    assert relational_migrate._null_preference(source, destination, ["severity"])[0] == (
        "unresolved"
    )


@pytest.mark.anyio
async def test_legacy_enum_names_are_read_and_normalized(tmp_path):
    """``review_jobs.status`` really did hold 'COMPLETED' next to 'completed'.

    Reading the column through its Enum type raised ``LookupError`` and aborted
    the whole copy, so no restart could ever finish.
    """
    from sqlalchemy import text as sql_text

    from app.storage.local_workspace_store import local_database_url

    ids = await _seed_source(reviews=1)
    source = create_async_engine(local_database_url())
    legacy_ids = [uuid.uuid4(), uuid.uuid4()]
    try:
        async with source.begin() as connection:
            for index, (legacy_id, status) in enumerate(
                zip(legacy_ids, ("COMPLETED", "completed"), strict=True)
            ):
                await connection.execute(
                    sql_text(
                        "INSERT INTO review_jobs "
                        "(id, repo_id, pr_number, head_sha, base_sha, delivery_id, "
                        "status, attempt_count, created_at) "
                        "VALUES (:id, :repo, :pr, :sha, :sha, :delivery, :status, 0, "
                        ":created_at)"
                    ),
                    {
                        "id": legacy_id.hex,
                        "repo": ids["repo"].hex,
                        "pr": index + 1,
                        "sha": "0" * 40,
                        "delivery": f"legacy-{index}",
                        "status": status,
                        "created_at": _now(),
                    },
                )
    finally:
        await source.dispose()

    destination = await _dest_engine(tmp_path / "dest.db")
    try:
        result = await relational_migrate.copy_all(
            create_async_engine(local_database_url()),
            destination,
            direction="sqlite->postgres",
            conflict_policy="source_wins",
        )
        assert result.verified is True
        async with destination.connect() as connection:
            statuses = {
                row[0]
                for row in (
                    await connection.execute(
                        sql_text("SELECT status FROM review_jobs WHERE id IN (:a, :b)"),
                        {"a": legacy_ids[0].hex, "b": legacy_ids[1].hex},
                    )
                ).all()
            }
        assert statuses == {"completed"}, statuses
    finally:
        await destination.dispose()


@pytest.mark.anyio
async def test_several_local_reviews_of_one_repository_can_be_copied(tmp_path):
    """``uq_reviews_active_local_per_repository`` is partial: it does not identify a row."""
    await _seed_source(reviews=3)
    destination = await _dest_engine(tmp_path / "dest.db")
    try:
        result = await json_pg_migrate.migrate_sqlite_to_postgres(
            "postgresql://u:p@localhost:5432/revora",
            conflict_policy="source_wins",
            engine_factory=lambda _url: destination,
        )
        assert result.relational["verified"] is True
        assert await _count(destination, Review) == 3
    finally:
        await destination.dispose()
