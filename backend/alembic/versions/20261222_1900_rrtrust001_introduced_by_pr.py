"""track whether each verified finding was introduced by the reviewed PR

Adds a nullable boolean to verification_results so pre-existing/context-line
findings can be distinguished from findings on lines added by the pull
request. Additive and backward compatible; legacy rows remain NULL.

Revision ID: rrtrust001
Revises: rrfix001
Create Date: 2026-12-22 19:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "rrtrust001"
down_revision: str | None = "rrfix001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _columns(table: str) -> set[str]:
    inspector = sa.inspect(op.get_bind())
    if table not in inspector.get_table_names():
        return set()
    return {column["name"] for column in inspector.get_columns(table)}


def upgrade() -> None:
    columns = _columns("verification_results")
    if columns and "introduced_by_pr" not in columns:
        op.add_column(
            "verification_results",
            sa.Column("introduced_by_pr", sa.Boolean(), nullable=True),
        )


def downgrade() -> None:
    columns = _columns("verification_results")
    if "introduced_by_pr" in columns:
        with op.batch_alter_table("verification_results") as batch_op:
            batch_op.drop_column("introduced_by_pr")
