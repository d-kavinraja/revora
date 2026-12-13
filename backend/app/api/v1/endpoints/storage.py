"""Storage transition endpoints.

Three routes, all credential-safe by construction:

``GET  /api/v1/storage/status``                  — what backend is active, and
    whether a downgrade migration is blocking the app.
``POST /api/v1/storage/migrate-from-postgres``    — export a previous PostgreSQL
    installation into local JSON storage (Flow 3).
``POST /api/v1/storage/migrate-to-postgres``      — trigger the JSON → PostgreSQL
    upgrade by hand (Flow 2); startup does this automatically.

No route ever echoes a connection URL. Errors that leave this module pass
through :func:`app.storage.storage_state.sanitize_error`, so a driver message
that quotes the DSN cannot leak the password to the browser.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import session as db_session
from app.db.session import get_db
from app.storage import coordinator, json_pg_migrate, storage_state

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/storage", tags=["storage"])


class MigrateFromPostgresRequest(BaseModel):
    # Bounded so a pathological payload cannot be used to hammer a host, and
    # never logged.
    database_url: str = Field(min_length=8, max_length=2048)


class MigrationSummary(BaseModel):
    direction: str
    counts: dict[str, int] = Field(default_factory=dict)
    backup: str | None = None
    resumed: bool = False
    warnings: list[str] = Field(default_factory=list)


class StorageStatus(BaseModel):
    status: str
    active_backend: str
    previous_backend: str | None = None
    needs_upgrade: bool = False
    fingerprint: str | None = None
    postgres_hint: dict = Field(default_factory=dict)
    local_counts: dict[str, int] = Field(default_factory=dict)
    reason: str = ""
    backups: list[dict] = Field(default_factory=list)
    can_migrate: bool = False
    #: The backend the process is *actually* connected to. ``active_backend``
    #: is the configured mode; this is the observed one. They must agree, and
    #: ``degraded`` is how a caller finds out when they do not.
    connected_backend: str | None = None
    degraded: bool = False
    schema_report: dict = Field(default_factory=dict)
    migrations: dict = Field(default_factory=dict)


@router.get("/status", response_model=StorageStatus)
async def storage_status() -> StorageStatus:
    """Current storage mode. Safe to call before sign-in."""
    mode = coordinator.current_mode()
    payload = mode.to_payload()
    state = db_session.engine_state()
    report = state.get("schema")
    return StorageStatus(
        **payload,
        backups=storage_state.list_backups(limit=5),
        can_migrate=mode.migration_required,
        connected_backend=state.get("backend"),
        degraded=bool(state.get("degraded")),
        schema_report=report.to_payload() if hasattr(report, "to_payload") else {},
        migrations=state.get("migrations") or {},
    )


@router.post("/migrate-from-postgres", response_model=MigrationSummary)
async def migrate_from_postgres(payload: MigrateFromPostgresRequest) -> MigrationSummary:
    """Export a previous PostgreSQL installation into local JSON storage.

    Allowed whenever the coordinator is in ``migration_required`` *or*
    PostgreSQL is not the active backend, so a user who removed
    ``DATABASE_URL`` by mistake can recover without editing files by hand.
    """
    mode = coordinator.current_mode()
    if mode.mode == storage_state.MODE_POSTGRES:
        # Exporting *from* PostgreSQL while PostgreSQL is the active backend
        # would leave two writers pointing at each other.
        raise HTTPException(
            status_code=409,
            detail={
                "code": "already_postgres",
                "message": "PostgreSQL is the active storage backend.",
            },
        )

    try:
        result = await coordinator.migrate_from_postgres(payload.database_url)
    except json_pg_migrate.MigrationError as exc:
        raise HTTPException(
            status_code=422,
            detail={"code": "migration_failed", "message": str(exc)},
        ) from exc
    except Exception as exc:  # driver errors, timeouts, auth failures
        logger.warning("PostgreSQL import failed: %s", type(exc).__name__)
        raise HTTPException(
            status_code=422,
            detail={
                "code": "migration_failed",
                "message": storage_state.sanitize_error(
                    str(exc), payload.database_url
                ),
            },
        ) from exc

    return MigrationSummary(**result.to_payload())


@router.post("/migrate-to-postgres", response_model=MigrationSummary)
async def migrate_to_postgres(db: AsyncSession = Depends(get_db)) -> MigrationSummary:
    """Copy the local workspace into the configured PostgreSQL database.

    Uses the relational copier (the embedded SQLite database), not the JSON
    mirror: the mirror is a byproduct of a previous export and does not contain
    review executions, findings, review jobs or anything written after it.
    """
    mode = coordinator.current_mode()
    if mode.mode != storage_state.MODE_POSTGRES:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "no_postgres",
                "message": "Set DATABASE_URL before upgrading to PostgreSQL.",
            },
        )
    try:
        result = await json_pg_migrate.migrate_sqlite_to_postgres(
            conflict_policy="source_wins"
        )
    except Exception as exc:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "migration_failed",
                "message": storage_state.sanitize_error(
                    str(exc), storage_state.configured_database_url()
                ),
            },
        ) from exc
    coordinator.refresh_mode()
    # The cached engine was built for the previous backend; reopen it so the
    # next request (and every worker) reads what was just written.
    await coordinator.rebuild_engine()
    return MigrationSummary(**result.to_payload())

