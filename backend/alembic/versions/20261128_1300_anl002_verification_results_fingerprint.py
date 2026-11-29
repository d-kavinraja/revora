"""add fingerprint and normalized_path to verification_results

Revision ID: anl002_verify_fp
Revises: anl001_llm_surface
Create Date: 2026-11-28 13:00:00.000000

Additive only. ``fingerprint`` is the content identity of a finding, stable
across reviews, so the analytics dashboard can answer "is this the same
problem we saw last month?" instead of counting every detection as new.
``normalized_path`` is the same file path with Windows separators and
leading './' stripped, so path hotspots group correctly across hosts.

Both columns are nullable, so every existing row is preserved as-is and
reads back exactly as before. Historical rows are NOT given a guessed
fingerprint by this migration: scripts/backfill_analytics_schema.py fills
them from stored columns, on demand, with an explicit --apply.

Indexes are composite and prefixed by ``review_id`` because every analytics
query is scoped to a user's reviews first. A standalone fingerprint index is
deliberately not created: it would not be used by those access paths and
would only cost write throughput on the busiest insert in the system.

Guarded with inspector checks and batch mode for the same reasons as the
preceding migration.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "anl002_verify_fp"
down_revision: Union[str, None] = "anl001_llm_surface"
branch_labels: Union[Sequence[str], None] = None
depends_on: Union[str, None] = None

_TABLE = "verification_results"
_INDEXES = (
    ("ix_verification_results_review_fingerprint", "fingerprint"),
    ("ix_verification_results_review_path", "normalized_path"),
)


def _columns() -> set[str]:
    return {col["name"] for col in sa.inspect(op.get_bind()).get_columns(_TABLE)}


def _indexes() -> set[str]:
    return {idx["name"] for idx in sa.inspect(op.get_bind()).get_indexes(_TABLE)}


def upgrade() -> None:
    columns = _columns()
    indexes = _indexes()

    with op.batch_alter_table(_TABLE) as batch_op:
        if "fingerprint" not in columns:
            batch_op.add_column(
                sa.Column("fingerprint", sa.String(length=64), nullable=True)
            )
        if "normalized_path" not in columns:
            batch_op.add_column(
                sa.Column(
                    "normalized_path", sa.String(length=500), nullable=True
                )
            )
        for name, column in _INDEXES:
            if name not in indexes:
                batch_op.create_index(name, ["review_id", column])


def downgrade() -> None:
    columns = _columns()
    indexes = _indexes()

    with op.batch_alter_table(_TABLE) as batch_op:
        for name, _column in _INDEXES:
            if name in indexes:
                batch_op.drop_index(name)
        if "normalized_path" in columns:
            batch_op.drop_column("normalized_path")
        if "fingerprint" in columns:
            batch_op.drop_column("fingerprint")
