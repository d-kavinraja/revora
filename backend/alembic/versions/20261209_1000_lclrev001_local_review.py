"""Local Review: local change sets reviewed by the existing Review Engine.

A local review is a review of a local Git change set, not of a GitHub pull
request. Rather than inventing a synthetic pull request, the schema says what
is true:

* reviews.pr_id becomes NULLABLE (a local review has no PR),
* reviews.source records "github" or "local" explicitly,
* reviews.repository_id gives local reviews an ownership path,
* review_executions.source records where each run came from,
* local_review_snapshots stores the exact change set each execution reviewed,
* a partial unique index makes the single-active-local-review rule atomic.

Snapshot diff text and captured file contents are encrypted by the
application (Fernet) before they are written; the column types are unchanged.

Forward-only and non-destructive: no column is dropped and no existing row is
rewritten. Existing rows default to source='github'.

Revision ID: lclrev001
Revises: rmstor001
Create Date: 2026-12-09 10:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "lclrev001"
down_revision: str | None = "rmstor001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSON_TYPE = sa.JSON().with_variant(postgresql.JSONB, "postgresql")
UUID_TYPE = sa.Uuid(as_uuid=True).with_variant(
    postgresql.UUID(as_uuid=True), "postgresql"
)


#: Predicate for the partial unique index: exactly one active local review per
#: repository. Terminal statuses drop out of the index, so history is kept.
ACTIVE_LOCAL_INDEX = "uq_reviews_active_local_per_repository"
_ACTIVE_LOCAL_PREDICATE = sa.text(
    "source = 'local' AND status IN ('queued', 'pending', 'running')"
)


def _active_local_index_name() -> str:
    return ACTIVE_LOCAL_INDEX


def _tables() -> set[str]:
    return set(sa.inspect(op.get_bind()).get_table_names())


def _columns(table: str) -> set[str]:
    inspector = sa.inspect(op.get_bind())
    return {column["name"] for column in inspector.get_columns(table)}


def _indexes(table: str) -> set[str]:
    inspector = sa.inspect(op.get_bind())
    return {index["name"] for index in inspector.get_indexes(table)}


def _dialect() -> str:
    return op.get_bind().dialect.name


def upgrade() -> None:
    tables = _tables()
    # SQLite cannot ALTER constraints; its dev databases keep the column
    # without a DB-level FK (the ORM relationship still enforces ownership).
    support_fk = _dialect() != "sqlite"

    if "reviews" in tables:
        columns = _columns("reviews")
        if "source" not in columns:
            op.add_column(
                "reviews",
                sa.Column(
                    "source",
                    sa.String(length=16),
                    nullable=False,
                    server_default="github",
                ),
            )
        if "repository_id" not in columns:
            op.add_column(
                "reviews",
                sa.Column("repository_id", UUID_TYPE, nullable=True),
            )
            if support_fk:
                op.create_foreign_key(
                    "fk_reviews_repository_id_repositories",
                    "reviews",
                    "repositories",
                    ["repository_id"],
                    ["id"],
                    ondelete="CASCADE",
                )
        # A local review has no pull request; the column must allow NULL.
        with op.batch_alter_table("reviews") as batch_op:
            batch_op.alter_column(
                "pr_id", existing_type=UUID_TYPE, nullable=True
            )

        indexes = _indexes("reviews")
        if _active_local_index_name() not in indexes:
            op.create_index(
                _active_local_index_name(),
                "reviews",
                ["repository_id"],
                unique=True,
                postgresql_where=_ACTIVE_LOCAL_PREDICATE,
                sqlite_where=_ACTIVE_LOCAL_PREDICATE,
            )
        if "ix_reviews_source" not in indexes:
            op.create_index("ix_reviews_source", "reviews", ["source"])
        if "ix_reviews_repository_id" not in indexes:
            op.create_index(
                "ix_reviews_repository_id", "reviews", ["repository_id"]
            )

    if "review_executions" in tables:
        columns = _columns("review_executions")
        if "source" not in columns:
            op.add_column(
                "review_executions",
                sa.Column(
                    "source",
                    sa.String(length=16),
                    nullable=False,
                    server_default="github",
                ),
            )

    if "local_review_snapshots" not in _tables():
        op.create_table(
            "local_review_snapshots",
            sa.Column("id", UUID_TYPE, primary_key=True, nullable=False),
            sa.Column("review_id", UUID_TYPE, nullable=False),
            sa.Column("execution_id", UUID_TYPE, nullable=False),
            sa.Column("repository_id", UUID_TYPE, nullable=False),
            sa.Column("base_ref", sa.String(length=255), nullable=False),
            sa.Column("head_ref", sa.String(length=255), nullable=False),
            sa.Column("base_sha", sa.String(length=64), nullable=False),
            sa.Column("head_sha", sa.String(length=64), nullable=False),
            sa.Column("merge_base_sha", sa.String(length=64), nullable=True),
            sa.Column(
                "detached", sa.Boolean(), nullable=False, server_default=sa.false()
            ),
            sa.Column("diff_text", sa.Text(), nullable=False),
            sa.Column("diff_digest", sa.String(length=64), nullable=False),
            sa.Column(
                "diff_bytes", sa.Integer(), nullable=False, server_default="0"
            ),
            sa.Column("file_contents_text", sa.Text(), nullable=True),
            sa.Column(
                "content_omitted", JSON_TYPE, nullable=False, server_default="{}"
            ),
            sa.Column("files", JSON_TYPE, nullable=False, server_default="[]"),
            sa.Column("by_source", JSON_TYPE, nullable=False, server_default="{}"),
            sa.Column(
                "additions", sa.Integer(), nullable=False, server_default="0"
            ),
            sa.Column(
                "deletions", sa.Integer(), nullable=False, server_default="0"
            ),
            sa.Column(
                "changed_files", sa.Integer(), nullable=False, server_default="0"
            ),
            sa.Column(
                "truncated", sa.Boolean(), nullable=False, server_default=sa.false()
            ),
            sa.Column("truncation", JSON_TYPE, nullable=False, server_default="[]"),
            sa.Column(
                "collected_at", sa.DateTime(timezone=True), nullable=False
            ),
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
            sa.ForeignKeyConstraint(
                ["review_id"], ["reviews.id"], ondelete="CASCADE"
            ),
            sa.ForeignKeyConstraint(
                ["execution_id"], ["review_executions.id"], ondelete="CASCADE"
            ),
            sa.ForeignKeyConstraint(
                ["repository_id"], ["repositories.id"], ondelete="CASCADE"
            ),
            sa.UniqueConstraint(
                "execution_id", name="uq_local_review_snapshots_execution_id"
            ),
        )
        op.create_index(
            "ix_local_review_snapshots_review_id",
            "local_review_snapshots",
            ["review_id"],
        )
        op.create_index(
            "ix_local_review_snapshots_execution_id",
            "local_review_snapshots",
            ["execution_id"],
        )
        op.create_index(
            "ix_local_review_snapshots_repository_id",
            "local_review_snapshots",
            ["repository_id"],
        )
        op.create_index(
            "ix_local_review_snapshots_diff_digest",
            "local_review_snapshots",
            ["diff_digest"],
        )
    else:
        # Table predates the encrypted content columns; add them in place.
        columns = _columns("local_review_snapshots")
        if "file_contents_text" not in columns:
            op.add_column(
                "local_review_snapshots",
                sa.Column("file_contents_text", sa.Text(), nullable=True),
            )
        if "content_omitted" not in columns:
            op.add_column(
                "local_review_snapshots",
                sa.Column(
                    "content_omitted",
                    JSON_TYPE,
                    nullable=False,
                    server_default="{}",
                ),
            )


def downgrade() -> None:
    tables = _tables()
    if "local_review_snapshots" in tables:
        op.drop_table("local_review_snapshots")

    if "review_executions" in tables and "source" in _columns("review_executions"):
        with op.batch_alter_table("review_executions") as batch_op:
            batch_op.drop_column("source")

    if "reviews" in tables:
        columns = _columns("reviews")
        indexes = _indexes("reviews")
        if _active_local_index_name() in indexes:
            op.drop_index(_active_local_index_name(), table_name="reviews")
        if "ix_reviews_repository_id" in indexes:
            op.drop_index("ix_reviews_repository_id", table_name="reviews")
        if "ix_reviews_source" in indexes:
            op.drop_index("ix_reviews_source", table_name="reviews")
        if "repository_id" in columns:
            if _dialect() != "sqlite":
                op.drop_constraint(
                    "fk_reviews_repository_id_repositories",
                    "reviews",
                    type_="foreignkey",
                )
            with op.batch_alter_table("reviews") as batch_op:
                batch_op.drop_column("repository_id")
        if "source" in columns:
            with op.batch_alter_table("reviews") as batch_op:
                batch_op.drop_column("source")
        # pr_id stays nullable: rewriting NULL rows back to a fabricated PR
        # would be destructive, so downgrade never re-imposes NOT NULL.
