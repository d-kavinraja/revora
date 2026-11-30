"""Tests for the Alembic advisory lock helper (Phase 0).

The PostgreSQL branch cannot be exercised here (the suite runs on SQLite),
so these tests pin the properties that keep the lock safe everywhere else:
a stable in-range key, and a strictly no-op behaviour on other dialects.
"""

import pytest

from app.db.migration_lock import (
    acquire_migration_lock,
    migration_lock_key,
    release_migration_lock,
    supports_advisory_lock,
)


def test_lock_key_is_stable_and_fits_in_bigint():
    key = migration_lock_key()

    assert isinstance(key, int)
    assert key == migration_lock_key()
    assert -(2**63) <= key < 2**63


def test_postgresql_supports_advisory_locks():
    assert supports_advisory_lock("postgresql") is True


@pytest.mark.parametrize("dialect", ["sqlite", "mysql", "mssql", "", None])
def test_other_dialects_report_no_support(dialect):
    assert supports_advisory_lock(dialect) is False


async def test_acquire_is_a_noop_on_sqlite(test_db):
    connection = await test_db.connection()

    assert await acquire_migration_lock(connection) is False


async def test_release_is_a_safe_noop_on_sqlite(test_db):
    connection = await test_db.connection()

    await release_migration_lock(connection)
