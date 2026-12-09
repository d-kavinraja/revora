"""Runtime owner of "which storage backend is authoritative right now".

``storage_state.detect_mode()`` is pure; this module caches its answer for the
process, runs the automatic JSON → PostgreSQL upgrade on startup, and lets a
completed migration flip the mode without a restart.

Everything the rest of the app needs is one call: :func:`current_mode`.
"""

from __future__ import annotations

import logging

from sqlalchemy.ext.asyncio import AsyncSession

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
    """Decide the storage mode, and upgrade JSON → PostgreSQL when due.

    Called once from the application lifespan, after the database engine is
    usable. Never raises: a failed upgrade must not stop the app from booting,
    because PostgreSQL itself is fine — only the copy of the old JSON data is
    unfinished, and the next start retries it.
    """
    mode = refresh_mode()

    if mode.mode == storage_state.MODE_MIGRATION_REQUIRED:
        logger.warning(
            "PostgreSQL was configured previously and DATABASE_URL is now empty; "
            "local JSON storage is blocked until the migration is completed."
        )
        return mode

    if mode.mode == storage_state.MODE_POSTGRES and mode.needs_upgrade:
        # First transition gets a pre-upgrade snapshot; later boots are just a
        # sync of the telemetry that keeps landing in JSON, so no new backup.
        first_time = mode.previous_backend != storage_state.BACKEND_POSTGRES
        logger.info(
            "Local JSON records found; %s PostgreSQL",
            "upgrading them into" if first_time else "syncing them with",
        )
        try:
            async with session_factory() as session:
                result = await json_pg_migrate.export_to_postgres(session, backup=first_time)
        except Exception:  # pragma: no cover - defensive: startup must survive
            logger.exception("JSON → PostgreSQL upgrade failed; will retry on next start")
            return mode
        if result.counts:
            storage_state.record_transition(
                backend=storage_state.BACKEND_POSTGRES,
                transition="json->postgres",
                url=storage_state.configured_database_url(),
            )
            # Remember exactly which JSON contents PostgreSQL now holds, so the
            # next boot only syncs when new telemetry has actually arrived.
            storage_state.mark_json_synced()
            logger.info("Upgrade finished: %s", result.counts)
            mode = refresh_mode()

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


async def migrate_from_postgres(url: str, session: AsyncSession | None = None) -> json_pg_migrate.MigrationResult:
    """Run the PostgreSQL → JSON export and flip the mode on success.

    On failure the mode stays ``migration_required`` and the exception message
    is already sanitized by the caller (see the storage endpoint).
    """
    result = await json_pg_migrate.import_from_postgres(url)
    set_mode(refresh_mode())
    return result
