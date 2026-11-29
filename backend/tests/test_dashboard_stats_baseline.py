"""Characterization baseline for ``GET /api/v1/dashboard/stats`` (Phase 0).

Locks the behaviour that already ships, so later phases can prove they did
not move these numbers by accident. Every expectation below was read off the
current implementation, not invented: these tests describe what the endpoint
does today, including its known limitations.

Fixtures are disposable (in-memory SQLite via ``test_db``).
"""

import uuid
from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession

import app.models  # noqa: F401  (register tables)
from app.api.v1.endpoints.dashboard import get_dashboard_stats
from app.models.github import Installation, PullRequest, Repository
from app.models.review import Review
from app.models.user import User
from app.models.verification import VerificationResultModel

BASELINE_KEYS = {
    "connected_repos",
    "total_prs_reviewed",
    "total_issues_caught",
    "total_completed_reviews",
    "total_failed_reviews",
    "issues_caught_available",
    "issues_caught_reason",
    "suggestions_count",
    "critical_count",
    "high_count",
    "medium_count",
    "low_count",
    "other_severity_count",
}


async def _user(db: AsyncSession, email: str) -> User:
    user = User(
        id=uuid.uuid4(),
        name="Baseline User",
        email=email,
        role="user",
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
        name="repo",
        full_name="owner/repo",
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
    review = Review(id=uuid.uuid4(), pr_id=pr.id, status="completed")
    db.add(review)
    await db.commit()
    return {"installation": installation, "repo": repo, "pr": pr, "review": review}


def _finding(
    review_id,
    *,
    file_path="app/main.py",
    line_number: int | None = 10,
    category="BUG",
    severity="HIGH",
    is_verified=True,
    description="Something is wrong here",
) -> VerificationResultModel:
    return VerificationResultModel(
        id=uuid.uuid4(),
        review_id=review_id,
        finding_id=str(uuid.uuid4()),
        file_path=file_path,
        line_number=line_number,
        category=category,
        severity=severity,
        title="Finding",
        description=description,
        is_verified=is_verified,
        confidence_score=0.9,
    )


async def test_baseline_response_contract_is_stable(test_db):
    user = await _user(test_db, "baseline-keys@example.com")
    await _scaffold(test_db, user, installation_id=9201)

    stats = await get_dashboard_stats(test_db, user)

    assert set(stats) == BASELINE_KEYS


async def test_baseline_improvement_is_a_suggestion_not_an_issue(test_db):
    user = await _user(test_db, "baseline-improvement@example.com")
    scaffold = await _scaffold(test_db, user, installation_id=9202)
    review_id = scaffold["review"].id

    test_db.add(_finding(review_id, category="BUG", severity="HIGH", line_number=10))
    test_db.add(
        _finding(review_id, category="IMPROVEMENT", severity="LOW", line_number=20)
    )
    await test_db.commit()

    stats = await get_dashboard_stats(test_db, user)

    assert stats["total_issues_caught"] == 1
    assert stats["suggestions_count"] == 1
    assert stats["high_count"] == 1
    assert stats["low_count"] == 0


async def test_baseline_rerun_at_the_same_location_counts_once(test_db):
    user = await _user(test_db, "baseline-rerun@example.com")
    scaffold = await _scaffold(test_db, user, installation_id=9203)
    review_id = scaffold["review"].id

    # Two rows for the same issue: what a re-executed review appends.
    test_db.add(_finding(review_id, line_number=10, severity="HIGH"))
    test_db.add(_finding(review_id, line_number=10, severity="HIGH"))
    await test_db.commit()

    stats = await get_dashboard_stats(test_db, user)

    assert stats["total_issues_caught"] == 1


async def test_baseline_dedup_keeps_the_strongest_severity(test_db):
    user = await _user(test_db, "baseline-strongest@example.com")
    scaffold = await _scaffold(test_db, user, installation_id=9204)
    review_id = scaffold["review"].id

    test_db.add(_finding(review_id, line_number=10, severity="LOW"))
    test_db.add(_finding(review_id, line_number=10, severity="CRITICAL"))
    await test_db.commit()

    stats = await get_dashboard_stats(test_db, user)

    assert stats["total_issues_caught"] == 1
    assert stats["critical_count"] == 1
    assert stats["low_count"] == 0


async def test_baseline_line_drift_is_not_deduplicated(test_db):
    """Documents a known limitation: the same issue on a shifted line counts
    twice today, because the dedup key includes the line number. Phase 1
    introduces a drift-insensitive fingerprint; this test is the proof that
    switching the dashboard over to it would change these numbers."""
    user = await _user(test_db, "baseline-drift@example.com")
    scaffold = await _scaffold(test_db, user, installation_id=9205)
    review_id = scaffold["review"].id

    test_db.add(_finding(review_id, line_number=10))
    test_db.add(_finding(review_id, line_number=20))
    await test_db.commit()

    stats = await get_dashboard_stats(test_db, user)

    assert stats["total_issues_caught"] == 2


async def test_baseline_blank_severity_counts_as_medium(test_db):
    """An empty severity is normalised to medium, not dropped.

    ``verification_results.severity`` is NOT NULL, so a blank string is the
    reachable form of an absent severity (the endpoint still guards NULL,
    which is covered by the shared-helper tests).
    """
    user = await _user(test_db, "baseline-medium@example.com")
    scaffold = await _scaffold(test_db, user, installation_id=9206)
    review_id = scaffold["review"].id

    test_db.add(_finding(review_id, severity=""))
    await test_db.commit()

    stats = await get_dashboard_stats(test_db, user)

    assert stats["total_issues_caught"] == 1
    assert stats["medium_count"] == 1


async def test_baseline_unrecognised_severity_goes_to_other(test_db):
    user = await _user(test_db, "baseline-other@example.com")
    scaffold = await _scaffold(test_db, user, installation_id=9207)
    review_id = scaffold["review"].id

    test_db.add(_finding(review_id, severity="UNKNOWN"))
    await test_db.commit()

    stats = await get_dashboard_stats(test_db, user)

    assert stats["total_issues_caught"] == 1
    assert stats["other_severity_count"] == 1
    assert stats["medium_count"] == 0


async def test_baseline_unverified_findings_are_excluded(test_db):
    user = await _user(test_db, "baseline-unverified@example.com")
    scaffold = await _scaffold(test_db, user, installation_id=9208)
    review_id = scaffold["review"].id

    test_db.add(_finding(review_id, is_verified=False))
    await test_db.commit()

    stats = await get_dashboard_stats(test_db, user)

    assert stats["total_issues_caught"] == 0
    assert stats["issues_caught_available"] is True


async def test_baseline_removed_repository_keeps_its_finding_history(test_db):
    user = await _user(test_db, "baseline-removed@example.com")
    scaffold = await _scaffold(
        test_db, user, installation_id=9209, removed_at=datetime.now(UTC)
    )
    test_db.add(_finding(scaffold["review"].id))
    await test_db.commit()

    stats = await get_dashboard_stats(test_db, user)

    # History is preserved even though the repository is disconnected.
    assert stats["total_issues_caught"] == 1
    assert stats["connected_repos"] == 0


async def test_baseline_no_findings_is_a_genuine_zero(test_db):
    user = await _user(test_db, "baseline-zero@example.com")
    await _scaffold(test_db, user, installation_id=9210)

    stats = await get_dashboard_stats(test_db, user)

    assert stats["issues_caught_available"] is True
    assert stats["issues_caught_reason"] is None
    assert stats["total_issues_caught"] == 0
    assert stats["suggestions_count"] == 0


async def test_baseline_http_serialisation(client, test_db, mock_user):
    scaffold = await _scaffold(test_db, mock_user, installation_id=9211)
    test_db.add(_finding(scaffold["review"].id))
    await test_db.commit()

    response = client.get("/api/v1/dashboard/stats")

    assert response.status_code == 200
    assert set(response.json()) == BASELINE_KEYS
