"""Review workspace policies and finding feedback

Revision ID: rw001_workspace
Revises: r3p0s0urc3s001
Create Date: 2026-08-14 12:00:00.000000

Additive only: per-repository review policies and reviewer annotations on
verified findings. Existing reviews and verification rows are untouched.
"""
from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "rw001_workspace"
down_revision: str | Sequence[str] | None = "r3p0s0urc3s001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "repository_review_policies",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("repo_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "persona", sa.String(length=40), server_default="balanced", nullable=False
        ),
        sa.Column(
            "strictness",
            sa.String(length=20),
            server_default="standard",
            nullable=False,
        ),
        sa.Column("custom_instructions", sa.Text(), nullable=True),
        sa.Column(
            "enabled_agents",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "enabled_skills",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "enabled_categories",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "ignore_patterns",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("updated_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["repo_id"], ["repositories.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["updated_by"], ["users.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "repo_id", name="uq_repository_review_policies_repo_id"
        ),
    )
    op.create_index(
        op.f("ix_repository_review_policies_repo_id"),
        "repository_review_policies",
        ["repo_id"],
    )

    op.create_table(
        "review_finding_feedback",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("review_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("finding_id", sa.String(length=100), nullable=False),
        sa.Column("fingerprint", sa.String(length=64), nullable=True),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("verdict", sa.String(length=20), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["review_id"], ["reviews.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "review_id",
            "finding_id",
            "user_id",
            name="uq_review_finding_feedback_review_finding_user",
        ),
    )
    op.create_index(
        op.f("ix_review_finding_feedback_review_id"),
        "review_finding_feedback",
        ["review_id"],
    )
    op.create_index(
        op.f("ix_review_finding_feedback_finding_id"),
        "review_finding_feedback",
        ["finding_id"],
    )
    op.create_index(
        op.f("ix_review_finding_feedback_user_id"),
        "review_finding_feedback",
        ["user_id"],
    )


def downgrade() -> None:
    op.drop_index(
        op.f("ix_review_finding_feedback_user_id"),
        table_name="review_finding_feedback",
    )
    op.drop_index(
        op.f("ix_review_finding_feedback_finding_id"),
        table_name="review_finding_feedback",
    )
    op.drop_index(
        op.f("ix_review_finding_feedback_review_id"),
        table_name="review_finding_feedback",
    )
    op.drop_table("review_finding_feedback")
    op.drop_index(
        op.f("ix_repository_review_policies_repo_id"),
        table_name="repository_review_policies",
    )
    op.drop_table("repository_review_policies")
