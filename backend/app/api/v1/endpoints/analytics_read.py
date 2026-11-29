"""Read-side analytics API (Phase 3).

Four endpoints, split along the two dashboard questions rather than along
storage:

* GET /analytics/usage     - how much AI work, on which models/providers,
                             at what recorded cost and provenance;
* GET /analytics/reviews   - what reviews found, by severity, repository
                             and file;
* GET /analytics/findings/recurring - which findings keep returning;
* GET /analytics/insights  - deterministic statements traceable to the
                             numbers above.

Everything here is read-only and tenant-scoped through the current user.
The aggregations live in app.services.analytics_read; this module only
parses and validates the query parameters, resolves ownership, and shapes the
HTTP surface.
"""

from datetime import datetime

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_current_user
from app.core.deps_flags import require_feature
from app.db.session import get_db
from app.models.user import User
from app.services.analytics_read import (
    DEFAULT_RANGE_DAYS,
    MAX_RANGE_DAYS,
    RECURRING_LIMIT_DEFAULT,
    RECURRING_LIMIT_MAX,
    build_insights,
    recurring_findings,
    resolve_range,
    resolve_repository_scope,
    review_overview,
    usage_overview,
)

router = APIRouter()

_START_DOC = (
    "Inclusive UTC start of the reporting window (ISO 8601). Omit both start "
    f"and end for the last {DEFAULT_RANGE_DAYS} days; the window may not "
    f"exceed {MAX_RANGE_DAYS} days."
)
_END_DOC = "Inclusive UTC end of the reporting window (ISO 8601)."


def _clean(value: str | None) -> str | None:
    """Empty query strings mean 'no filter', not 'match the empty string'."""
    if value is None:
        return None
    value = value.strip()
    return value or None


@router.get("/usage")
async def get_usage_analytics(
    start: datetime | None = Query(None, description=_START_DOC),
    end: datetime | None = Query(None, description=_END_DOC),
    provider: str | None = Query(
        None, max_length=100, description="Exact provider id, e.g. openai."
    ),
    model: str | None = Query(
        None, max_length=200, description="Exact model id as recorded."
    ),
    surface: str | None = Query(
        None,
        max_length=50,
        description=(
            "One of the recorded surfaces, or 'unclassified' for rows with "
            "no surface."
        ),
    ),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _: None = Depends(require_feature("usage")),
):
    """Usage volume, tokens, recorded cost, outcomes and breakdowns.

    Tenancy is the caller's own llm_request_log rows. There is no repository
    dimension here: a usage row carries a review id but not a repository id,
    so attributing cost to a repository would require a join that silently
    drops non-review traffic. Cost is the recorded value; it is only as
    measured as the row's usage_source says.
    """
    rng = resolve_range(start, end)
    return await usage_overview(
        db,
        current_user.id,
        rng,
        provider=_clean(provider),
        model=_clean(model),
        surface=_clean(surface),
    )


@router.get("/reviews")
async def get_review_analytics(
    start: datetime | None = Query(None, description=_START_DOC),
    end: datetime | None = Query(None, description=_END_DOC),
    repository_id: str | None = Query(
        None, description="Restrict to one repository owned by the caller."
    ),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _: None = Depends(require_feature("analytics")),
):
    """Findings, severity mix, review activity and repository/file rankings.

    Findings are deduplicated per review on their stored fingerprint, keeping
    the strongest severity, so rerunning a review does not double its
    findings. A finding is dated by the review that produced it (completion
    time, else creation time). Verification figures use each review's latest
    result, not a sum over reruns.
    """
    rng = resolve_range(start, end)
    scope = await resolve_repository_scope(db, current_user.id, repository_id)
    return await review_overview(db, current_user.id, rng, repository_id=scope)


@router.get("/findings/recurring")
async def get_recurring_findings(
    start: datetime | None = Query(None, description=_START_DOC),
    end: datetime | None = Query(None, description=_END_DOC),
    repository_id: str | None = Query(
        None, description="Restrict to one repository owned by the caller."
    ),
    limit: int = Query(RECURRING_LIMIT_DEFAULT, ge=1, le=RECURRING_LIMIT_MAX),
    offset: int = Query(0, ge=0),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _: None = Depends(require_feature("analytics")),
):
    """Findings whose fingerprint appears in two or more reviews.

    Group identity is the stored fingerprint - the same identity Phase 1.5
    computes - so the grouping is stable across renames of prose and does not
    depend on the line number. Findings stored without a fingerprint are
    reported in excluded rather than guessed into a group.
    """
    rng = resolve_range(start, end)
    scope = await resolve_repository_scope(db, current_user.id, repository_id)
    return await recurring_findings(
        db, current_user.id, rng, repository_id=scope, limit=limit, offset=offset
    )


@router.get("/insights")
async def get_analytics_insights(
    start: datetime | None = Query(None, description=_START_DOC),
    end: datetime | None = Query(None, description=_END_DOC),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _: None = Depends(require_feature("analytics")),
):
    """Deterministic insight statements with their source metric.

    No language model is involved: each statement is a template over the
    aggregates returned by the usage and review endpoints, and each carries
    the metric name, value and sample size it came from. Rules that cannot
    clear their sample-size floor appear in suppressed with a reason instead
    of producing a claim.
    """
    rng = resolve_range(start, end)
    usage = await usage_overview(db, current_user.id, rng)
    reviews = await review_overview(db, current_user.id, rng)
    recurring = await recurring_findings(db, current_user.id, rng, limit=1)
    return build_insights(
        usage,
        reviews,
        recurring_total=int(recurring["pagination"]["total"]),
        top_recurring=recurring["items"][0] if recurring["items"] else None,
    )
