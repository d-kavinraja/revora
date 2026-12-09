"""Local Review snapshots: captured file contents columns.

``lclrev001`` created ``local_review_snapshots`` in two shapes while it was
being developed: databases that ran an early build of the migration (or had
the table created before it) lack the encrypted file-contents columns the
model now expects, so snapshot reads/writes fail with UndefinedColumn.
This revision adds the missing columns in place; on databases already at
the final ``lclrev001`` shape it is a no-op. Fresh installs are unaffected.

Revision ID: lclrev002
Revises: lclrev001
Create Date: 2026-12-09 19:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "lclrev002"
down_revision: str | None = "lclrev001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSON_TYPE = sa.JSON().with_variant(postgresql.JSONB, "postgresql")


def _columns(table: str) -> set[str]:
    inspector = sa.inspect(op.get_bind())
    if table not in inspector.get_table_names():
        return set()
    return {column["name"] for column in inspector.get_columns(table)}


def upgrade() -> None:
    columns = _columns("local_review_snapshots")
    if not columns:
        return
    if "file_contents_text" not in columns:
        op.add_column(
            "local_review_snapshots",
            sa.Column("file_contents_text", sa.Text(), nullable=True),
        )
    if "content_omitted" not in columns:
        op.add_column(
            "local_review_snapshots",
            sa.Column(
                "content_omitted",
                JSON_TYPE,
                nullable=False,
                server_default="{}",
            ),
        )


def downgrade() -> None:
    columns = _columns("local_review_snapshots")
    if "content_omitted" in columns:
        op.drop_column("local_review_snapshots", "content_omitted")
    if "file_contents_text" in columns:
        op.drop_column("local_review_snapshots", "file_contents_text")
