"""add analytics attribution to llm_request_log

Revision ID: anl001_llm_surface
Revises: kllmcloud001
Create Date: 2026-11-28 12:00:00.000000

Additive only. Gives every LLM request a server-assigned ``surface`` (which
product surface issued it) and a ``usage_source`` (how trustworthy its token
and cost figures are), plus the ``(user_id, started_at)`` index the usage
dashboards need to scan one user's requests over a time window.

Existing rows are preserved untouched:

- ``surface`` stays NULL, meaning *unclassified*. That is deliberately
  different from a guessed value; scripts/backfill_analytics_schema.py can
  refine it later, and only where there is real evidence.
- ``usage_source`` is NOT NULL and defaults to 'unknown' so a legacy row can
  never be mistaken for provider-reported usage. PostgreSQL 11+ stores the
  default in the catalog, so this does not rewrite the table.

Column and index creation is guarded with inspector checks, matching the
convention used by the other migrations, so a partially applied run can be
re-run safely. Batch mode keeps the same script valid on SQLite, where
dropping a column in the downgrade requires a table rebuild.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "anl001_llm_surface"
down_revision: Union[str, None] = "kllmcloud001"
branch_labels: Union[Sequence[str], None] = None
depends_on: Union[str, None] = None

_TABLE = "llm_request_log"
_INDEX_NAME = "ix_llm_request_log_user_started"


def _columns() -> set[str]:
    return {col["name"] for col in sa.inspect(op.get_bind()).get_columns(_TABLE)}


def _indexes() -> set[str]:
    return {idx["name"] for idx in sa.inspect(op.get_bind()).get_indexes(_TABLE)}


def upgrade() -> None:
    columns = _columns()
    indexes = _indexes()

    with op.batch_alter_table(_TABLE) as batch_op:
        if "surface" not in columns:
            batch_op.add_column(
                sa.Column("surface", sa.String(length=32), nullable=True)
            )
        if "usage_source" not in columns:
            batch_op.add_column(
                sa.Column(
                    "usage_source",
                    sa.String(length=16),
                    nullable=False,
                    server_default=sa.text("'unknown'"),
                )
            )
        if _INDEX_NAME not in indexes:
            batch_op.create_index(_INDEX_NAME, ["user_id", "started_at"])


def downgrade() -> None:
    columns = _columns()
    indexes = _indexes()

    with op.batch_alter_table(_TABLE) as batch_op:
        if _INDEX_NAME in indexes:
            batch_op.drop_index(_INDEX_NAME)
        if "usage_source" in columns:
            batch_op.drop_column("usage_source")
        if "surface" in columns:
            batch_op.drop_column("surface")
