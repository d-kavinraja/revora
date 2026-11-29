"""Phase 3 read-side analytics: usage and review aggregates.

The fixtures are disposable (in-memory SQLite via test_db) and are built to
exercise the semantics the dashboards depend on: rerun deduplication,
fingerprint identity, review-time attribution, removed repositories, tenancy,
and honest provenance labels. Nothing here touches the developer database.
"""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

import app.models  # noqa: F401  (register tables)
from app.api.v1.endpoints.analytics_read import (
    get_analytics_insights,
    get_recurring_findings,
    get_review_analytics,
)
from app.models.github import Installation, PullRequest, Repository
from app.models.observability import LLMRequestLog
from app.models.review import Review
from app.models.user import User
from app.models.verification import VerificationMetricModel, VerificationResultModel
from app.services.analytics_read import (
    MAX_RANGE_DAYS,
    RECURRING_LIMIT_MAX,
    recurring_findings,
    resolve_range,
    review_overview,
    usage_overview,
)
from app.services.analytics_shared import finding_fingerprint

#: A fixed instant, so daily buckets and range edges are reproducible.
BASE = datetime(2026, 5, 20, 12, 0, tzinfo=UTC)
START = BASE - timedelta(days=10)
END = BASE + timedelta(days=1)


def _rng():
    return resolve_range(START, END)


async def _user(db: AsyncSession, email: str, role: str = "user") -> User:
    user = User(
        id=uuid.uuid4(),
        name="Analytics User",
        email=email,
        role=role,
        is_verified=True,
    )
    db.add(user)
    await db.commit()
    await db.refresh(user)
    return user


async def _scaffold(
    db: AsyncSession,
    user: User,
    *,
    installation_id: int,
    removed_at: datetime | None = None,
    full_name: str = "owner/repo",
    name: str = "repo",
    completed_at: datetime | None = BASE,
    created_at: datetime | None = None,
    status: str = "completed",
) -> dict:
    installation = Installation(
        id=uuid.uuid4(),
        installation_id=installation_id,
        account_id=installation_id + 1000,
        account_login="owner",
        account_type="User",
        user_id=user.id,
        repository_selection="all",
        permissions={},
        events={},
        permissions_ok=True,
    )
    db.add(installation)
    repo = Repository(
        id=uuid.uuid4(),
        github_id=installation_id + 5000,
        name=name,
        full_name=full_name,
        installation_id=installation.id,
        reviews_enabled=True,
        removed_at=removed_at,
    )
    db.add(repo)
    pr = PullRequest(
        id=uuid.uuid4(),
        repo_id=repo.id,
        pr_number=1,
        title="PR title",
        author="owner",
        head_sha="a" * 40,
        base_branch="main",
        head_branch="feature",
        status="open",
    )
    db.add(pr)
    review = Review(
        id=uuid.uuid4(),
        pr_id=pr.id,
        status=status,
        started_at=(completed_at - timedelta(minutes=5)) if completed_at else None,
        completed_at=completed_at,
    )
    if created_at is not None:
        review.created_at = created_at
    db.add(review)
    await db.commit()
    return {"installation": installation, "repo": repo, "pr": pr, "review": review}


async def _extra_review(
    db: AsyncSession,
    scaffold: dict,
    *,
    completed_at: datetime | None = BASE,
    status: str = "completed",
) -> Review:
    """A second review on the same pull request (a later run)."""
    review = Review(
        id=uuid.uuid4(),
        pr_id=scaffold["pr"].id,
        status=status,
        started_at=(completed_at - timedelta(minutes=5)) if completed_at else None,
        completed_at=completed_at,
    )
    db.add(review)
    await db.commit()
    return review


def _finding(
    review_id,
    *,
    file_path: str = "app/main.py",
    normalized_path: str | None = None,
    fingerprint: str | None = None,
    line_number: int | None = 10,
    category: str = "BUG",
    severity: str = "HIGH",
    description: str = "Something is wrong here",
    title: str | None = "Finding",
    is_verified: bool = True,
) -> VerificationResultModel:
    return VerificationResultModel(
        id=uuid.uuid4(),
        review_id=review_id,
        finding_id=str(uuid.uuid4()),
        fingerprint=fingerprint,
        file_path=file_path,
        normalized_path=normalized_path,
        line_number=line_number,
        category=category,
        severity=severity,
        title=title,
        description=description,
        is_verified=is_verified,
        confidence_score=0.9,
    )


def _metric(
    review_id,
    *,
    total_findings: int = 3,
    verified_findings: int = 2,
    rejected_findings: int = 1,
    hallucinations_detected: int = 0,
    false_positives_filtered: int = 0,
    avg_confidence: float = 0.8,
    created_at: datetime | None = None,
) -> VerificationMetricModel:
    row = VerificationMetricModel(
        id=uuid.uuid4(),
        review_id=review_id,
        total_findings=total_findings,
        verified_findings=verified_findings,
        rejected_findings=rejected_findings,
        hallucinations_detected=hallucinations_detected,
        false_positives_filtered=false_positives_filtered,
        avg_confidence=avg_confidence,
        verification_duration_ms=100,
    )
    if created_at is not None:
        row.created_at = created_at
    return row


def _usage(
    user: User,
    *,
    provider: str = "openai",
    model: str = "gpt-4o",
    surface: str | None = "review",
    usage_source: str = "provider",
    input_tokens: int = 100,
    output_tokens: int = 50,
    cost_usd: float = 0.01,
    status: str = "success",
    started_at: datetime = BASE,
    latency_ms: float = 120.0,
    was_fallback: bool = False,
    review_id=None,
) -> LLMRequestLog:
    return LLMRequestLog(
        id=uuid.uuid4(),
        request_id=str(uuid.uuid4()),
        user_id=user.id,
        provider=provider,
        model=model,
        feature="review",
        surface=surface,
        usage_source=usage_source,
        messages_hash="a" * 64,
        status=status,
        started_at=started_at,
        completed_at=started_at + timedelta(seconds=1),
        latency_ms=latency_ms,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cost_usd=cost_usd,
        was_fallback=was_fallback,
        attempt_number=1,
        review_id=review_id,
    )


# ---------------------------------------------------------------------------
# Usage analytics
# ---------------------------------------------------------------------------


async def test_usage_totals_and_breakdowns(test_db):
    user = await _user(test_db, "usage-totals@example.com")
    test_db.add_all(
        [
            _usage(user, input_tokens=100, output_tokens=50, cost_usd=0.01),
            _usage(user, input_tokens=200, output_tokens=60, cost_usd=0.02),
            _usage(
                user,
                provider="anthropic",
                model="claude-sonnet-4",
                usage_source="estimated",
                input_tokens=10,
                output_tokens=5,
                cost_usd=0.003,
            ),
        ]
    )
    await test_db.commit()

    payload = await usage_overview(test_db, user.id, _rng())

    totals = payload["totals"]
    assert totals["requests"] == 3
    assert totals["input_tokens"] == 310
    assert totals["output_tokens"] == 115
    assert totals["total_tokens"] == 425
    assert totals["cost_usd"] == pytest.approx(0.033)
    assert totals["success"] == 3
    assert totals["errors"] == 0
    assert totals["error_rate"] == 0.0

    assert [item["provider"] for item in payload["providers"]] == [
        "openai",
        "anthropic",
    ]
    assert payload["providers"][0]["requests"] == 2
    assert [item["model"] for item in payload["models"]["items"]] == [
        "gpt-4o",
        "claude-sonnet-4",
    ]
    assert payload["models"]["truncated"] is False

    assert payload["surfaces"] == [
        {
            "surface": "review",
            "requests": 3,
            "input_tokens": 310,
            "output_tokens": 115,
            "cost_usd": pytest.approx(0.033),
        }
    ]

    assert set(payload["usage_sources"]) == {
        "provider",
        "estimated",
        "unknown",
        "missing",
    }
    assert payload["usage_sources"]["provider"]["requests"] == 2
    assert payload["usage_sources"]["estimated"]["requests"] == 1
    assert payload["usage_sources"]["unknown"]["requests"] == 0
    assert payload["usage_sources"]["missing"]["requests"] == 0

    assert payload["attribution"]["scope"] == "user_account"
    assert payload["attribution"]["cost_basis"] == "recorded"

    assert len(payload["daily"]) == 12
    assert sum(day["requests"] for day in payload["daily"]) == 3
    assert payload["range"]["start"] == START.isoformat()
    assert payload["range"]["days"] == 12
    assert payload["range"]["default_applied"] is False


async def test_usage_filters_apply_to_every_breakdown(test_db):
    user = await _user(test_db, "usage-filters@example.com")
    test_db.add_all(
        [
            _usage(user, provider="openai", model="gpt-4o", surface="review"),
            _usage(user, provider="openai", model="gpt-4o-mini", surface="chat"),
            _usage(
                user,
                provider="anthropic",
                model="claude-sonnet-4",
                surface=None,
            ),
        ]
    )
    await test_db.commit()

    by_provider = await usage_overview(test_db, user.id, _rng(), provider="openai")
    assert by_provider["totals"]["requests"] == 2
    assert {item["provider"] for item in by_provider["providers"]} == {"openai"}

    by_model = await usage_overview(test_db, user.id, _rng(), model="gpt-4o-mini")
    assert by_model["totals"]["requests"] == 1
    assert by_model["surfaces"][0]["surface"] == "chat"

    by_surface = await usage_overview(test_db, user.id, _rng(), surface="review")
    assert by_surface["totals"]["requests"] == 1

    unclassified = await usage_overview(
        test_db, user.id, _rng(), surface="unclassified"
    )
    assert unclassified["totals"]["requests"] == 1
    assert unclassified["surfaces"][0]["surface"] == "unclassified"
    assert unclassified["filters"]["surface"] == "unclassified"


async def test_usage_reports_unknown_provenance_instead_of_guessing(test_db):
    user = await _user(test_db, "usage-provenance@example.com")
    test_db.add_all(
        [
            _usage(user, usage_source="provider"),
            _usage(user, usage_source="nonsense-source"),
            _usage(user, usage_source="missing", input_tokens=0, output_tokens=0),
        ]
    )
    await test_db.commit()

    payload = await usage_overview(test_db, user.id, _rng())

    assert payload["usage_sources"]["provider"]["requests"] == 1
    assert payload["usage_sources"]["unknown"]["requests"] == 1
    assert payload["usage_sources"]["missing"]["requests"] == 1
    assert sum(
        item["requests"] for item in payload["usage_sources"].values()
    ) == 3


async def test_usage_status_counts_and_other_statuses(test_db):
    user = await _user(test_db, "usage-status@example.com")
    test_db.add_all(
        [
            _usage(user, status="success"),
            _usage(user, status="error"),
            _usage(user, status="fallback", was_fallback=True),
            _usage(user, status="error", was_fallback=True),
        ]
    )
    await test_db.commit()

    payload = await usage_overview(test_db, user.id, _rng())

    assert payload["totals"]["success"] == 1
    assert payload["totals"]["errors"] == 2
    assert payload["totals"]["other_statuses"] == 1
    assert payload["totals"]["error_rate"] == 0.5
    assert payload["totals"]["fallback_requests"] == 2


async def test_usage_is_scoped_to_the_caller_and_the_window(test_db):
    owner = await _user(test_db, "usage-owner@example.com")
    other = await _user(test_db, "usage-other@example.com")
    test_db.add_all(
        [
            _usage(owner),
            _usage(other),
            _usage(owner, started_at=START - timedelta(days=2)),
            _usage(owner, started_at=END + timedelta(days=2)),
        ]
    )
    await test_db.commit()

    payload = await usage_overview(test_db, owner.id, _rng())
    assert payload["totals"]["requests"] == 1


async def test_usage_daily_series_fills_quiet_days(test_db):
    user = await _user(test_db, "usage-daily@example.com")
    test_db.add(_usage(user))
    await test_db.commit()

    payload = await usage_overview(test_db, user.id, _rng())

    assert [day["date"] for day in payload["daily"]] == [
        (START + timedelta(days=offset)).date().isoformat() for offset in range(12)
    ]
    busy = [day for day in payload["daily"] if day["requests"]]
    assert len(busy) == 1


async def test_usage_rejects_unknown_surface(test_db):
    user = await _user(test_db, "usage-bad-surface@example.com")
    with pytest.raises(HTTPException) as excinfo:
        await usage_overview(test_db, user.id, _rng(), surface="telepathy")
    assert excinfo.value.status_code == 400


# ---------------------------------------------------------------------------
# Review / findings analytics
# ---------------------------------------------------------------------------


async def test_review_totals_and_finding_counts(test_db):
    user = await _user(test_db, "review-totals@example.com")
    first = await _scaffold(test_db, user, installation_id=9301)
    second = await _scaffold(test_db, user, installation_id=9302)
    test_db.add_all(
        [
            _finding(first["review"].id, severity="CRITICAL", category="SECURITY"),
            _finding(first["review"].id, line_number=40, severity="LOW"),
            _finding(second["review"].id, line_number=70, severity="MEDIUM"),
            _metric(first["review"].id),
        ]
    )
    await test_db.commit()

    payload = await review_overview(test_db, user.id, _rng())

    totals = payload["totals"]
    assert totals["reviews"] == 2
    assert totals["reviews_completed"] == 2
    assert totals["reviews_failed"] == 0
    assert totals["pull_requests"] == 2
    assert totals["repositories"] == 2
    assert totals["findings"] == 3
    assert totals["suggestions"] == 0
    assert totals["reviews_with_findings"] == 2
    assert payload["severity"] == {
        "critical": 1,
        "high": 0,
        "medium": 1,
        "low": 1,
        "other": 0,
    }
    assert len(payload["daily"]) == 12
    assert sum(day["reviews"] for day in payload["daily"]) == 2
    assert sum(day["findings"] for day in payload["daily"]) == 3
    assert payload["verification"]["reviews_measured"] == 1
    assert payload["verification"]["reviews_in_range"] == 2


async def test_review_improvement_is_a_suggestion_not_a_finding(test_db):
    user = await _user(test_db, "review-improvement@example.com")
    scaffold = await _scaffold(test_db, user, installation_id=9303)
    test_db.add_all(
        [
            _finding(scaffold["review"].id, category="BUG", severity="HIGH"),
            _finding(
                scaffold["review"].id,
                line_number=30,
                category="IMPROVEMENT",
                severity="LOW",
                description="Consider extracting a helper",
            ),
        ]
    )
    await test_db.commit()

    payload = await review_overview(test_db, user.id, _rng())

    assert payload["totals"]["findings"] == 1
    assert payload["totals"]["suggestions"] == 1
    assert payload["severity"]["low"] == 0
    categories = {item["category"]: item for item in payload["categories"]}
    assert categories["IMPROVEMENT"]["suggestions"] == 1
    assert categories["BUG"]["findings"] == 1


async def test_review_rerun_dedupes_fingerprint_keeping_strongest(test_db):
    user = await _user(test_db, "review-rerun@example.com")
    scaffold = await _scaffold(test_db, user, installation_id=9304)
    fingerprint = finding_fingerprint("app/main.py", "BUG", "Off by one")
    test_db.add_all(
        [
            _finding(
                scaffold["review"].id,
                fingerprint=fingerprint,
                severity="LOW",
                description="Off by one",
            ),
            _finding(
                scaffold["review"].id,
                fingerprint=fingerprint,
                severity="CRITICAL",
                description="Off by one",
            ),
        ]
    )
    await test_db.commit()

    payload = await review_overview(test_db, user.id, _rng())

    assert payload["totals"]["findings"] == 1
    assert payload["severity"]["critical"] == 1
    assert payload["severity"]["low"] == 0
    assert payload["totals"]["reviews_with_findings"] == 1


async def test_review_legacy_rows_without_fingerprint_dedupe_like_dashboard(test_db):
    user = await _user(test_db, "review-legacy@example.com")
    scaffold = await _scaffold(test_db, user, installation_id=9305)
    test_db.add_all(
        [
            _finding(scaffold["review"].id, line_number=10, severity="LOW"),
            _finding(scaffold["review"].id, line_number=10, severity="HIGH"),
        ]
    )
    await test_db.commit()

    payload = await review_overview(test_db, user.id, _rng())

    assert payload["totals"]["findings"] == 1
    assert payload["severity"]["high"] == 1
    assert payload["severity"]["low"] == 0


async def test_review_line_drift_stays_a_separate_finding_without_fingerprint(test_db):
    user = await _user(test_db, "review-drift@example.com")
    scaffold = await _scaffold(test_db, user, installation_id=9306)
    test_db.add_all(
        [
            _finding(scaffold["review"].id, line_number=10),
            _finding(scaffold["review"].id, line_number=20),
        ]
    )
    await test_db.commit()

    payload = await review_overview(test_db, user.id, _rng())

    assert payload["totals"]["findings"] == 2


async def test_review_severity_and_category_normalisation(test_db):
    user = await _user(test_db, "review-severity@example.com")
    scaffold = await _scaffold(test_db, user, installation_id=9307)
    test_db.add_all(
        [
            _finding(scaffold["review"].id, severity="", line_number=1),
            _finding(scaffold["review"].id, severity="UNRECOGNISED", line_number=2),
            _finding(
                scaffold["review"].id,
                severity="HIGH",
                category="WEIRD",
                line_number=3,
            ),
        ]
    )
    await test_db.commit()

    payload = await review_overview(test_db, user.id, _rng())

    assert payload["severity"]["medium"] == 1
    assert payload["severity"]["other"] == 1
    assert payload["severity"]["high"] == 1
    categories = {item["category"]: item["findings"] for item in payload["categories"]}
    assert categories["other"] == 1


async def test_review_ignores_unverified_and_foreign_findings(test_db):
    owner = await _user(test_db, "review-owner@example.com")
    other = await _user(test_db, "review-other@example.com")
    mine = await _scaffold(test_db, owner, installation_id=9308)
    theirs = await _scaffold(test_db, other, installation_id=9309)
    test_db.add_all(
        [
            _finding(mine["review"].id, is_verified=False),
            _finding(theirs["review"].id),
        ]
    )
    await test_db.commit()

    payload = await review_overview(test_db, owner.id, _rng())

    assert payload["totals"]["findings"] == 0
    assert payload["totals"]["reviews"] == 1


async def test_review_attributes_to_completion_time(test_db):
    user = await _user(test_db, "review-attribution@example.com")
    # Created long ago, completed inside the window: counts.
    finished_inside = await _scaffold(
        test_db,
        user,
        installation_id=9310,
        created_at=START - timedelta(days=40),
        completed_at=BASE,
    )
    # Created inside the window but still running past its end: does not count.
    finished_outside = await _scaffold(
        test_db,
        user,
        installation_id=9311,
        created_at=BASE,
        completed_at=END + timedelta(days=3),
    )
    test_db.add_all(
        [
            _finding(finished_inside["review"].id),
            _finding(finished_outside["review"].id),
        ]
    )
    await test_db.commit()

    payload = await review_overview(test_db, user.id, _rng())

    assert payload["totals"]["reviews"] == 1
    assert payload["totals"]["findings"] == 1
    assert payload["repositories"][0]["repository_id"] == str(
        finished_inside["repo"].id
    )


async def test_review_includes_removed_repository_history(test_db):
    user = await _user(test_db, "review-removed@example.com")
    scaffold = await _scaffold(
        test_db,
        user,
        installation_id=9312,
        removed_at=BASE - timedelta(days=1),
    )
    test_db.add(_finding(scaffold["review"].id))
    await test_db.commit()

    payload = await review_overview(test_db, user.id, _rng())

    assert payload["totals"]["reviews"] == 1
    assert payload["totals"]["findings"] == 1
    assert payload["repositories"][0]["removed"] is True
    assert payload["repositories"][0]["attribution"] == "review_ownership"


async def test_review_repository_filter_is_ownership_checked(test_db):
    owner = await _user(test_db, "review-scope@example.com")
    other = await _user(test_db, "review-scope-other@example.com")
    mine = await _scaffold(test_db, owner, installation_id=9313)
    theirs = await _scaffold(test_db, other, installation_id=9314)
    test_db.add_all(
        [
            _finding(mine["review"].id),
            _finding(theirs["review"].id, description="Not yours"),
        ]
    )
    await test_db.commit()

    scoped = await review_overview(
        test_db, owner.id, _rng(), repository_id=mine["repo"].id
    )
    assert scoped["totals"]["findings"] == 1
    assert scoped["filters"]["repository_id"] == str(mine["repo"].id)

    with pytest.raises(HTTPException) as excinfo:
        await get_review_analytics(
            start=START,
            end=END,
            repository_id=str(theirs["repo"].id),
            db=test_db,
            current_user=owner,
            _=None,
        )
    assert excinfo.value.status_code == 404


async def test_review_files_ranked_by_distinct_reviews(test_db):
    user = await _user(test_db, "review-files@example.com")
    first = await _scaffold(test_db, user, installation_id=9315)
    second = await _scaffold(test_db, user, installation_id=9316)
    test_db.add_all(
        [
            _finding(
                first["review"].id,
                file_path="app/main.py",
                normalized_path="app/main.py",
            ),
            _finding(
                second["review"].id,
                file_path="app/main.py",
                normalized_path="app/main.py",
            ),
            _finding(
                first["review"].id,
                file_path="app/other.py",
                normalized_path="app/other.py",
                line_number=99,
            ),
            _finding(
                first["review"].id,
                file_path="app/other.py",
                normalized_path="app/other.py",
                line_number=120,
            ),
        ]
    )
    await test_db.commit()

    payload = await review_overview(test_db, user.id, _rng())

    assert payload["files"]["ranking"] == "distinct_reviews_with_findings"
    files = payload["files"]["items"]
    assert files[0]["path"] == "app/main.py"
    assert files[0]["reviews_with_findings"] == 2
    assert files[1]["path"] == "app/other.py"
    assert files[1]["reviews_with_findings"] == 1
    assert files[1]["findings"] == 2


async def test_review_verification_uses_latest_metric_per_review(test_db):
    user = await _user(test_db, "review-verification@example.com")
    scaffold = await _scaffold(test_db, user, installation_id=9317)
    test_db.add_all(
        [
            _metric(
                scaffold["review"].id,
                total_findings=3,
                verified_findings=2,
                rejected_findings=1,
                created_at=BASE - timedelta(hours=2),
            ),
            _metric(
                scaffold["review"].id,
                total_findings=5,
                verified_findings=4,
                rejected_findings=1,
                hallucinations_detected=1,
                avg_confidence=0.7,
                created_at=BASE,
            ),
        ]
    )
    await test_db.commit()

    payload = await review_overview(test_db, user.id, _rng())

    verification = payload["verification"]
    assert verification["reviews_measured"] == 1
    assert verification["total_findings"] == 5
    assert verification["verified_findings"] == 4
    assert verification["rejected_findings"] == 1
    assert verification["hallucinations_detected"] == 1
    assert verification["avg_confidence"] == pytest.approx(0.7)
    assert verification["coverage"] == 1.0


# ---------------------------------------------------------------------------
# Recurring findings
# ---------------------------------------------------------------------------


async def test_recurring_requires_two_distinct_reviews(test_db):
    user = await _user(test_db, "recurring-single@example.com")
    scaffold = await _scaffold(test_db, user, installation_id=9401)
    fingerprint = finding_fingerprint("app/main.py", "BUG", "Off by one")
    # A rerun of one review is not a recurrence.
    test_db.add_all(
        [
            _finding(scaffold["review"].id, fingerprint=fingerprint),
            _finding(scaffold["review"].id, fingerprint=fingerprint),
        ]
    )
    await test_db.commit()

    payload = await recurring_findings(test_db, user.id, _rng())

    assert payload["pagination"]["total"] == 0
    assert payload["items"] == []
    assert payload["excluded"]["verified_findings_considered"] == 1


async def test_recurring_groups_across_reviews_and_reports_latest(test_db):
    user = await _user(test_db, "recurring-group@example.com")
    older = await _scaffold(
        test_db,
        user,
        installation_id=9402,
        full_name="owner/older",
        completed_at=BASE - timedelta(days=5),
    )
    newer = await _scaffold(
        test_db,
        user,
        installation_id=9403,
        full_name="owner/newer",
        completed_at=BASE,
    )
    fingerprint = finding_fingerprint("app/main.py", "BUG", "Off by one")
    test_db.add_all(
        [
            _finding(
                older["review"].id,
                fingerprint=fingerprint,
                severity="LOW",
                file_path="app/main.py",
                title="First sighting",
            ),
            _finding(
                newer["review"].id,
                fingerprint=fingerprint,
                severity="CRITICAL",
                file_path="app/main.py",
                title="Latest sighting",
            ),
        ]
    )
    await test_db.commit()

    payload = await recurring_findings(test_db, user.id, _rng())

    assert payload["pagination"]["total"] == 1
    item = payload["items"][0]
    assert item["fingerprint"] == fingerprint
    assert item["review_count"] == 2
    assert item["repository_count"] == 2
    assert item["max_severity"] == "critical"
    assert item["first_seen"].startswith((BASE - timedelta(days=5)).date().isoformat())
    assert item["last_seen"].startswith(BASE.date().isoformat())
    assert item["latest"]["title"] == "Latest sighting"
    assert item["latest"]["severity"] == "critical"
    assert item["latest"]["repository_full_name"] == "owner/newer"


async def test_recurring_never_groups_rows_without_fingerprint(test_db):
    user = await _user(test_db, "recurring-legacy@example.com")
    first = await _scaffold(test_db, user, installation_id=9404)
    second = await _scaffold(test_db, user, installation_id=9405)
    test_db.add_all(
        [
            _finding(first["review"].id, line_number=10),
            _finding(second["review"].id, line_number=10),
        ]
    )
    await test_db.commit()

    payload = await recurring_findings(test_db, user.id, _rng())

    assert payload["pagination"]["total"] == 0
    assert payload["items"] == []
    assert payload["excluded"]["findings_without_fingerprint"] == 2


async def test_recurring_keeps_pathless_findings_with_a_fingerprint(test_db):
    user = await _user(test_db, "recurring-pathless@example.com")
    first = await _scaffold(test_db, user, installation_id=9406)
    second = await _scaffold(test_db, user, installation_id=9407)
    fingerprint = finding_fingerprint("", "BUG", "No file attached")
    test_db.add_all(
        [
            _finding(
                first["review"].id,
                fingerprint=fingerprint,
                file_path="",
                normalized_path=None,
            ),
            _finding(
                second["review"].id,
                fingerprint=fingerprint,
                file_path="",
                normalized_path=None,
            ),
        ]
    )
    await test_db.commit()

    payload = await recurring_findings(test_db, user.id, _rng())

    assert payload["pagination"]["total"] == 1
    assert payload["items"][0]["latest"]["path"] is None
    assert payload["excluded"]["pathless_findings"] == 2


async def test_recurring_excludes_suggestions(test_db):
    user = await _user(test_db, "recurring-suggestion@example.com")
    first = await _scaffold(test_db, user, installation_id=9408)
    second = await _scaffold(test_db, user, installation_id=9409)
    fingerprint = finding_fingerprint("app/main.py", "IMPROVEMENT", "Extract helper")
    test_db.add_all(
        [
            _finding(
                first["review"].id,
                fingerprint=fingerprint,
                category="IMPROVEMENT",
                severity="LOW",
            ),
            _finding(
                second["review"].id,
                fingerprint=fingerprint,
                category="IMPROVEMENT",
                severity="LOW",
            ),
        ]
    )
    await test_db.commit()

    payload = await recurring_findings(test_db, user.id, _rng())

    assert payload["pagination"]["total"] == 0
    assert payload["excluded"]["verified_findings_considered"] == 0


async def test_recurring_pagination_and_repository_scope(test_db):
    user = await _user(test_db, "recurring-scope@example.com")
    repo_a = await _scaffold(
        test_db, user, installation_id=9410, full_name="owner/a", name="a"
    )
    repo_b = await _scaffold(
        test_db, user, installation_id=9411, full_name="owner/b", name="b"
    )
    a_second = await _extra_review(test_db, repo_a, completed_at=BASE)
    b_second = await _extra_review(test_db, repo_b, completed_at=BASE)
    for index in range(3):
        fingerprint = finding_fingerprint(f"app/f{index}.py", "BUG", f"Problem {index}")
        test_db.add_all(
            [
                _finding(
                    repo_a["review"].id,
                    fingerprint=fingerprint,
                    file_path=f"app/f{index}.py",
                ),
                _finding(
                    a_second.id,
                    fingerprint=fingerprint,
                    file_path=f"app/f{index}.py",
                ),
            ]
        )
    scoped_fingerprint = finding_fingerprint("app/b.py", "SECURITY", "Only in b")
    test_db.add_all(
        [
            _finding(
                repo_b["review"].id,
                fingerprint=scoped_fingerprint,
                file_path="app/b.py",
            ),
            _finding(b_second.id, fingerprint=scoped_fingerprint, file_path="app/b.py"),
        ]
    )
    await test_db.commit()

    all_items = await recurring_findings(test_db, user.id, _rng(), limit=2)
    assert all_items["pagination"]["total"] == 4
    assert all_items["pagination"]["returned"] == 2
    assert all_items["pagination"]["has_more"] is True

    scoped = await recurring_findings(
        test_db, user.id, _rng(), repository_id=repo_b["repo"].id
    )
    assert scoped["pagination"]["total"] == 1
    assert scoped["items"][0]["fingerprint"] == scoped_fingerprint


async def test_recurring_is_scoped_to_the_caller(test_db):
    owner = await _user(test_db, "recurring-owner@example.com")
    other = await _user(test_db, "recurring-other@example.com")
    mine = await _scaffold(test_db, owner, installation_id=9412)
    theirs = await _scaffold(test_db, other, installation_id=9413)
    fingerprint = finding_fingerprint("app/main.py", "BUG", "Off by one")
    test_db.add_all(
        [
            _finding(mine["review"].id, fingerprint=fingerprint),
            _finding(theirs["review"].id, fingerprint=fingerprint),
        ]
    )
    await test_db.commit()

    payload = await recurring_findings(test_db, owner.id, _rng())

    assert payload["pagination"]["total"] == 0


# ---------------------------------------------------------------------------
# Deterministic insights
# ---------------------------------------------------------------------------


async def test_insights_suppressed_when_there_is_no_data(test_db):
    user = await _user(test_db, "insights-empty@example.com")

    payload = await get_analytics_insights(
        start=START, end=END, db=test_db, current_user=user, _=None
    )

    assert payload["insights"] == []
    reasons = {item["id"]: item["reason"] for item in payload["suppressed"]}
    assert reasons["usage.failure_rate"] == "insufficient_data"
    assert reasons["review.findings_trend"] == "range_too_short"
    assert payload["coverage"] == {
        "requests": 0,
        "reviews": 0,
        "findings": 0,
        "recurring_findings": 0,
    }


async def test_insights_do_not_claim_a_failure_rate_on_a_small_sample(test_db):
    user = await _user(test_db, "insights-small@example.com")
    test_db.add_all([_usage(user), _usage(user, status="error"), _usage(user)])
    await test_db.commit()

    payload = await get_analytics_insights(
        start=START, end=END, db=test_db, current_user=user, _=None
    )

    assert "usage.failure_rate" not in {item["id"] for item in payload["insights"]}
    suppressed = {item["id"]: item for item in payload["suppressed"]}
    assert suppressed["usage.failure_rate"]["reason"] == "insufficient_data"
    assert suppressed["usage.failure_rate"]["actual"] == 3


async def test_insights_are_traceable_to_the_returned_aggregates(test_db):
    user = await _user(test_db, "insights-traceable@example.com")
    for offset in range(25):
        test_db.add(
            _usage(
                user,
                status="error" if offset < 5 else "success",
                started_at=BASE - timedelta(days=offset % 5),
            )
        )

    first = await _scaffold(
        test_db, user, installation_id=9420, completed_at=BASE - timedelta(days=2)
    )
    second = await _scaffold(
        test_db, user, installation_id=9421, completed_at=BASE - timedelta(days=1)
    )
    fingerprint = finding_fingerprint("app/main.py", "BUG", "Off by one")
    test_db.add_all(
        [
            _finding(second["review"].id, severity="CRITICAL", category="SECURITY"),
            _finding(second["review"].id, line_number=50, severity="MEDIUM"),
            _finding(
                second["review"].id,
                line_number=80,
                severity="HIGH",
                description="Another issue",
            ),
            _finding(first["review"].id, fingerprint=fingerprint, severity="LOW"),
            _finding(second["review"].id, fingerprint=fingerprint, severity="HIGH"),
            _metric(second["review"].id),
        ]
    )
    await test_db.commit()

    usage = await usage_overview(test_db, user.id, _rng())
    reviews = await review_overview(test_db, user.id, _rng())
    payload = await get_analytics_insights(
        start=START, end=END, db=test_db, current_user=user, _=None
    )

    ids = {item["id"] for item in payload["insights"]}
    assert {
        "usage.failure_rate",
        "usage.provider_concentration",
        "review.critical_findings",
        "review.recurring_findings",
        "review.repository_concentration",
    } <= ids
    suppressed = {item["id"]: item for item in payload["suppressed"]}
    assert suppressed["review.verification_coverage"]["reason"] == "insufficient_data"

    metrics = {item["id"]: item["metric"] for item in payload["insights"]}
    failure = metrics["usage.failure_rate"]
    assert failure["value"] == usage["totals"]["error_rate"]
    assert failure["sample_size"] == usage["totals"]["requests"]
    critical_value = metrics["review.critical_findings"]["value"]
    assert critical_value == reviews["severity"]["critical"]
    assert metrics["review.recurring_findings"]["value"] == 1
    assert payload["coverage"]["requests"] == usage["totals"]["requests"]
    assert payload["coverage"]["findings"] == reviews["totals"]["findings"]

    metric_ids = [item["id"] for item in payload["insights"]]
    assert len(metric_ids) == len(set(metric_ids))
    for item in payload["insights"]:
        assert item["severity"] in {"info", "warning", "critical"}
        assert item["metric"]["name"].startswith(("usage.", "review."))


async def test_insights_never_report_a_trend_from_a_short_range(test_db):
    user = await _user(test_db, "insights-trend@example.com")

    payload = await get_analytics_insights(
        start=START, end=END, db=test_db, current_user=user, _=None
    )

    suppressed = {item["id"]: item for item in payload["suppressed"]}
    assert suppressed["review.findings_trend"]["reason"] == "range_too_short"
    assert "review.findings_trend" not in {
        item["id"] for item in payload["insights"]
    }


# ---------------------------------------------------------------------------
# HTTP contract, validation and gating
# ---------------------------------------------------------------------------


async def test_repository_filters_reject_malformed_and_foreign_ids(test_db):
    user = await _user(test_db, "scope-validation@example.com")
    other = await _user(test_db, "scope-validation-other@example.com")
    theirs = await _scaffold(test_db, other, installation_id=9432)

    with pytest.raises(HTTPException) as malformed:
        await get_review_analytics(
            start=START,
            end=END,
            repository_id="not-a-uuid",
            db=test_db,
            current_user=user,
            _=None,
        )
    assert malformed.value.status_code == 400

    with pytest.raises(HTTPException) as foreign:
        await get_recurring_findings(
            start=START,
            end=END,
            repository_id=str(theirs["repo"].id),
            limit=20,
            offset=0,
            db=test_db,
            current_user=user,
            _=None,
        )
    assert foreign.value.status_code == 404


async def test_http_usage_default_range_contract(client):
    response = client.get("/api/v1/analytics/usage")

    assert response.status_code == 200
    payload = response.json()
    assert payload["range"]["default_applied"] is True
    assert payload["range"]["days"] == 30
    assert len(payload["daily"]) == payload["range"]["days"]
    assert payload["totals"]["requests"] == 0
    assert payload["totals"]["error_rate"] is None
    assert payload["totals"]["avg_latency_ms"] is None
    assert payload["filters"] == {
        "provider": None,
        "model": None,
        "surface": None,
    }


async def test_http_reviews_empty_payload_is_honest(client):
    response = client.get("/api/v1/analytics/reviews")

    assert response.status_code == 200
    payload = response.json()
    assert payload["totals"]["reviews"] == 0
    assert payload["totals"]["findings"] == 0
    assert payload["files"]["items"] == []
    assert payload["verification"]["reviews_measured"] == 0
    assert payload["verification"]["coverage"] is None
    assert payload["verification"]["avg_confidence"] is None


async def test_http_rejects_half_and_inverted_and_oversized_ranges(client):
    half = client.get("/api/v1/analytics/usage", params={"start": START.isoformat()})
    assert half.status_code == 400

    inverted = client.get(
        "/api/v1/analytics/usage",
        params={"start": END.isoformat(), "end": START.isoformat()},
    )
    assert inverted.status_code == 400

    oversized = client.get(
        "/api/v1/analytics/usage",
        params={
            "start": (BASE - timedelta(days=MAX_RANGE_DAYS)).isoformat(),
            "end": BASE.isoformat(),
        },
    )
    assert oversized.status_code == 400


async def test_http_rejects_an_unknown_surface(client):
    response = client.get("/api/v1/analytics/usage", params={"surface": "telepathy"})
    assert response.status_code == 400


async def test_http_recurring_validates_pagination(client):
    zero = client.get("/api/v1/analytics/findings/recurring", params={"limit": 0})
    assert zero.status_code == 422
    assert (
        client.get(
            "/api/v1/analytics/findings/recurring",
            params={"limit": RECURRING_LIMIT_MAX + 1},
        ).status_code
        == 422
    )
    assert (
        client.get(
            "/api/v1/analytics/findings/recurring", params={"offset": -1}
        ).status_code
        == 422
    )


async def test_http_reviews_returns_404_for_a_foreign_repository(client, test_db):
    owner = await _user(test_db, "http-foreign@example.com")
    other = await _user(test_db, "http-foreign-other@example.com")
    theirs = await _scaffold(test_db, other, installation_id=9430)

    response = client.get(
        "/api/v1/analytics/reviews",
        params={"repository_id": str(theirs["repo"].id)},
    )

    assert response.status_code == 404
    assert owner.id != other.id


async def test_http_flags_gate_the_two_dashboards(client, test_db):
    from app.services.platform_settings import platform_settings_service

    await platform_settings_service.set_flag(
        test_db, "usage", status="disabled", message="Usage is paused"
    )
    await test_db.commit()

    blocked = client.get("/api/v1/analytics/usage")
    assert blocked.status_code == 503
    assert blocked.json() == {"code": "feature_disabled", "message": "Usage is paused"}

    await platform_settings_service.set_flag(test_db, "usage", status="enabled")
    await test_db.commit()
    assert client.get("/api/v1/analytics/usage").status_code == 200

    await platform_settings_service.set_flag(
        test_db, "analytics", status="disabled", message="Analytics is paused"
    )
    await test_db.commit()

    blocked_reviews = client.get("/api/v1/analytics/reviews")
    assert blocked_reviews.status_code == 503
    assert blocked_reviews.json()["code"] == "feature_disabled"

    await platform_settings_service.set_flag(test_db, "analytics", status="enabled")
    await test_db.commit()
    assert client.get("/api/v1/analytics/reviews").status_code == 200
    assert client.get("/api/v1/analytics/findings/recurring").status_code == 200
    assert client.get("/api/v1/analytics/insights").status_code == 200


async def test_http_insights_combines_the_two_dashboards(client, test_db, mock_user):
    scaffold = await _scaffold(test_db, mock_user, installation_id=9431)
    test_db.add_all([_usage(mock_user), _usage(mock_user, status="error")])
    test_db.add_all(
        [
            _finding(scaffold["review"].id, severity="CRITICAL"),
            _metric(scaffold["review"].id),
        ]
    )
    await test_db.commit()

    response = client.get(
        "/api/v1/analytics/insights",
        params={"start": START.isoformat(), "end": END.isoformat()},
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["coverage"] == {
        "requests": 2,
        "reviews": 1,
        "findings": 1,
        "recurring_findings": 0,
    }
    assert "review.critical_findings" in {
        item["id"] for item in payload["insights"]
    }
    assert payload["suppressed"]
