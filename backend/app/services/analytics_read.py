"""Read-side aggregations for the Usage and Analytics dashboards (Phase 3).

Two dashboards, one module, on purpose:

* the **Usage** dashboard answers "how much AI work happened, on which models,
  at what recorded cost, and how trustworthy are those figures";
* the **Analytics** dashboard answers "what did reviews find, which problems
  keep coming back, and where are they concentrated".

They share the vocabulary in app.services.analytics_shared and the finding
identity introduced in Phase 1.5, but they deliberately do not share a
response: a single overloaded payload would let one dashboard's numbers leak
into the other's meaning.

Aggregation rules that every function here obeys:

* **Ownership is joined, never trusted from input.** Repositories are reached
  through installations.user_id; usage rows through llm_request_log.user_id.
  A caller-supplied repository id is verified against that join before it
  filters anything.
* **Findings are attributed to the review's date**, taken as completed_at
  with created_at as the fallback, because a finding does not carry a
  reliable timestamp of its own and the review is the event that produced it.
* **Reruns are deduplicated, not summed.** A re-executed review appends fresh
  verification rows; they collapse on (review_id, fingerprint) keeping the
  strongest severity, exactly as severity_rank defines it. Rows without a
  fingerprint fall back to the shipped dashboard's location/description key
  so a pre-backfill row still collapses with its own rerun.
* **Nothing is inferred about provenance.** usage_source values outside the
  known vocabulary are reported as unknown; an absent cost is zero as
  *recorded*, never as *measured*.
* **Aggregates stay in SQL.** Counts, token sums and cost sums are grouped in
  the database; Python only assembles bounded result sets (days, providers,
  models, repositories), never per-request or per-finding rows.

No writes, no schema assumptions beyond the shipped models, no settings.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import HTTPException
from sqlalchemy import String, case, cast, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.github import Installation, PullRequest, Repository
from app.models.observability import LLMRequestLog
from app.models.review import Review
from app.models.verification import VerificationMetricModel, VerificationResultModel
from app.services.analytics_shared import (
    CATEGORIES,
    DEFAULT_USAGE_SOURCE,
    OTHER_BUCKET,
    SEVERITIES,
    SURFACES,
    USAGE_SOURCES,
    day_bucket,
    normalize_surface,
)

#: Default window when the caller does not ask for one: the 30 UTC calendar
#: days ending now (today plus the 29 before it), so the daily series has
#: exactly 30 buckets and a chart never has to guess its length.
DEFAULT_RANGE_DAYS = 30

#: Hard ceiling on a single request. A year is enough for a trend view and
#: keeps an accidental unbounded scan out of the database.
MAX_RANGE_DAYS = 365

#: Rows returned per breakdown. Bounded so one heavy tenant cannot turn a
#: dashboard request into a full table dump.
MODEL_LIMIT = 25
FILE_LIMIT = 25
RECURRING_LIMIT_DEFAULT = 20
RECURRING_LIMIT_MAX = 100

_RANGE_DAYS = timedelta(days=1)


# ------------------------------------------------------------------------- #
# Range handling
# ------------------------------------------------------------------------- #


@dataclass(frozen=True)
class AnalyticsRange:
    """A validated, timezone-aware window shared by every aggregation."""

    start: datetime
    end: datetime
    days: int
    default_applied: bool

    def as_dict(self) -> dict[str, Any]:
        # days counts UTC calendar-day buckets, matching the daily series.
        return {
            "start": self.start.isoformat(),
            "end": self.end.isoformat(),
            "days": self.days,
            "max_days": MAX_RANGE_DAYS,
            "default_applied": self.default_applied,
        }


def _as_utc(value: datetime) -> datetime:
    """Normalise to UTC; a naive timestamp is read as UTC, never local time."""
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def resolve_range(start: datetime | None, end: datetime | None) -> AnalyticsRange:
    """Validate the requested window, or apply the 30-day default.

    Both bounds or neither: a half-specified range is rejected rather than
    guessed, because guessing which half the caller meant is how dashboards
    end up reporting a different period than the operator asked for.
    """
    if start is None and end is None:
        end = datetime.now(UTC)
        # Inclusive calendar days: today plus the 29 days before it, so the
        # daily series has exactly DEFAULT_RANGE_DAYS buckets.
        start = end - timedelta(days=DEFAULT_RANGE_DAYS - 1)
        default_applied = True
    elif start is None or end is None:
        raise HTTPException(
            status_code=400,
            detail="Provide both start and end, or neither for the default range.",
        )
    else:
        start = _as_utc(start)
        end = _as_utc(end)
        default_applied = False

    if start >= end:
        raise HTTPException(status_code=400, detail="start must be earlier than end.")
    # days is the number of UTC calendar days the window touches - the same
    # number of daily buckets returned - so a client never has to guess how
    # many points to expect.
    days = (end.date() - start.date()).days + 1
    if days > MAX_RANGE_DAYS:
        raise HTTPException(
            status_code=400,
            detail=f"Date range may not exceed {MAX_RANGE_DAYS} days.",
        )
    return AnalyticsRange(
        start=start, end=end, days=days, default_applied=default_applied
    )


# ------------------------------------------------------------------------- #
# Shared scope helpers
# ------------------------------------------------------------------------- #


async def resolve_repository_scope(
    db: AsyncSession, user_id: uuid.UUID, repository_id: str | None
) -> uuid.UUID | None:
    """Validate an optional repository filter against the caller's ownership.

    A repository the user does not own is indistinguishable from one that
    does not exist, so both return 404 - the same rule the rest of the API
    follows.
    """
    if repository_id is None:
        return None
    try:
        repo_id = uuid.UUID(str(repository_id))
    except (ValueError, TypeError, AttributeError):
        raise HTTPException(status_code=400, detail="repository_id must be a UUID.")
    owned = await db.scalar(
        select(Repository.id)
        .join(Installation, Installation.id == Repository.installation_id)
        .where(Repository.id == repo_id, Installation.user_id == user_id)
        .limit(1)
    )
    if owned is None:
        raise HTTPException(status_code=404, detail="Repository not found.")
    return repo_id


def _validate_surface(surface: str | None) -> tuple[str | None, bool]:
    """Return (surface, unclassified_only) or reject an unknown label."""
    if surface is None:
        return None, False
    candidate = surface.strip().lower()
    if candidate == "unclassified":
        return None, True
    if candidate not in SURFACES:
        raise HTTPException(
            status_code=400,
            detail=(
                "surface must be one of: "
                + ", ".join(sorted(SURFACES))
                + ", unclassified"
            ),
        )
    return candidate, False


def _review_day():
    """The instant a review is attributed to: completion, else creation."""
    return func.coalesce(Review.completed_at, Review.created_at)


def _usage_filters(
    user_id: uuid.UUID,
    rng: AnalyticsRange,
    provider: str | None,
    model: str | None,
    surface: str | None,
    unclassified: bool,
) -> list[Any]:
    filters: list[Any] = [
        LLMRequestLog.user_id == user_id,
        LLMRequestLog.started_at >= rng.start,
        LLMRequestLog.started_at <= rng.end,
    ]
    if provider:
        filters.append(LLMRequestLog.provider == provider)
    if model:
        filters.append(LLMRequestLog.model == model)
    if unclassified:
        filters.append(LLMRequestLog.surface.is_(None))
    elif surface:
        filters.append(LLMRequestLog.surface == surface)
    return filters


def _fill_days(rng: AnalyticsRange) -> list[str]:
    """Every UTC date in the window, so a quiet day is a visible zero."""
    first = rng.start.date()
    last = rng.end.date()
    days: list[str] = []
    cursor = first
    while cursor <= last:
        days.append(cursor.isoformat())
        cursor += _RANGE_DAYS
    return days


def _rate(part: int, whole: int) -> float | None:
    """A ratio only when a denominator exists; never 0/0 dressed as 0.0."""
    if whole <= 0:
        return None
    return round(part / whole, 4)


# ------------------------------------------------------------------------- #
# Usage analytics
# ------------------------------------------------------------------------- #


def _usage_source_expr():
    return case(
        (LLMRequestLog.usage_source.in_(USAGE_SOURCES), LLMRequestLog.usage_source),
        else_=DEFAULT_USAGE_SOURCE,
    )


async def usage_overview(
    db: AsyncSession,
    user_id: uuid.UUID,
    rng: AnalyticsRange,
    *,
    provider: str | None = None,
    model: str | None = None,
    surface: str | None = None,
) -> dict[str, Any]:
    """Usage aggregates for the caller, over the validated window."""
    surface, unclassified = _validate_surface(surface)
    filters = _usage_filters(user_id, rng, provider, model, surface, unclassified)

    success = case((LLMRequestLog.status == "success", 1), else_=0)
    errors = case((LLMRequestLog.status == "error", 1), else_=0)
    other = case(
        (
            (LLMRequestLog.status != "success") & (LLMRequestLog.status != "error"),
            1,
        ),
        else_=0,
    )

    totals_row = (
        await db.execute(
            select(
                func.count().label("requests"),
                func.coalesce(func.sum(success), 0).label("success"),
                func.coalesce(func.sum(errors), 0).label("errors"),
                func.coalesce(func.sum(other), 0).label("other_statuses"),
                func.coalesce(func.sum(LLMRequestLog.input_tokens), 0).label(
                    "input_tokens"
                ),
                func.coalesce(func.sum(LLMRequestLog.output_tokens), 0).label(
                    "output_tokens"
                ),
                func.coalesce(func.sum(LLMRequestLog.cost_usd), 0.0).label("cost_usd"),
                func.coalesce(func.avg(LLMRequestLog.latency_ms), 0.0).label(
                    "avg_latency_ms"
                ),
                func.coalesce(
                    func.sum(case((LLMRequestLog.was_fallback.is_(True), 1), else_=0)),
                    0,
                ).label("fallback_requests"),
            ).where(*filters)
        )
    ).one()

    requests = int(totals_row.requests or 0)
    input_tokens = int(totals_row.input_tokens or 0)
    output_tokens = int(totals_row.output_tokens or 0)

    source_expr = _usage_source_expr()
    source_rows = (
        await db.execute(
            select(
                source_expr.label("source"),
                func.count().label("requests"),
                func.coalesce(func.sum(LLMRequestLog.input_tokens), 0).label(
                    "input_tokens"
                ),
                func.coalesce(func.sum(LLMRequestLog.output_tokens), 0).label(
                    "output_tokens"
                ),
                func.coalesce(func.sum(LLMRequestLog.cost_usd), 0.0).label("cost_usd"),
            )
            .where(*filters)
            .group_by(source_expr)
        )
    ).all()

    usage_sources: dict[str, dict[str, Any]] = {
        source: {
            "requests": 0,
            "input_tokens": 0,
            "output_tokens": 0,
            "cost_usd": 0.0,
        }
        for source in USAGE_SOURCES
    }
    for row in source_rows:
        key = row.source if row.source in USAGE_SOURCES else DEFAULT_USAGE_SOURCE
        entry = usage_sources[key]
        entry["requests"] += int(row.requests or 0)
        entry["input_tokens"] += int(row.input_tokens or 0)
        entry["output_tokens"] += int(row.output_tokens or 0)
        entry["cost_usd"] = round(entry["cost_usd"] + float(row.cost_usd or 0.0), 6)

    provider_rows = (
        await db.execute(
            select(
                LLMRequestLog.provider.label("provider"),
                func.count().label("requests"),
                func.coalesce(func.sum(LLMRequestLog.input_tokens), 0).label(
                    "input_tokens"
                ),
                func.coalesce(func.sum(LLMRequestLog.output_tokens), 0).label(
                    "output_tokens"
                ),
                func.coalesce(func.sum(LLMRequestLog.cost_usd), 0.0).label("cost_usd"),
            )
            .where(*filters)
            .group_by(LLMRequestLog.provider)
            .order_by(func.count().desc(), LLMRequestLog.provider.asc())
        )
    ).all()

    providers = [
        {
            "provider": row.provider,
            "requests": int(row.requests or 0),
            "input_tokens": int(row.input_tokens or 0),
            "output_tokens": int(row.output_tokens or 0),
            "cost_usd": round(float(row.cost_usd or 0.0), 6),
        }
        for row in provider_rows
    ]

    model_stmt = (
        select(
            LLMRequestLog.model.label("model"),
            func.count().label("requests"),
            func.coalesce(func.sum(LLMRequestLog.input_tokens), 0).label(
                "input_tokens"
            ),
            func.coalesce(func.sum(LLMRequestLog.output_tokens), 0).label(
                "output_tokens"
            ),
            func.coalesce(func.sum(LLMRequestLog.cost_usd), 0.0).label("cost_usd"),
        )
        .where(*filters)
        .group_by(LLMRequestLog.model)
        .order_by(func.count().desc(), LLMRequestLog.model.asc())
        .limit(MODEL_LIMIT + 1)
    )
    model_rows = (await db.execute(model_stmt)).all()
    models_truncated = len(model_rows) > MODEL_LIMIT
    models = [
        {
            "model": row.model,
            "requests": int(row.requests or 0),
            "input_tokens": int(row.input_tokens or 0),
            "output_tokens": int(row.output_tokens or 0),
            "cost_usd": round(float(row.cost_usd or 0.0), 6),
        }
        for row in model_rows[:MODEL_LIMIT]
    ]

    surface_expr = case(
        (LLMRequestLog.surface.in_(SURFACES), LLMRequestLog.surface),
        else_=None,
    )
    surface_rows = (
        await db.execute(
            select(
                surface_expr.label("surface"),
                func.count().label("requests"),
                func.coalesce(func.sum(LLMRequestLog.input_tokens), 0).label(
                    "input_tokens"
                ),
                func.coalesce(func.sum(LLMRequestLog.output_tokens), 0).label(
                    "output_tokens"
                ),
                func.coalesce(func.sum(LLMRequestLog.cost_usd), 0.0).label("cost_usd"),
            )
            .where(*filters)
            .group_by(surface_expr)
        )
    ).all()

    surfaces = [
        {
            "surface": normalize_surface(row.surface) or "unclassified",
            "requests": int(row.requests or 0),
            "input_tokens": int(row.input_tokens or 0),
            "output_tokens": int(row.output_tokens or 0),
            "cost_usd": round(float(row.cost_usd or 0.0), 6),
        }
        for row in surface_rows
    ]
    surfaces.sort(key=lambda item: (-item["requests"], item["surface"]))

    day_rows = (
        await db.execute(
            select(
                day_bucket(LLMRequestLog.started_at).label("day"),
                func.count().label("requests"),
                func.coalesce(func.sum(LLMRequestLog.input_tokens), 0).label(
                    "input_tokens"
                ),
                func.coalesce(func.sum(LLMRequestLog.output_tokens), 0).label(
                    "output_tokens"
                ),
                func.coalesce(func.sum(LLMRequestLog.cost_usd), 0.0).label("cost_usd"),
                func.coalesce(func.sum(success), 0).label("success"),
                func.coalesce(func.sum(errors), 0).label("errors"),
            )
            .where(*filters)
            .group_by(day_bucket(LLMRequestLog.started_at))
        )
    ).all()

    by_day = {row.day: row for row in day_rows}
    daily = []
    for day in _fill_days(rng):
        row = by_day.get(day)
        daily.append(
            {
                "date": day,
                "requests": int(row.requests) if row else 0,
                "input_tokens": int(row.input_tokens) if row else 0,
                "output_tokens": int(row.output_tokens) if row else 0,
                "cost_usd": round(float(row.cost_usd), 6) if row else 0.0,
                "success": int(row.success) if row else 0,
                "errors": int(row.errors) if row else 0,
            }
        )

    return {
        "range": rng.as_dict(),
        "filters": {
            "provider": provider,
            "model": model,
            "surface": "unclassified" if unclassified else surface,
        },
        "totals": {
            "requests": requests,
            "success": int(totals_row.success or 0),
            "errors": int(totals_row.errors or 0),
            "other_statuses": int(totals_row.other_statuses or 0),
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "total_tokens": input_tokens + output_tokens,
            "cost_usd": round(float(totals_row.cost_usd or 0.0), 6),
            "avg_latency_ms": (
                round(float(totals_row.avg_latency_ms or 0.0), 2) if requests else None
            ),
            "fallback_requests": int(totals_row.fallback_requests or 0),
            "error_rate": _rate(int(totals_row.errors or 0), requests),
        },
        "usage_sources": usage_sources,
        "providers": providers,
        "models": {
            "items": models,
            "limit": MODEL_LIMIT,
            "truncated": models_truncated,
        },
        "surfaces": surfaces,
        "attribution": {
            "scope": "user_account",
            "cost_basis": "recorded",
            "note": (
                "Usage rows belong to the account that made the request. They "
                "are not attributed to repositories: a request can serve "
                "several repositories or none, and the log stores only an "
                "optional review id."
            ),
        },
        "daily": daily,
    }


# ------------------------------------------------------------------------- #
# Review / findings analytics
# ------------------------------------------------------------------------- #


def _finding_severity_expr(column):
    """SQL twin of normalize_severity: trim, lower, empty means medium."""
    return func.lower(func.trim(func.coalesce(func.nullif(column, ""), "medium")))


def _finding_rank_expr(severity_norm):
    """SQL twin of severity_rank: unknown values rank below low."""
    return case(
        (severity_norm == "critical", 4),
        (severity_norm == "high", 3),
        (severity_norm == "medium", 2),
        (severity_norm == "low", 1),
        else_=0,
    )


def _finding_category_expr(column):
    return func.upper(func.trim(func.coalesce(column, "")))


def _findings_deduped(
    user_id: uuid.UUID,
    rng: AnalyticsRange,
    repository_id: uuid.UUID | None,
):
    """Verified findings, one row per (review, identity), strongest severity.

    The identity is the stored Phase 1.5 fingerprint. A row without one is
    keyed exactly like the shipped dashboard keys it - (review, location,
    category) or (review, category, description) - so a finding detected
    before the backfill still collapses with its own rerun instead of being
    counted twice.
    """
    severity_norm = _finding_severity_expr(VerificationResultModel.severity)
    rank = _finding_rank_expr(severity_norm)
    severity = case((severity_norm.in_(SEVERITIES), severity_norm), else_=OTHER_BUCKET)
    category = _finding_category_expr(VerificationResultModel.category)
    category_kind = case((category.in_(CATEGORIES), category), else_=OTHER_BUCKET)
    file_path = func.trim(func.coalesce(VerificationResultModel.file_path, ""))
    path = func.coalesce(
        func.nullif(func.trim(VerificationResultModel.normalized_path), ""),
        func.nullif(file_path, ""),
    )
    fingerprint = func.nullif(func.trim(VerificationResultModel.fingerprint), "")

    legacy_location = (
        "loc|"
        + func.lower(file_path)
        + "|"
        + cast(func.coalesce(VerificationResultModel.line_number, -1), String)
        + "|"
        + category
    )
    legacy_description = (
        "desc|"
        + category
        + "|"
        + func.lower(func.trim(func.coalesce(VerificationResultModel.description, "")))
    )
    identity = func.coalesce(
        fingerprint,
        case((file_path != "", legacy_location), else_=legacy_description),
    )

    review_day = _review_day()
    stmt = (
        select(
            VerificationResultModel.review_id.label("review_id"),
            VerificationResultModel.created_at.label("created_at"),
            Repository.id.label("repository_id"),
            Repository.full_name.label("repository_full_name"),
            review_day.label("review_day"),
            severity.label("severity"),
            category_kind.label("category"),
            rank.label("rank"),
            path.label("path"),
            fingerprint.label("fingerprint"),
            VerificationResultModel.title.label("title"),
            VerificationResultModel.description.label("description"),
            func.row_number()
            .over(
                partition_by=[VerificationResultModel.review_id, identity],
                order_by=[rank.desc(), VerificationResultModel.created_at.desc()],
            )
            .label("dedupe_rank"),
        )
        .join(Review, Review.id == VerificationResultModel.review_id)
        .join(PullRequest, PullRequest.id == Review.pr_id)
        .join(Repository, Repository.id == PullRequest.repo_id)
        .join(Installation, Installation.id == Repository.installation_id)
        .where(
            VerificationResultModel.is_verified.is_(True),
            Installation.user_id == user_id,
            review_day >= rng.start,
            review_day <= rng.end,
        )
    )
    if repository_id is not None:
        stmt = stmt.where(Repository.id == repository_id)
    return stmt


def _owned_reviews(
    user_id: uuid.UUID,
    rng: AnalyticsRange,
    repository_id: uuid.UUID | None,
):
    """Reviews the caller owns, dated by completion (creation as fallback)."""
    review_day = _review_day()
    stmt = (
        select(
            Review.id.label("review_id"),
            Review.status.label("status"),
            PullRequest.id.label("pull_request_id"),
            Repository.id.label("repository_id"),
            Repository.full_name.label("repository_full_name"),
            Repository.removed_at.label("removed_at"),
            review_day.label("review_day"),
        )
        .join(PullRequest, PullRequest.id == Review.pr_id)
        .join(Repository, Repository.id == PullRequest.repo_id)
        .join(Installation, Installation.id == Repository.installation_id)
        .where(
            Installation.user_id == user_id,
            review_day >= rng.start,
            review_day <= rng.end,
        )
    )
    if repository_id is not None:
        stmt = stmt.where(Repository.id == repository_id)
    return stmt


def _status_sums(review_column):
    completed = func.sum(case((review_column == "completed", 1), else_=0))
    failed = func.sum(case((review_column == "failed", 1), else_=0))
    return completed, failed


async def review_overview(
    db: AsyncSession,
    user_id: uuid.UUID,
    rng: AnalyticsRange,
    *,
    repository_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    """Review, finding, file and verification aggregates for the caller."""
    owned = _owned_reviews(user_id, rng, repository_id).subquery("owned_reviews")
    findings = _findings_deduped(user_id, rng, repository_id).cte("deduped_findings")
    deduped = findings.select().where(findings.c.dedupe_rank == 1).subquery(
        "findings"
    )

    completed_sum, failed_sum = _status_sums(owned.c.status)
    counts = (
        await db.execute(
            select(
                func.count().label("reviews"),
                func.coalesce(completed_sum, 0).label("completed"),
                func.coalesce(failed_sum, 0).label("failed"),
                func.coalesce(
                    func.sum(
                        case(
                            (
                                (owned.c.status != "completed")
                                & (owned.c.status != "failed"),
                                1,
                            ),
                            else_=0,
                        )
                    ),
                    0,
                ).label("other_statuses"),
                func.count(func.distinct(owned.c.pull_request_id)).label(
                    "pull_requests"
                ),
                func.count(func.distinct(owned.c.repository_id)).label(
                    "repositories"
                ),
                func.max(owned.c.review_day).label("last_review_at"),
            )
        )
    ).one()

    severity_rows = (
        await db.execute(
            select(
                deduped.c.severity.label("severity"),
                deduped.c.category.label("category"),
                func.count().label("findings"),
                func.max(deduped.c.rank).label("max_rank"),
            ).group_by(deduped.c.severity, deduped.c.category)
        )
    ).all()

    severity_counts = {bucket: 0 for bucket in (*SEVERITIES, OTHER_BUCKET)}
    category_counts: dict[str, int] = {
        bucket: 0 for bucket in (*CATEGORIES, OTHER_BUCKET)
    }
    category_suggestions: dict[str, int] = {bucket: 0 for bucket in category_counts}
    total_findings = 0
    suggestions = 0
    for row in severity_rows:
        count = int(row.findings or 0)
        if row.category == "IMPROVEMENT":
            # Mirrors GET /dashboard/stats: a suggestion is not an issue, and
            # it must not inflate the severity mix either.
            suggestions += count
            category_suggestions["IMPROVEMENT"] = (
                category_suggestions.get("IMPROVEMENT", 0) + count
            )
            continue
        total_findings += count
        severity_counts[row.severity] = severity_counts.get(row.severity, 0) + count
        category_counts[row.category] = category_counts.get(row.category, 0) + count

    findings_by_day_rows = (
        await db.execute(
            select(
                day_bucket(deduped.c.review_day).label("day"),
                func.count().label("findings"),
                func.coalesce(
                    func.sum(
                        case((deduped.c.category == "IMPROVEMENT", 1), else_=0)
                    ),
                    0,
                ).label("suggestions"),
                func.coalesce(
                    func.sum(case((deduped.c.severity == "critical", 1), else_=0)),
                    0,
                ).label("critical"),
            )
            .where(deduped.c.category != "IMPROVEMENT")
            .group_by(day_bucket(deduped.c.review_day))
        )
    ).all()

    reviews_by_day_rows = (
        await db.execute(
            select(
                day_bucket(owned.c.review_day).label("day"),
                func.count().label("reviews"),
                func.coalesce(completed_sum, 0).label("completed"),
                func.coalesce(failed_sum, 0).label("failed"),
            ).group_by(day_bucket(owned.c.review_day))
        )
    ).all()

    findings_days = {row.day: row for row in findings_by_day_rows}
    reviews_days = {row.day: row for row in reviews_by_day_rows}
    daily = []
    for day in _fill_days(rng):
        f_row = findings_days.get(day)
        r_row = reviews_days.get(day)
        daily.append(
            {
                "date": day,
                "reviews": int(r_row.reviews) if r_row else 0,
                "reviews_completed": int(r_row.completed) if r_row else 0,
                "reviews_failed": int(r_row.failed) if r_row else 0,
                "findings": int(f_row.findings) if f_row else 0,
                "suggestions": int(f_row.suggestions) if f_row else 0,
                "critical": int(f_row.critical) if f_row else 0,
            }
        )

    repository_rows = (
        await db.execute(
            select(
                owned.c.repository_id.label("repository_id"),
                owned.c.repository_full_name.label("repository_full_name"),
                owned.c.removed_at.label("removed_at"),
                func.count().label("reviews"),
                func.coalesce(completed_sum, 0).label("completed"),
                func.coalesce(failed_sum, 0).label("failed"),
                func.max(owned.c.review_day).label("last_review_at"),
            ).group_by(
                owned.c.repository_id,
                owned.c.repository_full_name,
                owned.c.removed_at,
            )
        )
    ).all()

    finding_repo_rows = (
        await db.execute(
            select(
                deduped.c.repository_id.label("repository_id"),
                func.count().label("findings"),
                func.coalesce(
                    func.sum(
                        case((deduped.c.category == "IMPROVEMENT", 1), else_=0)
                    ),
                    0,
                ).label("suggestions"),
                *[
                    func.coalesce(
                        func.sum(case((deduped.c.severity == bucket, 1), else_=0)),
                        0,
                    ).label(bucket)
                    for bucket in (*SEVERITIES, OTHER_BUCKET)
                ],
            )
            .where(deduped.c.category != "IMPROVEMENT")
            .group_by(deduped.c.repository_id)
        )
    ).all()

    findings_by_repo = {row.repository_id: row for row in finding_repo_rows}
    repositories = []
    for row in repository_rows:
        repo_findings = findings_by_repo.get(row.repository_id)
        repositories.append(
            {
                "repository_id": str(row.repository_id),
                "repository_full_name": row.repository_full_name,
                "removed": row.removed_at is not None,
                "reviews": int(row.reviews or 0),
                "reviews_completed": int(row.completed or 0),
                "reviews_failed": int(row.failed or 0),
                "findings": int(repo_findings.findings) if repo_findings else 0,
                "suggestions": int(repo_findings.suggestions) if repo_findings else 0,
                "critical": int(repo_findings.critical) if repo_findings else 0,
                "high": int(repo_findings.high) if repo_findings else 0,
                "medium": int(repo_findings.medium) if repo_findings else 0,
                "low": int(repo_findings.low) if repo_findings else 0,
                "other_severity": int(repo_findings.other) if repo_findings else 0,
                "last_review_at": (
                    row.last_review_at.isoformat() if row.last_review_at else None
                ),
                "attribution": "review_ownership",
            }
        )
    repositories.sort(
        key=lambda item: (
            -item["findings"],
            -item["reviews"],
            item["repository_full_name"] or "",
        )
    )

    file_rows = (
        await db.execute(
            select(
                deduped.c.path.label("path"),
                func.count(func.distinct(deduped.c.review_id)).label(
                    "reviews_with_findings"
                ),
                func.count().label("findings"),
                func.max(deduped.c.rank).label("max_rank"),
            )
            .where(deduped.c.category != "IMPROVEMENT")
            .group_by(deduped.c.path)
            .order_by(
                func.count(func.distinct(deduped.c.review_id)).desc(),
                func.count().desc(),
                deduped.c.path.asc(),
            )
            .limit(FILE_LIMIT + 1)
        )
    ).all()
    files_truncated = len(file_rows) > FILE_LIMIT
    files = [
        {
            "path": row.path,
            "reviews_with_findings": int(row.reviews_with_findings or 0),
            "findings": int(row.findings or 0),
            "max_severity": _severity_from_rank(row.max_rank),
        }
        for row in file_rows[:FILE_LIMIT]
    ]

    reviews_with_findings = await db.scalar(
        select(func.count(func.distinct(deduped.c.review_id))).where(
            deduped.c.category != "IMPROVEMENT"
        )
    )

    verification = await _verification_summary(db, user_id, rng, repository_id)

    return {
        "range": rng.as_dict(),
        "filters": {
            "repository_id": str(repository_id) if repository_id else None,
        },
        "totals": {
            "reviews": int(counts.reviews or 0),
            "reviews_completed": int(counts.completed or 0),
            "reviews_failed": int(counts.failed or 0),
            "reviews_other_status": int(counts.other_statuses or 0),
            "pull_requests": int(counts.pull_requests or 0),
            "repositories": int(counts.repositories or 0),
            "findings": total_findings,
            "suggestions": suggestions,
            "reviews_with_findings": int(reviews_with_findings or 0),
            "last_review_at": (
                counts.last_review_at.isoformat() if counts.last_review_at else None
            ),
        },
        "severity": severity_counts,
        "categories": [
            {
                "category": bucket,
                "findings": category_counts[bucket],
                "suggestions": category_suggestions[bucket],
            }
            for bucket in category_counts
        ],
        "daily": daily,
        "repositories": repositories,
        "files": {
            "items": files,
            "limit": FILE_LIMIT,
            "truncated": files_truncated,
            "ranking": "distinct_reviews_with_findings",
            "note": (
                "Ranked by how many distinct reviews found something in the "
                "file. Revora does not record file touches, so no "
                "findings-per-touch ratio is computed."
            ),
        },
        "verification": verification,
        "attribution": {
            "repositories": "review_ownership",
            "note": (
                "Repositories the user owned when a review ran, including "
                "repositories removed since. Verifications are counted once "
                "per review, from its latest result."
            ),
        },
    }


def _severity_from_rank(rank: int | None) -> str | None:
    """Recover the strongest severity label from a numeric rank."""
    if not rank:
        return None
    for value, value_rank in (
        ("critical", 4),
        ("high", 3),
        ("medium", 2),
        ("low", 1),
    ):
        if rank >= value_rank:
            return value
    return None


async def _verification_summary(
    db: AsyncSession,
    user_id: uuid.UUID,
    rng: AnalyticsRange,
    repository_id: uuid.UUID | None,
) -> dict[str, Any]:
    """Verification outcomes, one row per review (its latest result).

    A re-executed review appends a new metrics row; summing every row would
    count the same review (and the same findings) once per rerun. The latest
    row per review is the review's current verification outcome.
    """
    review_day = _review_day()
    latest = (
        select(
            VerificationMetricModel.review_id.label("review_id"),
            VerificationMetricModel.total_findings.label("total_findings"),
            VerificationMetricModel.verified_findings.label("verified_findings"),
            VerificationMetricModel.rejected_findings.label("rejected_findings"),
            VerificationMetricModel.hallucinations_detected.label(
                "hallucinations_detected"
            ),
            VerificationMetricModel.false_positives_filtered.label(
                "false_positives_filtered"
            ),
            VerificationMetricModel.avg_confidence.label("avg_confidence"),
            func.row_number()
            .over(
                partition_by=VerificationMetricModel.review_id,
                order_by=[
                    VerificationMetricModel.created_at.desc(),
                    VerificationMetricModel.id.desc(),
                ],
            )
            .label("latest_rank"),
        )
        .join(Review, Review.id == VerificationMetricModel.review_id)
        .join(PullRequest, PullRequest.id == Review.pr_id)
        .join(Repository, Repository.id == PullRequest.repo_id)
        .join(Installation, Installation.id == Repository.installation_id)
        .where(
            Installation.user_id == user_id,
            review_day >= rng.start,
            review_day <= rng.end,
        )
    )
    if repository_id is not None:
        latest = latest.where(Repository.id == repository_id)
    latest_cte = latest.cte("latest_verification")

    row = (
        await db.execute(
            select(
                func.count().label("reviews_measured"),
                func.coalesce(func.sum(latest_cte.c.total_findings), 0).label(
                    "total_findings"
                ),
                func.coalesce(func.sum(latest_cte.c.verified_findings), 0).label(
                    "verified_findings"
                ),
                func.coalesce(func.sum(latest_cte.c.rejected_findings), 0).label(
                    "rejected_findings"
                ),
                func.coalesce(
                    func.sum(latest_cte.c.hallucinations_detected), 0
                ).label("hallucinations_detected"),
                func.coalesce(
                    func.sum(latest_cte.c.false_positives_filtered), 0
                ).label("false_positives_filtered"),
                func.coalesce(func.avg(latest_cte.c.avg_confidence), 0.0).label(
                    "avg_confidence"
                ),
            ).where(latest_cte.c.latest_rank == 1)
        )
    ).one()

    reviews_in_range = await db.scalar(
        select(func.count()).select_from(
            _owned_reviews(user_id, rng, repository_id).subquery()
        )
    )
    measured = int(row.reviews_measured or 0)
    total = int(reviews_in_range or 0)
    return {
        "reviews_measured": measured,
        "reviews_in_range": total,
        "coverage": _rate(measured, total),
        "verified_findings": int(row.verified_findings or 0),
        "total_findings": int(row.total_findings or 0),
        "rejected_findings": int(row.rejected_findings or 0),
        "hallucinations_detected": int(row.hallucinations_detected or 0),
        "false_positives_filtered": int(row.false_positives_filtered or 0),
        "avg_confidence": (
            round(float(row.avg_confidence or 0.0), 4) if measured else None
        ),
        "attribution": "latest_verification_per_review",
    }


# ------------------------------------------------------------------------- #
# Recurring findings
# ------------------------------------------------------------------------- #


async def recurring_findings(
    db: AsyncSession,
    user_id: uuid.UUID,
    rng: AnalyticsRange,
    *,
    repository_id: uuid.UUID | None = None,
    limit: int = RECURRING_LIMIT_DEFAULT,
    offset: int = 0,
) -> dict[str, Any]:
    """Findings whose fingerprint appears in more than one review.

    Recurrence is counted in *reviews*, not records: a rerun of the same
    review re-detects the same issue but is not a second recurrence, and the
    deduped CTE has already collapsed those rows. A finding without a usable
    fingerprint is never grouped - it is counted in excluded instead,
    because inventing a group from prose would be a fabricated recurrence.
    """
    bounded_limit = max(1, min(int(limit), RECURRING_LIMIT_MAX))
    bounded_offset = max(0, int(offset))

    deduped = _findings_deduped(user_id, rng, repository_id).cte("deduped_findings")
    with_fingerprint = (
        select(
            deduped.c.fingerprint.label("fingerprint"),
            deduped.c.review_id.label("review_id"),
            deduped.c.repository_id.label("repository_id"),
            deduped.c.repository_full_name.label("repository_full_name"),
            deduped.c.review_day.label("review_day"),
            deduped.c.created_at.label("created_at"),
            deduped.c.severity.label("severity"),
            deduped.c.rank.label("rank"),
            deduped.c.path.label("path"),
            deduped.c.category.label("category"),
            deduped.c.title.label("title"),
            deduped.c.description.label("description"),
        )
        .where(
            deduped.c.dedupe_rank == 1,
            deduped.c.fingerprint.isnot(None),
            deduped.c.category != "IMPROVEMENT",
        )
        .cte("findings_with_fingerprint")
    )

    totals = (
        select(
            with_fingerprint.c.fingerprint.label("fingerprint"),
            func.count(func.distinct(with_fingerprint.c.review_id)).label(
                "review_count"
            ),
            func.count(func.distinct(with_fingerprint.c.repository_id)).label(
                "repository_count"
            ),
            func.min(with_fingerprint.c.review_day).label("first_seen"),
            func.max(with_fingerprint.c.review_day).label("last_seen"),
            func.max(with_fingerprint.c.rank).label("max_rank"),
        )
        .group_by(with_fingerprint.c.fingerprint)
        .having(func.count(func.distinct(with_fingerprint.c.review_id)) >= 2)
        .cte("recurring")
    )

    latest = (
        select(
            with_fingerprint.c.fingerprint.label("fingerprint"),
            with_fingerprint.c.review_id.label("review_id"),
            with_fingerprint.c.repository_id.label("repository_id"),
            with_fingerprint.c.repository_full_name.label("repository_full_name"),
            with_fingerprint.c.review_day.label("review_day"),
            with_fingerprint.c.severity.label("severity"),
            with_fingerprint.c.rank.label("rank"),
            with_fingerprint.c.path.label("path"),
            with_fingerprint.c.category.label("category"),
            with_fingerprint.c.title.label("title"),
            with_fingerprint.c.description.label("description"),
            func.row_number()
            .over(
                partition_by=with_fingerprint.c.fingerprint,
                order_by=[
                    with_fingerprint.c.review_day.desc(),
                    with_fingerprint.c.created_at.desc(),
                ],
            )
            .label("latest_rank"),
        )
        .cte("latest_occurrence")
    )

    rows = (
        await db.execute(
            select(
                totals.c.fingerprint,
                totals.c.review_count,
                totals.c.repository_count,
                totals.c.first_seen,
                totals.c.last_seen,
                totals.c.max_rank,
                latest.c.review_id,
                latest.c.repository_id,
                latest.c.repository_full_name,
                latest.c.review_day,
                latest.c.severity,
                latest.c.path,
                latest.c.category,
                latest.c.title,
                latest.c.description,
            )
            .join(latest, latest.c.fingerprint == totals.c.fingerprint)
            .where(latest.c.latest_rank == 1)
            .order_by(
                totals.c.review_count.desc(),
                totals.c.last_seen.desc(),
                totals.c.fingerprint.asc(),
            )
            .limit(bounded_limit + 1)
            .offset(bounded_offset)
        )
    ).all()

    has_more = len(rows) > bounded_limit
    total = await db.scalar(select(func.count()).select_from(totals))

    excluded_row = (
        await db.execute(
            select(
                func.count().label("verified_findings"),
                func.coalesce(
                    func.sum(case((deduped.c.fingerprint.is_(None), 1), else_=0)),
                    0,
                ).label("without_fingerprint"),
                func.coalesce(
                    func.sum(case((deduped.c.path.is_(None), 1), else_=0)), 0
                ).label("pathless"),
            )
            .where(
                deduped.c.dedupe_rank == 1,
                deduped.c.category != "IMPROVEMENT",
            )
        )
    ).one()

    items = [
        {
            "fingerprint": row.fingerprint,
            "review_count": int(row.review_count or 0),
            "repository_count": int(row.repository_count or 0),
            "first_seen": row.first_seen.isoformat() if row.first_seen else None,
            "last_seen": row.last_seen.isoformat() if row.last_seen else None,
            "max_severity": _severity_from_rank(row.max_rank),
            "latest": {
                "review_id": str(row.review_id),
                "repository_id": str(row.repository_id),
                "repository_full_name": row.repository_full_name,
                "date": row.review_day.isoformat() if row.review_day else None,
                "path": row.path,
                "category": row.category,
                "severity": row.severity,
                "title": row.title,
                "description": row.description,
            },
        }
        for row in rows[:bounded_limit]
    ]

    return {
        "range": rng.as_dict(),
        "filters": {
            "repository_id": str(repository_id) if repository_id else None,
        },
        "pagination": {
            "limit": bounded_limit,
            "offset": bounded_offset,
            "returned": len(items),
            "total": int(total or 0),
            "has_more": has_more,
        },
        "items": items,
        "excluded": {
            "findings_without_fingerprint": int(excluded_row.without_fingerprint or 0),
            "pathless_findings": int(excluded_row.pathless or 0),
            "verified_findings_considered": int(excluded_row.verified_findings or 0),
            "note": (
                "Findings without a fingerprint cannot be grouped and are "
                "excluded from recurrence; pathless findings are included "
                "when their fingerprint identifies them."
            ),
        },
    }


# ------------------------------------------------------------------------- #
# Deterministic insights
# ------------------------------------------------------------------------- #

#: Minimum number of requests before a rate is worth stating. Below this the
#: denominator is too small for the comparison to mean anything.
_MIN_REQUESTS = 20
_MIN_REQUESTS_FOR_SHARE = 10
_MIN_REVIEWS_FOR_COVERAGE = 5
_MIN_FINDINGS_FOR_CONCENTRATION = 5
_MIN_PERIOD_FINDINGS = 3
_TREND_WINDOW_DAYS = 7


def _insight(
    insight_id: str,
    severity: str,
    title: str,
    detail: str,
    metric_name: str,
    value: Any,
    unit: str,
    sample_size: int,
    evidence: dict[str, Any] | None = None,
) -> dict[str, Any]:
    payload = {
        "id": insight_id,
        "severity": severity,
        "title": title,
        "detail": detail,
        "metric": {
            "name": metric_name,
            "value": value,
            "unit": unit,
            "sample_size": sample_size,
        },
    }
    if evidence is not None:
        payload["evidence"] = evidence
    return payload


def _suppressed(
    insight_id: str, reason: str, actual: Any, required: Any
) -> dict[str, Any]:
    return {
        "id": insight_id,
        "reason": reason,
        "actual": actual,
        "required": required,
    }


def build_insights(
    usage: dict[str, Any],
    reviews: dict[str, Any],
    *,
    recurring_total: int,
    top_recurring: dict[str, Any] | None,
) -> dict[str, Any]:
    """Deterministic statements, each traceable to a metric above.

    No model is consulted and no sentence is generated from anything except
    the aggregates passed in. A rule that cannot clear its own sample-size
    floor is reported as suppressed instead of being softened into a weaker
    claim, so a quiet tenant sees "not enough data" rather than a fabricated
    trend.
    """
    insights: list[dict[str, Any]] = []
    suppressed: list[dict[str, Any]] = []

    totals = usage["totals"]
    requests = int(totals["requests"])
    errors = int(totals["errors"])
    sources = usage["usage_sources"]
    estimated = int(sources["estimated"]["requests"])
    missing = int(sources["missing"]["requests"])
    unknown = int(sources["unknown"]["requests"])
    provider = int(sources["provider"]["requests"])

    # -- usage: failure rate ------------------------------------------------
    if requests >= _MIN_REQUESTS:
        if errors >= 1:
            rate = float(totals["error_rate"] or 0.0)
            insights.append(
                _insight(
                    "usage.failure_rate",
                    "warning" if rate >= 0.05 else "info",
                    f"{errors} of {requests} AI requests failed",
                    f"Recorded failure rate is {rate:.1%} over the selected "
                    "range. Failed requests keep their recorded token and cost "
                    "figures; nothing is imputed for them.",
                    "usage.error_rate",
                    rate,
                    "ratio",
                    requests,
                    {"errors": errors, "requests": requests},
                )
            )
        else:
            suppressed.append(_suppressed("usage.failure_rate", "no_failures", 0, 1))
    else:
        suppressed.append(
            _suppressed(
                "usage.failure_rate", "insufficient_data", requests, _MIN_REQUESTS
            )
        )

    # -- usage: provenance quality -----------------------------------------
    if requests >= _MIN_REQUESTS_FOR_SHARE:
        if estimated or unknown:
            unmeasured = estimated + unknown
            insights.append(
                _insight(
                    "usage.provenance",
                    "info",
                    f"{unmeasured} of {requests} requests lack provider-reported usage",
                    f"{provider} requests carry provider-reported token figures, "
                    f"{estimated} are locally estimated and {unknown} are "
                    "unknown. Cost is recorded, not measured, where usage is "
                    "estimated or unknown.",
                    "usage.provider_reported_share",
                    _rate(provider, requests),
                    "ratio",
                    requests,
                    {
                        "provider": provider,
                        "estimated": estimated,
                        "unknown": unknown,
                        "missing": missing,
                    },
                )
            )
        if missing:
            insights.append(
                _insight(
                    "usage.missing_usage",
                    "info",
                    f"{missing} requests recorded no token usage",
                    "These requests report zero tokens because no provider "
                    "figure was available; they are counted as missing rather "
                    "than estimated.",
                    "usage.missing_requests",
                    missing,
                    "count",
                    requests,
                )
            )
        unclassified = sum(
            int(surface["requests"])
            for surface in usage["surfaces"]
            if surface["surface"] == "unclassified"
        )
        if unclassified:
            insights.append(
                _insight(
                    "usage.unclassified_surface",
                    "info",
                    f"{unclassified} requests have no classified surface",
                    "Surface attribution is server-assigned; these requests "
                    "were recorded before it existed or by a path without one.",
                    "usage.unclassified_surface_share",
                    _rate(unclassified, requests),
                    "ratio",
                    requests,
                )
            )
    else:
        suppressed.append(
            _suppressed(
                "usage.provenance",
                "insufficient_data",
                requests,
                _MIN_REQUESTS_FOR_SHARE,
            )
        )

    # -- usage: provider concentration -------------------------------------
    if requests >= _MIN_REQUESTS and usage["providers"]:
        top_provider = usage["providers"][0]
        share = top_provider["requests"] / requests
        if share >= 0.8:
            insights.append(
                _insight(
                    "usage.provider_concentration",
                    "info",
                    f"{share:.0%} of requests used {top_provider['provider']}",
                    "A single provider carries most recorded traffic; an "
                    "outage there would be felt across every surface.",
                    "usage.top_provider_share",
                    round(share, 4),
                    "ratio",
                    requests,
                    {"provider": top_provider["provider"]},
                )
            )
    else:
        suppressed.append(
            _suppressed(
                "usage.provider_concentration",
                "insufficient_data",
                requests,
                _MIN_REQUESTS,
            )
        )

    # -- reviews: critical findings ----------------------------------------
    severity = reviews["severity"]
    critical = int(severity.get("critical", 0))
    findings = int(reviews["totals"]["findings"])
    if critical >= 1:
        insights.append(
            _insight(
                "review.critical_findings",
                "critical",
                f"{critical} critical finding{'s' if critical != 1 else ''} reported",
                "Critical findings are counted once per review; reruns of the "
                "same review do not multiply them.",
                "review.critical_findings",
                critical,
                "count",
                findings,
                {"reviews_with_findings": reviews["totals"]["reviews_with_findings"]},
            )
        )
    else:
        suppressed.append(
            _suppressed("review.critical_findings", "none_present", 0, 1)
        )

    # -- findings: recurrence ----------------------------------------------
    if recurring_total >= 1:
        detail = (
            "These problems were detected in at least two different reviews, "
            "so they are not one-off noise."
        )
        if top_recurring:
            latest = top_recurring.get("latest") or {}
            detail += (
                f" Most frequent: {latest.get('category') or 'finding'} in "
                f"{latest.get('path') or 'an unnamed file'} "
                f"({top_recurring.get('review_count')} reviews)."
            )
        insights.append(
            _insight(
                "review.recurring_findings",
                "warning" if recurring_total >= 3 else "info",
                (
                    f"{recurring_total} finding recurs across reviews"
                    if recurring_total == 1
                    else f"{recurring_total} findings recur across reviews"
                ),
                detail,
                "review.recurring_findings",
                recurring_total,
                "count",
                findings,
            )
        )
    else:
        suppressed.append(
            _suppressed("review.recurring_findings", "no_recurrence", 0, 1)
        )

    # -- findings: repository concentration ---------------------------------
    repositories = reviews["repositories"]
    if findings >= _MIN_FINDINGS_FOR_CONCENTRATION and repositories:
        top_repo = repositories[0]
        share = top_repo["findings"] / findings if findings else 0.0
        if share >= 0.5:
            insights.append(
                _insight(
                    "review.repository_concentration",
                    "info",
                    f"{share:.0%} of findings came from "
                    f"{top_repo['repository_full_name']}",
                    f"{top_repo['findings']} of {findings} findings were "
                    "reported in one repository.",
                    "review.top_repository_share",
                    round(share, 4),
                    "ratio",
                    findings,
                    {"repository_id": top_repo["repository_id"]},
                )
            )
    else:
        suppressed.append(
            _suppressed(
                "review.repository_concentration",
                "insufficient_data",
                findings,
                _MIN_FINDINGS_FOR_CONCENTRATION,
            )
        )

    # -- findings: recent trend --------------------------------------------
    daily = reviews["daily"]
    periods = _TREND_WINDOW_DAYS
    if int(usage["range"]["days"]) >= periods * 2 and len(daily) >= periods * 2:
        previous = sum(int(day["findings"]) for day in daily[-periods * 2 : -periods])
        current = sum(int(day["findings"]) for day in daily[-periods:])
        if previous >= _MIN_PERIOD_FINDINGS and current >= _MIN_PERIOD_FINDINGS:
            change = (current - previous) / previous
            if abs(change) >= 0.25:
                direction = "increased" if change > 0 else "decreased"
                insights.append(
                    _insight(
                        "review.findings_trend",
                        "info",
                        f"Findings {direction} {abs(change):.0%} in the last "
                        f"{periods} days",
                        f"{current} findings in the last {periods} days versus "
                        f"{previous} in the {periods} days before.",
                        "review.findings_change",
                        round(change, 4),
                        "ratio",
                        current + previous,
                        {"current": current, "previous": previous},
                    )
                )
            else:
                suppressed.append(
                    _suppressed(
                        "review.findings_trend", "stable", round(change, 4), 0.25
                    )
                )
        else:
            suppressed.append(
                _suppressed(
                    "review.findings_trend",
                    "insufficient_data",
                    {"current": current, "previous": previous},
                    {"minimum_findings_per_period": _MIN_PERIOD_FINDINGS},
                )
            )
    else:
        suppressed.append(
            _suppressed(
                "review.findings_trend",
                "range_too_short",
                int(usage["range"]["days"]),
                periods * 2,
            )
        )

    # -- verification coverage ---------------------------------------------
    verification = reviews["verification"]
    measured = int(verification["reviews_measured"])
    reviews_total = int(reviews["totals"]["reviews"])
    if reviews_total >= _MIN_REVIEWS_FOR_COVERAGE:
        if measured < reviews_total:
            insights.append(
                _insight(
                    "review.verification_coverage",
                    "info",
                    f"{measured} of {reviews_total} reviews have a "
                    "verification result",
                    "Verification outcomes are taken from each review's latest "
                    "result; reviews without one are not counted as verified.",
                    "review.verification_coverage",
                    _rate(measured, reviews_total),
                    "ratio",
                    reviews_total,
                )
            )
    else:
        suppressed.append(
            _suppressed(
                "review.verification_coverage",
                "insufficient_data",
                reviews_total,
                _MIN_REVIEWS_FOR_COVERAGE,
            )
        )

    severity_order = {"critical": 0, "warning": 1, "info": 2}
    insights.sort(
        key=lambda item: (severity_order.get(item["severity"], 3), item["id"])
    )

    return {
        "range": usage["range"],
        "insights": insights,
        "suppressed": suppressed,
        "coverage": {
            "requests": requests,
            "reviews": reviews_total,
            "findings": findings,
            "recurring_findings": recurring_total,
        },
        "note": (
            "Every insight is derived from the aggregates on the usage and "
            "review endpoints and names the metric it came from. Rules that "
            "cannot clear their sample floor are listed under suppressed."
        ),
    }
