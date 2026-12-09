"""Remove the retired Hosted Models and Speech platform-setting rows.

Hosted Models (`hosted-ollama`) and Speech (private speech-to-text) were
removed from the product: their routers, services, schemas, admin pages, chat
routing and composer controls are gone, so nothing reads these rows any more.

Four `platform_settings` rows are retired:

* ``hosted_ollama``               - the admin model-selection toggle
* ``hosted_ollama_state``         - the availability snapshot cache
* ``hosted_ollama_coordination``  - the cross-worker wake/lease coordination row
* ``speech``                      - the admin Speech toggle + limits

The delete is idempotent: a clean install that never wrote these rows is a
no-op. No tables are dropped and no user data is touched (no audio, transcript
or inference row was ever stored under either key).

Revision ID: rmrestr001
Revises: rmlab001
"""

from __future__ import annotations

from typing import Union

import sqlalchemy as sa
from alembic import op

revision: str = "rmrestr001"
down_revision: Union[str, None] = "rmlab001"
branch_labels: Union[str, tuple[str, ...], None] = None
depends_on: Union[str, tuple[str, ...], None] = None

RETIRED_SETTINGS = (
    "hosted_ollama",
    "hosted_ollama_state",
    "hosted_ollama_coordination",
    "speech",
)


def upgrade() -> None:
    op.execute(
        sa.text(
            "DELETE FROM platform_settings WHERE key IN ("
            "'hosted_ollama', 'hosted_ollama_state', "
            "'hosted_ollama_coordination', 'speech')"
        )
    )


def downgrade() -> None:
    # The retired rows held no user data - only a provider toggle, a cached
    # availability snapshot and a coordination lease. Re-creating them would
    # resurrect dead configuration that no code reads, so this downgrade is a
    # documented no-op. Restoring the feature requires its code, not its rows.
    pass
