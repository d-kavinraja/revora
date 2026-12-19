"""The schema contract: does a database match the models this app runs?

These tests exercise the failure that produced "Failed to load reviews" on a
real installation: the model gained ``review_executions.diff_text`` and
``diff_digest`` (Alembic revision ``rrdiff001``), PostgreSQL got them, and the
embedded SQLite file did not — because ``create_all`` never adds a column to an
existing table. Every read of a ``ReviewExecution`` then raised
``no such column: review_executions.diff_text``.

Each test builds a real, disposable SQLite file (never the developer's
workspace), so the assertions cover actual DDL, not mocks.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from sqlalchemy.ext.asyncio import create_async_engine

from app.db import schema_sync


def _url(path: Path) -> str:
    return f"sqlite+aiosqlite:///{path.as_posix()}"


def _connect(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(str(path))


async def _fresh_database(path: Path):
    """A database at the current model version, created by the module itself."""
    engine = create_async_engine(_url(path))
    report = await schema_sync.sync_sqlite_schema(engine, backup=False)
    assert report.ok, report.problems
    return engine


def _drop_review_execution_diff_columns(path: Path) -> None:
    """Recreate an older installation: the two rrdiff001 columns are absent."""
    with _connect(path) as connection:
        connection.execute("ALTER TABLE review_executions DROP COLUMN diff_digest")
        connection.execute("ALTER TABLE review_executions DROP COLUMN diff_text")
        connection.commit()


def _seed_reviews(path: Path, count: int = 3) -> list[str]:
    """Insert review + execution rows without the two columns."""
    ids: list[str] = []
    with _connect(path) as connection:
        for index in range(count):
            review_id = f"{index:032d}"
            ids.append(review_id)
            connection.execute(
                "INSERT INTO reviews (id, source, status, created_at, updated_at) "
                "VALUES (?, 'local', 'completed', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)",
                (review_id,),
            )
            connection.execute(
                "INSERT INTO review_executions "
                "(id, review_id, execution_number, \"trigger\", source, status, created_at, updated_at) "
                "VALUES (?, ?, 1, 'manual', 'local', 'completed', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)",
                (f"e{index:031d}", review_id),
            )
        connection.commit()
    return ids


# ---------------------------------------------------------------------------
# Detection
# ---------------------------------------------------------------------------
async def test_fresh_database_is_complete(tmp_path):
    path = tmp_path / "fresh.db"
    engine = await _fresh_database(path)
    try:
        report = await schema_sync.inspect_database(engine, refresh=True)
        assert report.ok, report.missing_columns
        assert report.missing_tables == []
        assert report.incompatible_columns == []
        assert report.missing_indexes == []
    finally:
        await engine.dispose()


async def test_missing_columns_are_detected_not_just_missing_tables(tmp_path):
    path = tmp_path / "old.db"
    engine = await _fresh_database(path)
    try:
        _drop_review_execution_diff_columns(path)
        schema_sync.forget_report(engine)

        report = await schema_sync.inspect_database(engine, refresh=True)
        missing = {item.column for item in report.missing_columns}
        assert missing == {"diff_text", "diff_digest"}
        assert report.missing_tables == []  # the table itself still exists
        assert not report.ok
    finally:
        await engine.dispose()


async def test_report_is_cached_and_can_be_forgotten(tmp_path):
    path = tmp_path / "cache.db"
    engine = await _fresh_database(path)
    try:
        first = await schema_sync.inspect_database(engine, refresh=True)
        _drop_review_execution_diff_columns(path)
        # Cached: unchanged until the caller asks for a refresh or forgets it.
        assert (await schema_sync.inspect_database(engine)).ok is first.ok
        schema_sync.forget_report(engine)
        assert (await schema_sync.inspect_database(engine)).ok is False
    finally:
        await engine.dispose()


# ---------------------------------------------------------------------------
# Upgrade
# ---------------------------------------------------------------------------
async def test_upgrade_adds_the_missing_columns_and_keeps_every_row(tmp_path):
    path = tmp_path / "upgrade.db"
    engine = await _fresh_database(path)
    try:
        _drop_review_execution_diff_columns(path)
        _seed_reviews(path, count=3)
        schema_sync.forget_report(engine)

        report = await schema_sync.sync_sqlite_schema(engine, backup_dir=str(tmp_path))

        assert report.ok, report.problems
        assert {item.split(".")[-1].split(" ")[0] for item in report.added_columns} == {
            "diff_text",
            "diff_digest",
        }
        with _connect(path) as connection:
            columns = {row[1] for row in connection.execute("PRAGMA table_info(review_executions)")}
            assert {"diff_text", "diff_digest"} <= columns
            # Rows are untouched: same count, same values, new columns NULL.
            assert connection.execute("SELECT COUNT(*) FROM review_executions").fetchone()[0] == 3
            assert connection.execute("SELECT COUNT(*) FROM reviews").fetchone()[0] == 3
            assert (
                connection.execute("SELECT COUNT(*) FROM review_executions WHERE diff_text IS NOT NULL").fetchone()[0]
                == 0
            )
            # The upgrade must leave a restorable copy of what was there.
            backups = list(tmp_path.glob("*.bak"))
            assert backups, "no backup was written before the schema upgrade"
    finally:
        await engine.dispose()


async def test_upgrade_is_idempotent(tmp_path):
    path = tmp_path / "idempotent.db"
    engine = await _fresh_database(path)
    try:
        _drop_review_execution_diff_columns(path)
        schema_sync.forget_report(engine)
        first = await schema_sync.sync_sqlite_schema(engine, backup=False)
        assert first.ok and first.changed
        second = await schema_sync.sync_sqlite_schema(engine, backup=False)
        assert second.ok
        assert not second.changed
        assert second.added_columns == []
    finally:
        await engine.dispose()


async def test_essential_queries_fail_before_and_pass_after(tmp_path):
    """The exact regression: model columns must be readable, not just counted."""
    path = tmp_path / "probe.db"
    engine = await _fresh_database(path)
    try:
        _drop_review_execution_diff_columns(path)
        _seed_reviews(path, count=1)

        before = await schema_sync.probe_essential_queries(engine)
        assert not before.ok
        assert [item["table"] for item in before.failures] == ["review_executions"]
        assert "diff_text" in before.failures[0]["error"]
        # The message must not echo the statement back.
        assert "SELECT" not in before.failures[0]["error"]

        report = await schema_sync.sync_sqlite_schema(engine, backup=False)
        assert report.ok

        after = await schema_sync.probe_essential_queries(engine)
        assert after.ok, after.failures
        assert "review_executions" in after.checked
    finally:
        await engine.dispose()


async def test_assert_compatible_raises_a_safe_actionable_error(tmp_path):
    path = tmp_path / "assert.db"
    engine = await _fresh_database(path)
    try:
        _drop_review_execution_diff_columns(path)
        schema_sync.forget_report(engine)

        with pytest.raises(schema_sync.SchemaIncompatibleError) as excinfo:
            await schema_sync.assert_compatible(engine, role="test database")
        message = str(excinfo.value)
        assert "review_executions.diff_text" in message
        assert "test database" in message
        assert "://" not in message  # never a connection string
    finally:
        await engine.dispose()


# ---------------------------------------------------------------------------
# Structural drift SQLite cannot ADD COLUMN its way out of
# ---------------------------------------------------------------------------
def _break_reviews_status_type(path: Path) -> None:
    with _connect(path) as connection:
        connection.execute("DROP TABLE reviews")
        connection.execute(
            "CREATE TABLE reviews ("
            "id CHAR(32) PRIMARY KEY, status INTEGER, source VARCHAR(16), "
            "created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP, "
            "updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP, "
            "legacy_note TEXT)"
        )
        connection.execute(
            "INSERT INTO reviews (id, status, source, legacy_note) VALUES ('r1', 7, 'github', 'kept')"
        )
        connection.commit()


async def test_incompatible_column_type_is_rebuilt_and_rows_survive(tmp_path):
    path = tmp_path / "rebuild.db"
    engine = await _fresh_database(path)
    try:
        _break_reviews_status_type(path)
        schema_sync.forget_report(engine)

        before = await schema_sync.inspect_database(engine, refresh=True)
        assert [item.describe() for item in before.incompatible_columns] == [
            "reviews.status: expected VARCHAR(50), found INTEGER"
        ]

        report = await schema_sync.sync_sqlite_schema(engine, backup_dir=str(tmp_path))
        assert report.ok, report.problems
        assert report.rebuilt_tables == ["reviews"]

        with _connect(path) as connection:
            rows = connection.execute("SELECT id, source FROM reviews").fetchall()
            assert rows == [("r1", "github")]
            assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
            columns = {row[1] for row in connection.execute("PRAGMA table_info(reviews)")}
            assert "note_legacy" not in columns and "legacy_note" not in columns
            assert {"pr_id", "repository_id", "github_check_run_id"} <= columns
        assert (await schema_sync.probe_essential_queries(engine)).ok
    finally:
        await engine.dispose()


async def test_rebuild_is_refused_when_no_backup_can_be_taken(tmp_path):
    path = tmp_path / "nobackup.db"
    engine = await _fresh_database(path)
    try:
        _break_reviews_status_type(path)
        schema_sync.forget_report(engine)
        report = await schema_sync.sync_sqlite_schema(engine, backup=False)
        assert not report.ok
        assert report.rebuilt_tables == []
        assert any("backup" in problem for problem in report.problems)
        # Nothing was written: the legacy row is still there under the old type.
        with _connect(path) as connection:
            assert connection.execute("SELECT legacy_note FROM reviews").fetchone() == ("kept",)
    finally:
        await engine.dispose()


async def test_required_column_without_a_value_is_reported_not_invented(tmp_path):
    path = tmp_path / "required.db"
    engine = await _fresh_database(path)
    try:
        with _connect(path) as connection:
            connection.execute("DROP TABLE review_comments")
            connection.execute(
                "CREATE TABLE review_comments (id CHAR(32) PRIMARY KEY, body TEXT)"
            )
            connection.execute(
                "INSERT INTO review_comments (id, body) VALUES ('c1', 'existing')"
            )
            connection.commit()
        schema_sync.forget_report(engine)

        report = await schema_sync.sync_sqlite_schema(engine, backup_dir=str(tmp_path))
        assert not report.ok
        # The required columns were *reported*, never filled with an invented value.
        assert any("cannot be added automatically" in problem for problem in report.problems)
        assert not any("@example" in item for item in report.added_columns)
        with _connect(path) as connection:
            # The table and its row are exactly as they were.
            assert connection.execute("SELECT body FROM review_comments").fetchone() == ("existing",)
    finally:
        await engine.dispose()


async def test_postgresql_engine_is_inspected_but_never_altered(tmp_path, monkeypatch):
    """``sync_sqlite_schema`` must be a no-op for a non-SQLite engine."""
    path = tmp_path / "pg-guard.db"
    engine = await _fresh_database(path)
    try:
        _drop_review_execution_diff_columns(path)
        schema_sync.forget_report(engine)
        monkeypatch.setattr(engine.dialect, "name", "postgresql", raising=False)
        report = await schema_sync.sync_sqlite_schema(engine)
        assert not report.ok  # reported, not repaired
        assert report.added_columns == []
    finally:
        await engine.dispose()

# ---------------------------------------------------------------------------
# Partial indexes are part of the contract
# ---------------------------------------------------------------------------
def _index_sql(path: Path, name: str) -> str | None:
    with _connect(path) as connection:
        row = connection.execute(
            "SELECT sql FROM sqlite_master WHERE type='index' AND name=?", (name,)
        ).fetchone()
    return row[0] if row else None


async def test_partial_unique_index_keeps_its_predicate_on_a_fresh_install(tmp_path):
    """One *active* local review per repository - history must stay possible.

    Recreating ``uq_reviews_active_local_per_repository`` without its ``WHERE``
    clause would forbid a second local review on a repository forever.
    """
    path = tmp_path / "partial.db"
    engine = await _fresh_database(path)
    try:
        ddl = _index_sql(path, "uq_reviews_active_local_per_repository")
        assert ddl is not None
        assert "WHERE" in ddl.upper()
        assert "'local'" in ddl
    finally:
        await engine.dispose()


async def test_partial_index_predicate_survives_a_table_rebuild(tmp_path):
    path = tmp_path / "partial-rebuild.db"
    engine = await _fresh_database(path)
    try:
        _break_reviews_status_type(path)
        schema_sync.forget_report(engine)
        report = await schema_sync.sync_sqlite_schema(engine, backup_dir=str(tmp_path))
        assert report.ok, report.problems
        assert report.rebuilt_tables == ["reviews"]
        ddl = _index_sql(path, "uq_reviews_active_local_per_repository")
        assert ddl is not None and "WHERE" in ddl.upper()
    finally:
        await engine.dispose()


async def test_a_repository_can_accumulate_completed_local_reviews(tmp_path):
    """The predicate must not block history: only *active* rows are unique."""
    path = tmp_path / "history.db"
    engine = await _fresh_database(path)
    try:
        _seed_reviews(path, count=3)
        with _connect(path) as connection:
            assert (
                connection.execute(
                    "SELECT COUNT(*) FROM reviews WHERE source='local' AND status='completed'"
                ).fetchone()[0]
                == 3
            )
    finally:
        await engine.dispose()
