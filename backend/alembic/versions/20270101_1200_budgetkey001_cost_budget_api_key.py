"""let a cost budget cover a single API key

Adds a nullable ``api_key_id`` to cost_budgets. Additive: existing budgets keep
NULL and go on covering every key. Deleting a key deletes its budgets, because
clearing the column instead would widen them to the whole account.

Revision ID: budgetkey001
Revises: aiapinetwork001
Create Date: 2027-01-01 12:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "budgetkey001"
down_revision: str | None = "aiapinetwork001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

FOREIGN_KEY = "fk_cost_budgets_api_key_id_api_keys"


def upgrade() -> None:
    with op.batch_alter_table("cost_budgets") as batch_op:
        batch_op.add_column(sa.Column("api_key_id", sa.Uuid(), nullable=True))
        batch_op.create_foreign_key(
            FOREIGN_KEY, "api_keys", ["api_key_id"], ["id"], ondelete="CASCADE"
        )
        batch_op.create_index("ix_cost_budgets_api_key_id", ["api_key_id"])


def downgrade() -> None:
    # Without the column a budget of one key would cover the whole account.
    op.execute("DELETE FROM cost_budgets WHERE api_key_id IS NOT NULL")
    with op.batch_alter_table("cost_budgets") as batch_op:
        batch_op.drop_index("ix_cost_budgets_api_key_id")
        batch_op.drop_constraint(FOREIGN_KEY, type_="foreignkey")
        batch_op.drop_column("api_key_id")
