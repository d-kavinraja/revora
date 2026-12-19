import asyncio
from logging.config import fileConfig

from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import async_engine_from_config

from alembic import context

# this is the Alembic Config object, which provides
# access to the values within the .ini file in use.
config = context.config

# Interpret the config file for Python logging.
# This line sets up loggers basically.
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# add your model's MetaData object here
# for 'autogenerate' support
import app.models  # noqa
from app.db.base import Base

target_metadata = Base.metadata

# other values from the config, defined by the needs of env.py,
# can be acquired:
# my_important_option = config.get_main_option("my_important_option")
# ... etc.

import os

from dotenv import load_dotenv

from app.core.config import ENV_FILE, settings
from app.db.migration_lock import acquire_migration_lock, release_migration_lock
from app.db.session import is_db_connectable

# Same absolute file the application reads, so `alembic upgrade head` and the
# API can never disagree about which database they are operating on.
load_dotenv(ENV_FILE)


def get_url():
    """Resolve the database the *application* would use.

    An empty ``DATABASE_URL`` means local-first mode. It must resolve to the
    embedded SQLite file inside ``REVORA_LOCAL_DATA_DIR`` — the same URL
    ``app.db.session`` builds — not to a checkout-relative ``./revora.db`` that
    the running app never touches.
    """
    configured = (settings.DATABASE_URL or os.getenv("DATABASE_URL") or "").strip()
    if not configured:
        from app.storage.local_workspace_store import local_database_url

        return local_database_url()
    if configured.startswith("sqlite"):
        return configured
    if not is_db_connectable(configured):
        # Never silently migrate a different (SQLite) database than the one
        # the operator configured: that hides outages and leaves the real
        # database unmigrated while the app thinks it is up to date.
        raise RuntimeError(
            "Configured DATABASE_URL is unreachable; refusing to fall back to "
            "SQLite. Restore database connectivity and rerun the migration."
        )
    return configured


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode.

    This configures the context with just a URL
    and not an Engine, though an Engine is acceptable
    here as well.  By skipping the Engine creation
    we don't even need a DBAPI to be available.

    Calls to context.execute() here emit the given string to the
    script output.

    """
    url = get_url()
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )

    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=target_metadata)

    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    """In this scenario we need to create an Engine
    and associate a connection with the context.

    """
    configuration = config.get_section(config.config_ini_section)
    configuration["sqlalchemy.url"] = get_url()
    connectable = async_engine_from_config(
        configuration,
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    async with connectable.connect() as connection:
        # Serialize concurrent runs (API + worker containers both migrate on
        # startup). No-op outside PostgreSQL; see app.db.migration_lock.
        locked = await acquire_migration_lock(connection)
        try:
            await connection.run_sync(do_run_migrations)
        finally:
            if locked:
                await release_migration_lock(connection)

    await connectable.dispose()


def run_migrations_online() -> None:
    """Run migrations in 'online' mode."""

    asyncio.run(run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
