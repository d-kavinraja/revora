"""create the indexes the models declare but PostgreSQL never received

``index=True`` on a mapped column adds an ``Index`` to ``Base.metadata``, so a
local-first install gets it from ``create_all``/``schema_sync``. Alembic only
creates what a revision says, and four indexes were never added:

* ``installations.ix_installations_app_id``
* ``operation_jobs.ix_operation_jobs_operation_type``
* ``operation_jobs.ix_operation_jobs_user_id``
* ``operation_jobs.ix_operation_jobs_status``

Nothing was broken by the omission, but the two backends had different physical
schemas for the same application version, and a schema-compatibility check that
compares against the models has to treat that as drift. ``operation_jobs`` is
polled by the worker loop on ``status`` and filtered by ``user_id`` and
``operation_type``, so the indexes matter for latency as the table grows.

The revision is idempotent: it inspects first and creates only what is absent,
so it is safe on a database that already grew the index by hand.

Revision ID: rrschema001
Revises: rrdiff001
Create Date: 2026-12-13 09:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "rrschema001"
down_revision: str | None = "rrdiff001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: (table, index name, columns)
_INDEXES: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("installations", "ix_installations_app_id", ("app_id",)),
    ("operation_jobs", "ix_operation_jobs_operation_type", ("operation_type",)),
    ("operation_jobs", "ix_operation_jobs_user_id", ("user_id",)),
    ("operation_jobs", "ix_operation_jobs_status", ("status",)),
)


def _existing_indexes(table: str) -> set[str]:
    inspector = sa.inspect(op.get_bind())
    try:
        return {index["name"] for index in inspector.get_indexes(table)}
    except Exception:  # pragma: no cover - table missing on an odd install
        return set()


def upgrade() -> None:
    for table, name, columns in _INDEXES:
        if name in _existing_indexes(table):
            continue
        op.create_index(name, table, list(columns), unique=False)


def downgrade() -> None:
    for table, name, _columns in reversed(_INDEXES):
        if name in _existing_indexes(table):
            op.drop_index(name, table_name=table)
