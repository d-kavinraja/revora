"""Read-only proof that an ``ENCRYPTION_KEY`` opens existing ciphertext.

A structurally valid Fernet key is not proof that it is the key an installation
was created with. This module answers the only question that matters: *do the
values already stored under the current key decrypt?*

It deliberately imports **nothing** from :mod:`app.core.config` or
:mod:`app.core.security`. Both require the mandatory settings to exist, and the
whole point of this probe is to run before those settings can be loaded (env
bootstrap / terminal recovery). Values are never logged or returned: only the
table and column that failed.

The same probe serves two callers:

* :mod:`app.storage.json_pg_migrate` proves the key against the **source**
  PostgreSQL before a single destination row is written.
* ``backend/scripts/bootstrap_env.py`` proves a recovered key against the local
  SQLite workspace or the configured PostgreSQL before writing it to
  ``backend/.env``.
"""

from __future__ import annotations

from dataclasses import dataclass

from cryptography.fernet import Fernet
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

#: Tables that hold Fernet ciphertext. Kept in sync with
#: ``app.storage.relational_migrate.ENCRYPTED_COLUMNS``; this module cannot
#: import that one because it pulls in ``app.core.security``.
ENCRYPTED_SOURCES: tuple[tuple[str, str], ...] = (
    ("api_keys", "encrypted_key"),
    ("repositories", "local_path_encrypted"),
)

#: Enough samples to make an accidental decrypt of unrelated data negligible
#: while keeping the query trivial.
PROBE_LIMIT = 5

VERDICT_VERIFIED = "verified"
VERDICT_WRONG_KEY = "wrong-key"
VERDICT_NO_SAMPLES = "no-samples"


class ProbeUnavailable(RuntimeError):
    """The probe could not run (connection refused, auth, timeout).

    The message is safe to print: it never contains a URL or a value.
    """


@dataclass(frozen=True)
class ProbeResult:
    """Outcome of a probe. ``table``/``column`` identify a failed source only."""

    checked: int = 0
    verdict: str = VERDICT_NO_SAMPLES
    table: str | None = None
    column: str | None = None

    @property
    def verified(self) -> bool:
        return self.verdict == VERDICT_VERIFIED


async def probe_engine(
    engine: AsyncEngine, key_material: str | None
) -> ProbeResult:
    """Decrypt up to ``PROBE_LIMIT`` ciphertexts per encrypted column.

    A missing table or column (an older schema) is skipped: there is nothing
    there to prove. A decryption failure on any value means the key is wrong
    and is reported immediately. A connection-level failure propagates as
    :class:`ProbeUnavailable` so callers can fail closed instead of guessing.
    """
    key = (key_material or "").strip()
    try:
        cipher = Fernet(key.encode("utf-8"))
    except Exception:
        # Format validation happens before this point; treat anything else as a
        # key that cannot open the data rather than echoing the Fernet error.
        return ProbeResult(verdict=VERDICT_WRONG_KEY)

    checked = 0
    try:
        async with engine.connect() as connection:
            for table_name, column_name in ENCRYPTED_SOURCES:
                statement = text(
                    f'SELECT "{column_name}" FROM "{table_name}" '
                    f'WHERE "{column_name}" IS NOT NULL LIMIT {PROBE_LIMIT}'
                )
                try:
                    values = (await connection.execute(statement)).scalars().all()
                except SQLAlchemyError:
                    # Older or partial schemas simply have nothing to check.
                    try:
                        await connection.rollback()
                    except SQLAlchemyError:
                        pass
                    continue
                for value in values:
                    if value in (None, ""):
                        continue
                    try:
                        cipher.decrypt(str(value).encode("utf-8"))
                    except Exception:
                        return ProbeResult(
                            checked=checked,
                            verdict=VERDICT_WRONG_KEY,
                            table=table_name,
                            column=column_name,
                        )
                    checked += 1
    except SQLAlchemyError as exc:
        raise ProbeUnavailable(
            "the database could not be reached, so the key could not be verified"
        ) from exc

    return ProbeResult(
        checked=checked,
        verdict=VERDICT_VERIFIED if checked else VERDICT_NO_SAMPLES,
    )


def to_async_url(url: str) -> str:
    """Normalize a user-supplied PostgreSQL URL for SQLAlchemy's async driver.

    This is the small subset of ``json_pg_migrate.normalize_postgres_url`` that
    the pre-settings bootstrap needs; the storage CLI already normalizes the
    same input before the migration starts.
    """
    value = (url or "").strip().lstrip("\ufeff").strip()
    if value[:1] in {'"', "'"} and value[-1:] == value[:1]:
        value = value[1:-1].strip()
    upper = value.upper()
    if upper.startswith("DATABASE_URL="):
        value = value.split("=", 1)[1].strip()
    if value.startswith("postgres://"):
        value = "postgresql://" + value[len("postgres://") :]
    if value.startswith("postgresql://"):
        value = "postgresql+asyncpg://" + value[len("postgresql://") :]
    return value


def is_postgres_url(url: str | None) -> bool:
    value = to_async_url(url or "").lower()
    return value.startswith(("postgresql://", "postgresql+asyncpg://"))


async def _probe_url(url: str, key_material: str | None) -> ProbeResult:
    engine = create_async_engine(
        to_async_url(url),
        pool_pre_ping=True,
        connect_args={
            "timeout": 8,
            "server_settings": {"default_transaction_read_only": "on"},
        },
    )
    try:
        return await probe_engine(engine, key_material)
    finally:
        await engine.dispose()


def probe_url(url: str, key_material: str | None) -> ProbeResult:
    """Synchronous wrapper for callers that run before any event loop exists."""
    import asyncio

    if not is_postgres_url(url):
        raise ProbeUnavailable("the configured database is not PostgreSQL")
    try:
        return asyncio.run(_probe_url(url, key_material))
    except ProbeUnavailable:
        raise
    except SQLAlchemyError as exc:
        raise ProbeUnavailable(
            "the configured PostgreSQL database could not be reached"
        ) from exc
