"""store the reviewed PR diff on each GitHub execution

A GitHub rerun previously re-fetched the diff (and clone) live through the
installation token, gated by the persisted installation lifecycle state. A
stale ``configuration_error`` therefore blocked rerunning a review whose
exact diff had already been fetched and reviewed once. Persisting the
encrypted diff (plus its SHA-256 digest) on the execution lets a rerun
reuse the original change set without live GitHub access; executions whose
diff exceeded the storage cap keep NULL and their reruns validate live
access first, as before.

Revision ID: rrdiff001
Revises: lclrev002
Create Date: 2026-12-10 12:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "rrdiff001"
down_revision: str | None = "lclrev002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _columns(table: str) -> set[str]:
    inspector = sa.inspect(op.get_bind())
    if table not in inspector.get_table_names():
        return set()
    return {column["name"] for column in inspector.get_columns(table)}


def upgrade() -> None:
    columns = _columns("review_executions")
    if not columns:
        return
    if "diff_text" not in columns:
        op.add_column(
            "review_executions",
            sa.Column("diff_text", sa.Text(), nullable=True),
        )
    if "diff_digest" not in columns:
        op.add_column(
            "review_executions",
            sa.Column("diff_digest", sa.String(length=64), nullable=True),
        )


def downgrade() -> None:
    columns = _columns("review_executions")
    if "diff_digest" in columns:
        op.drop_column("review_executions", "diff_digest")
    if "diff_text" in columns:
        op.drop_column("review_executions", "diff_text")
