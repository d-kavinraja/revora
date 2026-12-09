"""Unified repository sources and OpenAI-compatible endpoint credentials

Revision ID: r3p0s0urc3s001
Revises: anl002_verify_fp
Create Date: 2026-08-13 09:00:00.000000

Adds the deployment-neutral repository source fields (owner, source kind,
encrypted local path) and stores OpenAI-compatible endpoint metadata on the
existing API-key credential row instead of introducing a second credential
store. Existing GitHub repositories are backfilled from their installation
owner.
"""
from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "r3p0s0urc3s001"
down_revision: str | Sequence[str] | None = "anl002_verify_fp"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "repositories",
        sa.Column("owner_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.add_column(
        "repositories",
        sa.Column(
            "source_kind",
            sa.String(length=32),
            server_default="github",
            nullable=False,
        ),
    )
    op.add_column(
        "repositories",
        sa.Column("local_path_encrypted", sa.Text(), nullable=True),
    )
    op.add_column(
        "repositories",
        sa.Column("local_path_hash", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "repositories",
        sa.Column("local_root_label", sa.String(length=100), nullable=True),
    )
    op.add_column(
        "repositories",
        sa.Column(
            "source_metadata",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
    )
    op.add_column(
        "repositories",
        sa.Column("last_analyzed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.alter_column(
        "repositories",
        "github_id",
        existing_type=sa.BigInteger(),
        nullable=True,
    )
    op.create_foreign_key(
        "fk_repositories_owner_id_users",
        "repositories",
        "users",
        ["owner_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "ix_repositories_owner_id", "repositories", ["owner_id"], unique=False
    )
    op.create_unique_constraint(
        "uq_repositories_owner_local_path_hash",
        "repositories",
        ["owner_id", "local_path_hash"],
    )
    op.execute(
        """
        UPDATE repositories AS r
        SET owner_id = i.user_id
        FROM installations AS i
        WHERE r.installation_id = i.id
          AND r.owner_id IS NULL
        """
    )

    op.add_column(
        "api_keys",
        sa.Column(
            "endpoint_kind",
            sa.String(length=32),
            server_default="provider",
            nullable=False,
        ),
    )
    op.add_column(
        "api_keys",
        sa.Column("base_url", sa.String(length=500), nullable=True),
    )
    op.add_column(
        "api_keys",
        sa.Column(
            "model_hints",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
    )

    op.execute(
        """
        INSERT INTO provider_registry (
            id, created_at, updated_at, name, display_name, slug,
            litellm_provider, api_key_prefix, api_key_min_length,
            base_url_template, default_model, timeout_seconds, max_retries,
            priority, supports_streaming, supports_vision,
            supports_function_calling, supports_reasoning, is_enabled,
            extra_config, status, status_message, status_expires_at,
            allow_key_addition, is_managed
        )
        SELECT
            gen_random_uuid(), NOW(), NOW(),
            'openai_compatible', 'OpenAI-compatible', 'openai_compatible',
            'openai', NULL, 1,
            NULL, 'default', 300, 2,
            50, TRUE, FALSE,
            FALSE, FALSE, FALSE,
            '{}'::jsonb, 'available', NULL, NULL,
            TRUE, FALSE
        WHERE NOT EXISTS (
            SELECT 1 FROM provider_registry
            WHERE slug = 'openai_compatible'
        )
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DELETE FROM provider_registry
        WHERE slug = 'openai_compatible'
          AND NOT EXISTS (
              SELECT 1 FROM api_keys WHERE provider = 'openai_compatible'
          )
        """
    )
    op.drop_column("api_keys", "model_hints")
    op.drop_column("api_keys", "base_url")
    op.drop_column("api_keys", "endpoint_kind")

    op.drop_constraint(
        "uq_repositories_owner_local_path_hash", "repositories", type_="unique"
    )
    op.drop_index("ix_repositories_owner_id", table_name="repositories")
    op.drop_constraint(
        "fk_repositories_owner_id_users", "repositories", type_="foreignkey"
    )
    op.alter_column(
        "repositories",
        "github_id",
        existing_type=sa.BigInteger(),
        nullable=False,
    )
    op.drop_column("repositories", "last_analyzed_at")
    op.drop_column("repositories", "source_metadata")
    op.drop_column("repositories", "local_root_label")
    op.drop_column("repositories", "local_path_hash")
    op.drop_column("repositories", "local_path_encrypted")
    op.drop_column("repositories", "source_kind")
    op.drop_column("repositories", "owner_id")
