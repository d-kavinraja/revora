"""Add the AI API (aiapi.network) provider.

Revision ID: aiapinetwork001
Revises: trustedrouter001
Create Date: 2026-12-31 12:00:00.000000

Additive only: seeds one bring-your-own-key provider row and leaves an existing
row with the same slug untouched. AI API is OpenAI-compatible, so the row
uses LiteLLM's ``openai`` adapter with an explicit base URL, as Ollama Cloud
does. ``alembic downgrade -1`` removes the row.
"""

import uuid
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "aiapinetwork001"
down_revision: str | None = "trustedrouter001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

PROVIDER_SLUG = "aiapi-network"


def upgrade() -> None:
    conn = op.get_bind()
    existing = conn.execute(
        sa.text("SELECT id FROM provider_registry WHERE slug = :slug"),
        {"slug": PROVIDER_SLUG},
    ).first()
    if existing is not None:
        return
    conn.execute(
        sa.text(
            "INSERT INTO provider_registry "
            "(id, name, display_name, slug, litellm_provider, api_key_prefix, "
            "api_key_min_length, base_url_template, default_model, "
            "timeout_seconds, max_retries, priority, supports_streaming, "
            "supports_vision, supports_function_calling, supports_reasoning, "
            "is_enabled, status, allow_key_addition, is_managed, extra_config) "
            "VALUES (:id, :slug, 'AI API (aiapi.network)', :slug, 'openai', 'aiapi_', 15, "
            "'https://api.aiapi.network/v1', 'deepseek-v4.1-flash', "
            "300, 3, 13, true, true, true, true, "
            "true, 'available', true, false, '{}')"
        ),
        {"id": str(uuid.uuid4()), "slug": PROVIDER_SLUG},
    )


def downgrade() -> None:
    op.get_bind().execute(
        sa.text("DELETE FROM provider_registry WHERE slug = :slug"),
        {"slug": PROVIDER_SLUG},
    )
