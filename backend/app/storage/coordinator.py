"""Runtime owner of "which storage backend is authoritative right now".

``storage_state.detect_mode()`` is pure; this module caches its answer for the
process, runs the automatic JSON → PostgreSQL upgrade on startup, and lets a
completed migration flip the mode without a restart.

Everything the rest of the app needs is one call: :func:`current_mode`.
"""

from __future__ import annotations

import logging

from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.storage import json_pg_migrate, storage_state
from app.storage.storage_state import StorageMode

logger = logging.getLogger(__name__)

_mode: StorageMode | None = None


def current_mode() -> StorageMode:
    """The cached mode, recomputed from disk on first use."""
    global _mode
    if _mode is None:
        _mode = storage_state.detect_mode()
    return _mode


def refresh_mode() -> StorageMode:
    """Re-read the state document (after a migration, or after editing .env)."""
    global _mode
    _mode = storage_state.detect_mode()
    return _mode


def set_mode(mode: StorageMode) -> None:
    global _mode
    _mode = mode


def migration_required() -> bool:
    return current_mode().migration_required


async def run_startup_transition(session_factory) -> StorageMode:
    """Decide the storage mode, and copy the local database into PostgreSQL.

    Called once from the application lifespan, before any worker starts, so no
    application write can race the transition.

    The copy is **relational**: it reads the embedded SQLite database, which is
    what the application actually writes. It used to run over the JSON mirror
    documents instead, and that mirror is only produced by a *previous*
    PostgreSQL export - so a review created after that export never reached
    PostgreSQL, and whole tables (review executions, findings, review jobs, local
    review snapshots) have no mirror at all. See
    :func:`app.storage.json_pg_migrate.migrate_sqlite_to_postgres`.

    ``source_wins`` reconciliation means a newer local row is rewritten into
    PostgreSQL, while a destination row that is *newer* is kept and reported.
    A row that cannot be ordered by timestamp stops the transition instead of
    being dropped.

    Never raises: a failure must not stop the app from booting on the source
    database, which stays authoritative and is retried on the next start.
    """
    mode = refresh_mode()

    if mode.mode == storage_state.MODE_MIGRATION_REQUIRED:
        logger.warning(
            "PostgreSQL was configured previously and DATABASE_URL is now empty; "
            "local storage is blocked until the migration is completed."
        )
        return mode

    if mode.mode == storage_state.MODE_POSTGRES and mode.needs_upgrade:
        logger.info(
            "The local database has records PostgreSQL has not verified; "
            "migrating SQLite -> PostgreSQL before serving traffic."
        )
        try:
            result = await _migrate_sqlite_into_postgres_under_lock()
        except Exception:
            logger.exception(
                "SQLite → PostgreSQL transition failed. The local database is "
                "still authoritative and nothing was removed; the next start "
                "retries it."
            )
            return mode
        if result.relational is not None:
            logger.info(
                "Transition finished: %s inserted, %s updated, %s kept (newer "
                "destination), %s unresolved",
                result.relational.get("inserted_total"),
                result.relational.get("updated_total"),
                result.relational.get("destination_newer_total"),
                result.relational.get("unresolved_total"),
            )
        mode = refresh_mode()
        await rebuild_engine()

    elif mode.mode == storage_state.MODE_POSTGRES and not mode.needs_upgrade:
        # Remember the backend even when there was nothing to move, so a later
        # removal of DATABASE_URL is detected instead of looking like a clone.
        state = storage_state.read_state()
        if state.get("active_backend") != storage_state.BACKEND_POSTGRES:
            storage_state.record_transition(
                backend=storage_state.BACKEND_POSTGRES,
                transition="use-postgres",
                url=storage_state.configured_database_url(),
            )

    set_mode(mode)
    return mode


async def _migrate_sqlite_into_postgres_under_lock() -> json_pg_migrate.MigrationResult:
    """Run the SQLite → PostgreSQL copy while holding the migration lock.

    Two API/worker containers booting at the same time must not migrate the same
    pair of databases concurrently. The lock is a PostgreSQL session-level
    advisory lock (the same one Alembic uses), so a second process waits, then
    finds nothing left to do because the state marker was updated.
    """

    from app.db.migration_lock import acquire_migration_lock, release_migration_lock

    url = storage_state.configured_database_url()
    holder = create_async_engine(url, pool_pre_ping=True)
    try:
        async with holder.connect() as connection:
            locked = await acquire_migration_lock(connection)
            try:
                # Re-read the marker: another process may have completed the
                # transition while this one waited for the lock.
                if not storage_state.sqlite_needs_sync():
                    logger.info(
                        "Local database already copied by another process; "
                        "skipping the transition."
                    )
                    return json_pg_migrate.MigrationResult(
                        direction="sqlite->postgres", counts={}
                    )
                return await json_pg_migrate.migrate_sqlite_to_postgres(
                    conflict_policy="source_wins"
                )
            finally:
                if locked:
                    await release_migration_lock(connection)
    finally:
        await holder.dispose()


async def migrate_from_postgres(url: str, session: AsyncSession | None = None) -> json_pg_migrate.MigrationResult:
    """Run the PostgreSQL → JSON export and flip the mode on success.

    On failure the mode stays ``migration_required`` and the exception message
    is already sanitized by the caller (see the storage endpoint).

    The engine is disposed afterwards: the cached engine points at whatever
    was opened at startup, so a transition without this would leave the process
    reading the previous backend until the next restart.
    """
    result = await json_pg_migrate.import_from_postgres(url)
    set_mode(refresh_mode())
    await rebuild_engine()
    return result


async def rebuild_engine() -> None:
    """Drop the cached engine so the next request re-resolves the backend."""
    from app.db import session as db_session

    await db_session.dispose_engine()
    try:
        await db_session.get_engine_and_sessionmaker()
    except Exception:  # pragma: no cover - the next request will retry
        logger.warning("Could not reopen the database engine after the switch", exc_info=True)
    await db_session.refresh_schema_state()
