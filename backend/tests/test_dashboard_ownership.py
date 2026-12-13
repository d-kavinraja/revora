"""Dashboard ownership must agree with the repository list.

The repository endpoint resolves ownership as
``Repository.owner_id == user.id OR Repository.installation_id IN (user's
installations)``. The dashboard used the installation half only, so a local-first
account — which owns repositories directly and has no installation at all — saw
every counter as a confident zero while ``GET /repositories`` listed its work.

These tests use the in-memory SQLite fixture from ``conftest.py``; nothing
touches a real database.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.endpoints.dashboard import get_dashboard_stats
from app.models.github import Installation, PullRequest, Repository
from app.models.review import Review
from app.models.user import User
from app.models.verification import VerificationResultModel


async def _user(db: AsyncSession, email: str) -> User:
    user = User(id=uuid.uuid4(), name="Ownership", email=email, role="user", is_verified=True)
    db.add(user)
    await db.commit()
    await db.refresh(user)
    return user


async def _local_repo(db: AsyncSession, user: User, name: str, *, removed: bool = False) -> Repository:
    repo = Repository(
        id=uuid.uuid4(),
        owner_id=user.id,
        name=name,
        full_name=f"local/{name}",
        source_kind="local_fs",
        reviews_enabled=True,
        removed_at=datetime.now(UTC) if removed else None,
    )
    db.add(repo)
    await db.commit()
    await db.refresh(repo)
    return repo


async def _review(
    db: AsyncSession,
    *,
    repository_id: uuid.UUID | None,
    pr_id: uuid.UUID | None,
    status: str = "completed",
) -> Review:
    review = Review(
        id=uuid.uuid4(),
        repository_id=repository_id,
        pr_id=pr_id,
        source="local" if repository_id else "github",
        status=status,
    )
    db.add(review)
    await db.commit()
    await db.refresh(review)
    return review


async def _finding(db: AsyncSession, review_id: uuid.UUID, severity: str = "high") -> None:
    db.add(
        VerificationResultModel(
            id=uuid.uuid4(),
            review_id=review_id,
            finding_id=uuid.uuid4().hex[:12],
            file_path="app/main.py",
            line_number=10,
            category="BUG",
            severity=severity,
            description=f"{severity} issue",
            is_verified=True,
        )
    )
    await db.commit()


async def test_local_only_user_sees_its_own_counts(test_db):
    """No installation, but the repositories are owned directly."""
    user = await _user(test_db, "local-only@example.com")
    repo = await _local_repo(test_db, user, "checkout")
    review = await _review(test_db, repository_id=repo.id, pr_id=None)
    await _review(test_db, repository_id=repo.id, pr_id=None, status="failed")
    await _finding(test_db, review.id, "critical")

    stats = await get_dashboard_stats(db=test_db, current_user=user)

    assert stats["connected_repos"] == 1
    assert stats["total_completed_reviews"] == 1
    assert stats["total_failed_reviews"] == 1
    assert stats["total_issues_caught"] == 1
    assert stats["critical_count"] == 1


async def test_legacy_review_without_repository_id_is_still_counted(test_db):
    """Rows written before ``repository_id`` existed belong to their pull request."""
    user = await _user(test_db, "legacy@example.com")
    installation = Installation(
        id=uuid.uuid4(),
        installation_id=42,
        account_id=1042,
        account_login="owner",
        account_type="User",
        user_id=user.id,
        repository_selection="all",
        permissions={},
        events={},
        permissions_ok=True,
    )
    test_db.add(installation)
    await test_db.commit()

    repo = Repository(
        id=uuid.uuid4(),
        owner_id=user.id,
        installation_id=installation.id,
        name="legacy-repo",
        full_name="owner/legacy-repo",
        source_kind="github",
        reviews_enabled=True,
    )
    test_db.add(repo)
    await test_db.commit()
    await test_db.refresh(repo)

    pr = PullRequest(
        id=uuid.uuid4(),
        repo_id=repo.id,
        pr_number=7,
        title="Legacy PR",
        author="someone",
        head_sha="a" * 40,
        base_branch="main",
        head_branch="feature",
        status="open",
        additions=1,
        deletions=0,
        changed_files=1,
        github_created_at=datetime.now(UTC),
    )
    test_db.add(pr)
    await test_db.commit()

    # The legacy shape: pr_id set, repository_id NULL.
    legacy = await _review(test_db, repository_id=None, pr_id=pr.id)
    await _finding(test_db, legacy.id, "high")
    # A modern row on the same repo.
    await _review(test_db, repository_id=repo.id, pr_id=None)

    stats = await get_dashboard_stats(db=test_db, current_user=user)

    assert stats["connected_repos"] == 1
    assert stats["total_prs_reviewed"] == 1
    assert stats["total_completed_reviews"] == 2
    assert stats["total_issues_caught"] == 1


async def test_another_users_data_is_never_counted(test_db):
    owner = await _user(test_db, "owner@example.com")
    other = await _user(test_db, "other@example.com")
    repo = await _local_repo(test_db, owner, "owned")
    review = await _review(test_db, repository_id=repo.id, pr_id=None)
    await _finding(test_db, review.id)

    stats = await get_dashboard_stats(db=test_db, current_user=other)

    assert stats["connected_repos"] == 0
    assert stats["total_completed_reviews"] == 0
    assert stats["total_issues_caught"] == 0
    # An empty account is a real empty result, not an unavailable one.
    assert stats["issues_caught_available"] is True


async def test_removed_repository_keeps_history_but_is_not_connected(test_db):
    user = await _user(test_db, "removed@example.com")
    repo = await _local_repo(test_db, user, "gone", removed=True)
    review = await _review(test_db, repository_id=repo.id, pr_id=None)
    await _finding(test_db, review.id, "medium")

    stats = await get_dashboard_stats(db=test_db, current_user=user)

    assert stats["connected_repos"] == 0
    assert stats["total_completed_reviews"] == 0
    # Findings are historical: removing the repository must not erase them.
    assert stats["total_issues_caught"] == 1
    assert stats["medium_count"] == 1


async def test_empty_account_reports_zero_not_unknown(test_db):
    user = await _user(test_db, "empty@example.com")
    stats = await get_dashboard_stats(db=test_db, current_user=user)
    assert stats["connected_repos"] == 0
    assert stats["total_completed_reviews"] == 0
    assert stats["issues_caught_available"] is True
    assert stats["issues_caught_reason"] is None
