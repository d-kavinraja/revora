"""local storage tables for the JSON <-> PostgreSQL transition

Analysis runs and usage events were JSON-only. Without a relational home a
JSON -> PostgreSQL upgrade had nowhere lossless to put them, so the transition
would have dropped history. This revision adds the two mirror tables.

Idempotent: every step checks the inspector first, so a database that already
has the tables (or a partially applied run) upgrades cleanly.

Revision ID: rmstor001
Revises: rmrestr001
Create Date: 2026-12-08 10:00:00
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "rmstor001"
down_revision: Union[str, None] = "rmrestr001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

JSON_TYPE = sa.JSON().with_variant(postgresql.JSONB, "postgresql")
UUID_TYPE = sa.Uuid(as_uuid=True).with_variant(postgresql.UUID(as_uuid=True), "postgresql")


def _tables() -> set[str]:
    return set(sa.inspect(op.get_bind()).get_table_names())


def _indexes(table: str) -> set[str]:
    inspector = sa.inspect(op.get_bind())
    return {index["name"] for index in inspector.get_indexes(table)}


def upgrade() -> None:
    tables = _tables()

    if "local_analysis_runs" not in tables:
        op.create_table(
            "local_analysis_runs",
            sa.Column("id", UUID_TYPE, primary_key=True, nullable=False),
            sa.Column("repository_id", UUID_TYPE, nullable=True),
            sa.Column("owner_id", UUID_TYPE, nullable=True),
            sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column(
                "status", sa.String(length=32), nullable=False, server_default="unknown"
            ),
            sa.Column("payload", JSON_TYPE, nullable=False, server_default="{}"),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.text("now()"),
            ),
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.text("now()"),
            ),
        )

    indexes = _indexes("local_analysis_runs") if "local_analysis_runs" in _tables() else set()
    if "ix_local_analysis_runs_repository" not in indexes:
        op.create_index(
            "ix_local_analysis_runs_repository",
            "local_analysis_runs",
            ["repository_id", "started_at"],
        )
    if "ix_local_analysis_runs_owner" not in indexes:
        op.create_index(
            "ix_local_analysis_runs_owner",
            "local_analysis_runs",
            ["owner_id", "started_at"],
        )

    tables = _tables()
    if "local_usage_events" not in tables:
        op.create_table(
            "local_usage_events",
            sa.Column("id", UUID_TYPE, primary_key=True, nullable=False),
            sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column(
                "kind", sa.String(length=48), nullable=False, server_default="usage"
            ),
            sa.Column("repository_id", UUID_TYPE, nullable=True),
            sa.Column("payload", JSON_TYPE, nullable=False, server_default="{}"),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.text("now()"),
            ),
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.text("now()"),
            ),
        )

    indexes = _indexes("local_usage_events") if "local_usage_events" in _tables() else set()
    if "ix_local_usage_events_occurred_at" not in indexes:
        op.create_index(
            "ix_local_usage_events_occurred_at", "local_usage_events", ["occurred_at"]
        )
    if "ix_local_usage_events_repository" not in indexes:
        op.create_index(
            "ix_local_usage_events_repository",
            "local_usage_events",
            ["repository_id", "occurred_at"],
        )


def downgrade() -> None:
    tables = _tables()
    if "local_usage_events" in tables:
        op.drop_table("local_usage_events")
    if "local_analysis_runs" in tables:
        op.drop_table("local_analysis_runs")
