"""PostgreSQL advisory lock guarding Alembic migrations.

The deployment runs ``alembic upgrade head`` in more than one container (the
API and the review worker), so two processes can attempt to migrate the same
database at the same moment. Alembic has no cross-process mutual exclusion of
its own, and a lost race surfaces as duplicate objects, a permission error, or
a half-applied revision.

This module takes a PostgreSQL *session-level* advisory lock for the duration
of a migration run:

* PostgreSQL blocks until the lock is free, then holds it for the run.
* Any other dialect (the zero-config local SQLite workflow, tests) is a no-op.

Session-level locks are released when the connection closes, so a crashed
process cannot leave a stale lock behind. Releasing is best-effort: an unlock
failure must never mask the error that aborted the migration.
"""

from __future__ import annotations

import hashlib
import logging

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

logger = logging.getLogger(__name__)

POSTGRESQL_DIALECT = "postgresql"

# Bump the version only with a deliberate rollover: during that one deploy,
# old and new processes would no longer exclude each other.
_LOCK_NAMESPACE = b"revora:alembic:migration-lock:v1"


def migration_lock_key() -> int:
    """Return the signed 64-bit advisory lock key.

    Derived from a fixed namespace, so every process computes the same value.
    ``signed=True`` keeps the result inside the PostgreSQL ``bigint`` range.
    """
    digest = hashlib.sha256(_LOCK_NAMESPACE).digest()
    return int.from_bytes(digest[:8], "big", signed=True)


def supports_advisory_lock(dialect_name: str | None) -> bool:
    """Whether this dialect offers advisory locks."""
    return dialect_name == POSTGRESQL_DIALECT


async def acquire_migration_lock(connection: AsyncConnection) -> bool:
    """Block until the migration lock is held; report whether it is ours."""
    if not supports_advisory_lock(connection.dialect.name):
        return False

    key = migration_lock_key()
    await connection.execute(text("SELECT pg_advisory_lock(:key)"), {"key": key})
    # execute() autobegins a transaction. Commit it so that Alembic owns the
    # migration transaction: a transaction left open here would turn
    # ``context.begin_transaction()`` into a no-op and the migration would
    # never be committed. A session-level advisory lock survives COMMIT.
    await connection.commit()
    logger.info("Acquired Alembic migration advisory lock (key=%s)", key)
    return True


async def release_migration_lock(connection: AsyncConnection) -> None:
    """Release the migration lock. Never raises."""
    if not supports_advisory_lock(connection.dialect.name):
        return

    try:
        await connection.execute(
            text("SELECT pg_advisory_unlock(:key)"),
            {"key": migration_lock_key()},
        )
        await connection.commit()
    except Exception:  # pragma: no cover - defensive path
        logger.debug("Could not release Alembic migration lock", exc_info=True)
