"""Remove the retired Model Lab feature-flag rows.

Model Lab (Model Lab itself, MouthMap and BotaniQ) was removed from the
product: its routers, services, schemas, SQLAlchemy models and frontend pages
are gone, so the three feature-flag rows no longer gate anything. Leaving them
behind would keep three dead toggles in the admin console and in the public
`/platform/features` payload.

The `mouthmap_inference_runs` and `botaniq_inference_runs` tables are kept: the
migration that created them is part of the deployed history, the rows are inert
without the models, and dropping user data is not reversible.

Revision ID: rmlab001
Revises: rvvis001
"""

from __future__ import annotations

from typing import Union

import sqlalchemy as sa
from alembic import op

revision: str = "rmlab001"
down_revision: Union[str, None] = "rvvis001"
branch_labels: Union[str, tuple[str, ...], None] = None
depends_on: Union[str, tuple[str, ...], None] = None

RETIRED_FLAGS = ("model_lab", "mouthmap", "botaniq")

_feature_flags = sa.table(
    "feature_flags",
    sa.column("key", sa.String(50)),
    sa.column("status", sa.String(20)),
    sa.column("message", sa.String(300)),
)


def upgrade() -> None:
    op.execute(
        sa.text("DELETE FROM feature_flags WHERE key IN ('model_lab', 'mouthmap', 'botaniq')")
    )


def downgrade() -> None:
    conn = op.get_bind()
    existing = {
        row[0]
        for row in conn.execute(sa.text("SELECT key FROM feature_flags"))
    }
    rows = [
        {"key": key, "status": "enabled", "message": None}
        for key in RETIRED_FLAGS
        if key not in existing
    ]
    if rows:
        op.bulk_insert(_feature_flags, rows)
