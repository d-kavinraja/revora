"""Repository visibility as the single source of truth

Revision ID: rvvis001
Revises: analysis_sse001
Create Date: 2026-12-05 12:00:00.000000

`repositories.is_private` previously defaulted to ``false``, which asserts
"public" for a row nobody had verified — most visibly for local checkouts,
where the old code also forced ``true``. This migration makes the boolean
nullable (NULL = not verified) and introduces the authoritative
``visibility`` column (``public`` | ``private`` | ``internal`` | ``unknown``)
plus ``visibility_fetched_at`` so a verified value can be cached instead of
re-fetched per card.

Backfill:
* GitHub rows: visibility derived from the explicit boolean GitHub reported.
* Local rows: visibility ``unknown`` and ``is_private`` NULL, because nothing
  ever verified their remote. The value is filled in the next time the owner
  opens the repository (or presses "Refresh metadata").

Downgrade restores the previous NOT NULL boolean (unverified rows become
``false``, matching the old default) and drops the added columns.
"""
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "rvvis001"
down_revision: str | Sequence[str] | None = "analysis_sse001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "repositories",
        sa.Column(
            "visibility",
            sa.String(length=16),
            server_default="unknown",
            nullable=False,
        ),
    )
    op.add_column(
        "repositories",
        sa.Column(
            "visibility_fetched_at",
            sa.DateTime(timezone=True),
            nullable=True,
        ),
    )
    op.alter_column(
        "repositories",
        "is_private",
        existing_type=sa.Boolean(),
        nullable=True,
        server_default=None,
    )

    # GitHub rows: GitHub answered the question, so record the answer.
    op.execute(
        """
        UPDATE repositories
        SET visibility = CASE WHEN is_private THEN 'private' ELSE 'public' END
        WHERE source_kind <> 'local_fs'
        """
    )
    op.execute(
        """
        UPDATE repositories
        SET visibility_fetched_at = COALESCE(last_synced_at, created_at)
        WHERE source_kind <> 'local_fs'
          AND visibility <> 'unknown'
        """
    )

    # Local rows: never assert a visibility that was never verified.
    op.execute(
        """
        UPDATE repositories
        SET is_private = NULL,
            visibility = 'unknown',
            visibility_fetched_at = NULL
        WHERE source_kind = 'local_fs'
        """
    )


def downgrade() -> None:
    # Restore the old NOT NULL boolean; unverified rows fall back to the old
    # default of false.
    op.execute(
        """
        UPDATE repositories
        SET is_private = CASE WHEN visibility = 'private' THEN TRUE ELSE FALSE END
        WHERE is_private IS NULL
        """
    )
    op.alter_column(
        "repositories",
        "is_private",
        existing_type=sa.Boolean(),
        nullable=False,
        server_default=sa.false(),
    )
    op.drop_column("repositories", "visibility_fetched_at")
    op.drop_column("repositories", "visibility")
