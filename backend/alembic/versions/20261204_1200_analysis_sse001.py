"""Additive migration: analysis_events table for SSE live progress (Problem 2).

Revision ID: analysis_sse001
Revises: rw001_workspace
Create Date: 2026-12-04 12:00:00.000000

Additive only. NOT applied to production by this change.
"""
from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "analysis_sse001"
down_revision: str | Sequence[str] | None = "rw001_workspace"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSON_TYPE = sa.JSON().with_variant(postgresql.JSONB, "postgresql")


def upgrade() -> None:
    op.create_table(
        "analysis_events",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "operation_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("operation_jobs.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("repository_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("owner_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("seq", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("type", sa.String(length=64), nullable=False),
        sa.Column("task_id", sa.String(length=100), nullable=True),
        sa.Column("stage", sa.String(length=100), nullable=True),
        sa.Column("progress_current", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("progress_total", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("payload", JSON_TYPE, nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    )
    op.create_index("ix_analysis_events_operation_id", "analysis_events", ["operation_id"])
    op.create_index("ix_analysis_events_repository_id", "analysis_events", ["repository_id"])
    op.create_index("ix_analysis_events_owner_id", "analysis_events", ["owner_id"])
    op.create_index("ix_analysis_events_type", "analysis_events", ["type"])


def downgrade() -> None:
    op.drop_index("ix_analysis_events_type", table_name="analysis_events")
    op.drop_index("ix_analysis_events_owner_id", table_name="analysis_events")
    op.drop_index("ix_analysis_events_repository_id", table_name="analysis_events")
    op.drop_index("ix_analysis_events_operation_id", table_name="analysis_events")
    op.drop_table("analysis_events")
