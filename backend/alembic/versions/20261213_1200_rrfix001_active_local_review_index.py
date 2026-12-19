"""create the active-local-review unique index that PostgreSQL never received

``app/models/review.py`` declares a *partial* unique index so a repository can
have at most one local review in a queued/pending/running state:

```
uq_reviews_active_local_per_repository ON reviews (repository_id)
    WHERE source = 'local' AND status IN ('queued', 'pending', 'running')
```

Revision ``lclrev001`` creates it, and a local-first SQLite install gets it from
``Base.metadata.create_all``. A PostgreSQL installation whose ``reviews`` table
was rebuilt or restored after that revision recorded as applied ended up with
``alembic_version`` at head but no index at all - the schema-compatibility check
reports that as drift, which is how it was found.

The revision is idempotent and refuses to create the index while the predicate
has more than one matching row per repository: creating it would fail with a
raw driver error, and deleting "duplicate" reviews to force it through is not a
migration that may be applied automatically. In that case the operator gets the
repository ids and can decide.

Revision ID: rrfix001
Revises: rrschema001
Create Date: 2026-12-13 12:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "rrfix001"
down_revision: str | None = "rrschema001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

INDEX_NAME = "uq_reviews_active_local_per_repository"
PREDICATE = "source = 'local' AND status IN ('queued', 'pending', 'running')"


def _existing_indexes() -> set[str]:
    inspector = sa.inspect(op.get_bind())
    try:
        return {index["name"] for index in inspector.get_indexes("reviews")}
    except Exception:  # pragma: no cover - table absent on an odd install
        return set()


def _duplicate_repositories() -> list[tuple[object, int]]:
    connection = op.get_bind()
    rows = connection.execute(
        sa.text(
            "SELECT repository_id, COUNT(*) FROM reviews "
            f"WHERE {PREDICATE} GROUP BY repository_id HAVING COUNT(*) > 1"
        )
    ).fetchall()
    return [(row[0], int(row[1])) for row in rows]


def upgrade() -> None:
    if INDEX_NAME in _existing_indexes():
        return
    duplicates = _duplicate_repositories()
    if duplicates:
        listing = ", ".join(f"{repo} ({count} active)" for repo, count in duplicates[:10])
        raise RuntimeError(
            "Cannot create the partial unique index "
            f"{INDEX_NAME}: {len(duplicates)} repository(ies) already have more "
            f"than one active local review: {listing}. Resolve those reviews "
            "(cancel or finish the extra ones) and re-run 'alembic upgrade head'. "
            "No rows were changed."
        )
    op.create_index(
        INDEX_NAME,
        "reviews",
        ["repository_id"],
        unique=True,
        postgresql_where=sa.text(PREDICATE),
        sqlite_where=sa.text(PREDICATE),
    )


def downgrade() -> None:
    if INDEX_NAME in _existing_indexes():
        op.drop_index(INDEX_NAME, table_name="reviews")
