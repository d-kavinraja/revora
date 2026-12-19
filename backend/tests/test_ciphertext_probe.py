"""The read-only ciphertext probe that proves an ENCRYPTION_KEY is the right one.

A structurally valid Fernet key is not proof: only decrypting values that are
already stored proves it. These tests cover the three verdicts and the
"cannot reach the database" failure that callers must fail closed on.
"""

from __future__ import annotations

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import text
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import create_async_engine

from app.storage import ciphertext_probe

pytestmark = pytest.mark.anyio


def _key() -> str:
    return Fernet.generate_key().decode()


async def _engine(tmp_path, *, encrypted_value: str | None = None):
    engine = create_async_engine(f"sqlite+aiosqlite:///{(tmp_path / 'probe.db').as_posix()}")
    async with engine.begin() as connection:
        await connection.execute(
            text("create table api_keys (id text primary key, encrypted_key text)")
        )
        await connection.execute(
            text(
                "create table repositories "
                "(id text primary key, local_path_encrypted text)"
            )
        )
        if encrypted_value is not None:
            await connection.execute(
                text("insert into api_keys (id, encrypted_key) values ('k1', :value)"),
                {"value": encrypted_value},
            )
    return engine


async def test_verified_key_decrypts_stored_values(tmp_path):
    key = _key()
    ciphertext = Fernet(key.encode()).encrypt(b"sk-live").decode()
    engine = await _engine(tmp_path, encrypted_value=ciphertext)
    try:
        result = await ciphertext_probe.probe_engine(engine, key)
    finally:
        await engine.dispose()

    assert result.verdict == ciphertext_probe.VERDICT_VERIFIED
    assert result.verified is True
    assert result.checked == 1


async def test_wrong_key_is_reported_with_the_source_column(tmp_path):
    ciphertext = Fernet(_key().encode()).encrypt(b"sk-live").decode()
    engine = await _engine(tmp_path, encrypted_value=ciphertext)
    try:
        result = await ciphertext_probe.probe_engine(engine, _key())
    finally:
        await engine.dispose()

    assert result.verdict == ciphertext_probe.VERDICT_WRONG_KEY
    assert result.verified is False
    assert (result.table, result.column) == ("api_keys", "encrypted_key")


async def test_no_stored_values_is_not_proof(tmp_path):
    engine = await _engine(tmp_path)
    try:
        result = await ciphertext_probe.probe_engine(engine, _key())
    finally:
        await engine.dispose()

    assert result.verdict == ciphertext_probe.VERDICT_NO_SAMPLES
    assert result.verified is False


async def test_malformed_key_is_wrong_not_an_exception(tmp_path):
    engine = await _engine(tmp_path, encrypted_value="whatever")
    try:
        result = await ciphertext_probe.probe_engine(engine, "not-a-fernet-key")
    finally:
        await engine.dispose()

    assert result.verdict == ciphertext_probe.VERDICT_WRONG_KEY


async def test_unreachable_database_raises_probe_unavailable():
    # A driver-level failure must surface, not be mistaken for "no samples".
    with pytest.raises(ciphertext_probe.ProbeUnavailable):
        await ciphertext_probe.probe_engine(_BrokenEngine(), _key())


class _BrokenEngine:
    def connect(self):
        raise OperationalError("select 1", {}, Exception("down"))

    async def dispose(self):
        return None


def test_probe_url_rejects_non_postgres_urls():
    with pytest.raises(ciphertext_probe.ProbeUnavailable):
        ciphertext_probe.probe_url("sqlite+aiosqlite:///local.db", _key())


def test_sources_stay_in_sync_with_the_copy_engine():
    # relational_migrate cannot be imported by the probe itself (it pulls in
    # Settings), so guard the duplicated table/column list with a test.
    from app.storage.relational_migrate import ENCRYPTED_COLUMNS

    expected = tuple(
        (table, column) for table, columns in ENCRYPTED_COLUMNS.items() for column in columns
    )
    assert ciphertext_probe.ENCRYPTED_SOURCES == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("postgres://u:p@h/db", "postgresql+asyncpg://u:p@h/db"),
        ("postgresql://u:p@h/db", "postgresql+asyncpg://u:p@h/db"),
        ('  "postgresql://u:p@h/db"  ', "postgresql+asyncpg://u:p@h/db"),
        ("DATABASE_URL=postgresql://u:p@h/db", "postgresql+asyncpg://u:p@h/db"),
    ],
)
def test_to_async_url_normalizes_supported_forms(raw, expected):
    assert ciphertext_probe.to_async_url(raw) == expected
