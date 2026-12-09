import logging
import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_current_user
from app.core.deps_flags import require_feature
from app.db.session import get_db
from app.models.execution import ReviewExecution
from app.models.github import Installation, PullRequest, Repository
from app.models.local_review import LocalReviewSnapshot
from app.models.review import Review
from app.models.user import User
from app.queue.models import JobStatus
from app.security.error_sanitizer import sanitize_error_message
from app.services.github_service import github_service
from app.services.review_selection import selection_api_fields

logger = logging.getLogger(__name__)

router = APIRouter()


def _fmt_dt(dt: datetime | None) -> str | None:
    if not dt:
        return None
    s = dt.isoformat()
    if dt.tzinfo is None and not s.endswith("Z") and "+" not in s:
        s += "Z"
    return s


async def _ensure_review_access(
    db: AsyncSession, review_id: uuid.UUID, user_id: uuid.UUID
) -> tuple[Review, PullRequest | None, Repository]:
    """Authorize a review and return (review, pull_request, repository).

    GitHub reviews are owned through PR -> repository -> installation. Local
    reviews have no pull request at all and are owned through
    review.repository_id -> repository.owner_id. Both paths resolve to the same
    tuple so callers never have to special-case the source.
    """
    review_result = await db.execute(select(Review).where(Review.id == review_id))
    review = review_result.scalars().first()
    if not review:
        raise HTTPException(status_code=404, detail="Review not found")

    # Source-aware authorization for the zero-sign-in local workspace user:
    # that identity may only ever reach local reviews. A GitHub-backed review
    # is reported as not found even if the underlying installation happened
    # to be owned by the same user row. This is what makes it safe for the
    # GitHub gate middleware to let /reviews through for local sessions.
    from app.services.local_workspace import LOCAL_WORKSPACE_ID

    if user_id == LOCAL_WORKSPACE_ID and review.source != "local":
        raise HTTPException(status_code=404, detail="Review not found")

    if review.source == "local" or review.pr_id is None:
        if review.repository_id is None:
            raise HTTPException(status_code=404, detail="Review not found")
        repo_result = await db.execute(
            select(Repository).where(Repository.id == review.repository_id)
        )
        repo_obj = repo_result.scalars().first()
        if (
            not repo_obj
            or repo_obj.source_kind != "local_fs"
            or repo_obj.owner_id != user_id
        ):
            raise HTTPException(status_code=404, detail="Review not found")
        return review, None, repo_obj

    pr_result = await db.execute(
        select(PullRequest).where(PullRequest.id == review.pr_id)
    )
    pr = pr_result.scalars().first()
    if not pr:
        raise HTTPException(status_code=404, detail="Review not found")

    repo_result = await db.execute(
        select(Repository).where(Repository.id == pr.repo_id)
    )
    repo_obj = repo_result.scalars().first()
    if not repo_obj:
        raise HTTPException(status_code=404, detail="Review not found")

    install_result = await db.execute(
        select(Installation).where(Installation.id == repo_obj.installation_id)
    )
    install_obj = install_result.scalars().first()
    if not install_obj or install_obj.user_id != user_id:
        raise HTTPException(status_code=404, detail="Review not found")
    return review, pr, repo_obj


async def _ensure_review_ownership(
    db: AsyncSession, review: Review, user_id: uuid.UUID
) -> PullRequest:
    """Backwards-compatible wrapper: authorize and return the pull request."""
    _review, pr, _repo = await _ensure_review_access(db, review.id, user_id)
    if pr is None:
        raise HTTPException(status_code=404, detail="Review not found")
    return pr


async def _ensure_review(db: AsyncSession, review: Review, user_id: uuid.UUID) -> tuple[PullRequest | None, Repository]:
    """Authorize any review (GitHub or local) and return (pr, repository)."""
    _review, pr, repo_obj = await _ensure_review_access(db, review.id, user_id)
    return pr, repo_obj


async def _local_review_rows(
    db: AsyncSession, current_user: User, limit: int
) -> list[dict[str, Any]]:
    """List local reviews for the current user's local repositories.

    Local reviews have no pull request. They are returned in the same row
    shape as GitHub reviews so the Reviews experience renders both, with
    source="local" and a null PR number.
    """
    repos_result = await db.execute(
        select(Repository).where(
            Repository.owner_id == current_user.id,
            Repository.source_kind == "local_fs",
            Repository.removed_at.is_(None),
        )
    )
    repos = repos_result.scalars().all()
    if not repos:
        return []
    repo_map = {r.id: r for r in repos}

    reviews_result = await db.execute(
        select(Review)
        .where(
            Review.source == "local",
            Review.repository_id.in_(list(repo_map.keys())),
        )
        .order_by(Review.created_at.desc())
        .limit(limit)
    )
    reviews = reviews_result.scalars().all()
    if not reviews:
        return []
    review_ids = [r.id for r in reviews]

    execs_result = await db.execute(
        select(ReviewExecution)
        .where(ReviewExecution.review_id.in_(review_ids))
        .order_by(ReviewExecution.review_id, ReviewExecution.execution_number.desc())
    )
    execution_map: dict[uuid.UUID, ReviewExecution] = {}
    for ex in execs_result.scalars().all():
        if ex.review_id not in execution_map:
            execution_map[ex.review_id] = ex

    snapshots_result = await db.execute(
        select(LocalReviewSnapshot)
        .where(LocalReviewSnapshot.review_id.in_(review_ids))
        .order_by(LocalReviewSnapshot.created_at.desc())
    )
    snapshot_map: dict[uuid.UUID, LocalReviewSnapshot] = {}
    for snapshot in snapshots_result.scalars().all():
        if snapshot.review_id not in snapshot_map:
            snapshot_map[snapshot.review_id] = snapshot

    rows: list[dict[str, Any]] = []
    for review in reviews:
        repo = repo_map.get(review.repository_id)
        if repo is None:
            continue
        latest_exec = execution_map.get(review.id)
        snapshot = snapshot_map.get(review.id)
        stats = latest_exec.stats.copy() if latest_exec and latest_exec.stats else {}
        if latest_exec:
            if latest_exec.provider:
                stats["provider"] = stats.get("provider") or latest_exec.provider
            if latest_exec.model:
                stats["model"] = stats.get("model") or latest_exec.model
        rows.append(
            {
                "id": str(review.id),
                "status": review.status,
                "source": "local",
                **selection_api_fields(latest_exec),
                "summary": latest_exec.summary if latest_exec else None,
                "stats": stats,
                "started_at": _fmt_dt(review.started_at),
                "completed_at": _fmt_dt(review.completed_at),
                "error_message": (
                    sanitize_error_message(latest_exec.error_message)
                    if latest_exec and latest_exec.error_message
                    else None
                ),
                "created_at": _fmt_dt(review.created_at),
                "github_pr_state": "none",
                "pr_has_active_review": review.status
                in ("queued", "pending", "running"),
                "pull_request": {
                    "id": None,
                    "pr_number": None,
                    "title": f"Local changes in {repo.name}" if snapshot else None,
                    "author": None,
                    "status": None,
                    "head_branch": snapshot.head_ref if snapshot else None,
                    "base_branch": snapshot.base_ref if snapshot else None,
                    "additions": snapshot.additions if snapshot else None,
                    "deletions": snapshot.deletions if snapshot else None,
                    "changed_files": snapshot.changed_files if snapshot else None,
                },
                "repository": {
                    "id": str(repo.id),
                    "name": repo.name,
                    "full_name": repo.full_name,
                    "source_kind": "local_fs",
                },
                "local_changes": (
                    {
                        "base_ref": snapshot.base_ref,
                        "head_ref": snapshot.head_ref,
                        "changed_files": snapshot.changed_files,
                        "additions": snapshot.additions,
                        "deletions": snapshot.deletions,
                        "truncated": snapshot.truncated,
                    }
                    if snapshot
                    else None
                ),
            }
        )
    return rows


@router.get("", response_model=list[dict[str, Any]])
async def list_reviews(
    limit: int = 20,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _: None = Depends(require_feature("reviews")),
):
    """Return all reviews across all repos linked to the current user."""
    # The zero-sign-in local workspace identity is source-scoped: it lists its
    # own Local Reviews and never a GitHub review, even if a stale installation
    # row happened to point at the same user. This mirrors
    # _ensure_review_access, which refuses GitHub reviews to the same identity.
    from app.services.local_workspace import LOCAL_WORKSPACE_ID

    if current_user.id == LOCAL_WORKSPACE_ID:
        return await _local_review_rows(db, current_user, limit)

    installations_result = await db.execute(
        select(Installation).where(Installation.user_id == current_user.id)
    )
    installations = installations_result.scalars().all()
    installation_ids = [i.id for i in installations]

    if not installation_ids:
        return await _local_review_rows(db, current_user, limit)

    repos_result = await db.execute(
        select(Repository).where(
            Repository.installation_id.in_(installation_ids),
            Repository.removed_at.is_(None),
        )
    )
    repos = repos_result.scalars().all()
    repo_ids = [r.id for r in repos]

    if not repo_ids:
        return await _local_review_rows(db, current_user, limit)

    prs_result = await db.execute(
        select(PullRequest).where(PullRequest.repo_id.in_(repo_ids))
    )
    prs = prs_result.scalars().all()
    pr_id_map = {pr.id: pr for pr in prs}

    if not pr_id_map:
        return await _local_review_rows(db, current_user, limit)

    reviews_result = await db.execute(
        select(Review)
        .where(Review.pr_id.in_(list(pr_id_map.keys())))
        .order_by(Review.created_at.desc())
        .limit(limit)
    )
    reviews = reviews_result.scalars().all()

    # Batch fetch the latest execution for each review to populate stats (for badges) and error messages
    execution_map = {}
    if reviews:
        review_ids = [r.id for r in reviews]
        execs_result = await db.execute(
            select(ReviewExecution)
            .where(ReviewExecution.review_id.in_(review_ids))
            .order_by(ReviewExecution.review_id, ReviewExecution.execution_number.desc())
        )
        for ex in execs_result.scalars().all():
            if ex.review_id not in execution_map:
                execution_map[ex.review_id] = ex

    # Build a map of (repo.full_name, pr.pr_number, installation_id) for GitHub batch lookup
    pr_github_lookup: dict[str, dict[str, Any]] = {}
    repo_map = {r.id: r for r in repos}
    install_map = {inst.id: inst for inst in installations}

    for review in reviews:
        pr = pr_id_map.get(review.pr_id)
        if not pr:
            continue
        repo = repo_map.get(pr.repo_id)
        if not repo:
            continue
        install = install_map.get(repo.installation_id)
        if not install:
            continue
        key = f"{repo.full_name}#{pr.pr_number}"
        if key not in pr_github_lookup:
            pr_github_lookup[key] = {
                "repo_full_name": repo.full_name,
                "pr_number": pr.pr_number,
                "installation_id": install.installation_id,
            }

    # Batch fetch PR states from GitHub (with 60s cache)
    pr_github_results: dict[str, dict[str, Any]] = {}
    if pr_github_lookup:
        tasks = {
            key: github_service.get_pull_request(
                info["repo_full_name"], info["pr_number"], info["installation_id"]
            )
            for key, info in pr_github_lookup.items()
        }
        for key, coro in tasks.items():
            try:
                pr_github_results[key] = await coro
            except Exception:
                pr_github_results[key] = {"state": "unknown"}

    # Check which PRs have active reviews (queued/running).
    # Only the NEWEST non-terminal review per PR counts — superseded or
    # orphaned reviews never hold the active-review lock.
    active_pr_ids: set[uuid.UUID] = set()
    active_result = await db.execute(
        select(Review)
        .where(
            Review.pr_id.in_(list(pr_id_map.keys())),
            Review.status.in_(["queued", "pending", "running"]),
        )
        .order_by(Review.created_at.desc())
    )
    for rv in active_result.scalars().all():
        if rv.pr_id not in active_pr_ids:
            active_pr_ids.add(rv.pr_id)

    result = []
    for review in reviews:
        pr = pr_id_map.get(review.pr_id)
        if not pr:
            continue
        repo = repo_map.get(pr.repo_id, {})
        install = (
            install_map.get(repo.installation_id)
            if hasattr(repo, "installation_id")
            else None
        )
        gh_key = f"{getattr(repo, 'full_name', '')}#{pr.pr_number}" if repo else ""
        gh_state = (
            pr_github_results.get(gh_key, {}).get("state", "unknown")
            if gh_key
            else "unknown"
        )

        latest_exec = execution_map.get(review.id)

        stats = latest_exec.stats.copy() if latest_exec and latest_exec.stats else {}
        if latest_exec:
            if latest_exec.provider:
                stats["provider"] = stats.get("provider") or latest_exec.provider
            if latest_exec.model:
                stats["model"] = stats.get("model") or latest_exec.model

        result.append(
            {
                "id": str(review.id),
                "status": review.status,
                "source": review.source,
                **selection_api_fields(latest_exec),
                "summary": latest_exec.summary if latest_exec else None,
                "stats": stats,
                "started_at": _fmt_dt(review.started_at),
                "completed_at": _fmt_dt(review.completed_at),
                "error_message": (
                    sanitize_error_message(latest_exec.error_message)
                    if latest_exec and latest_exec.error_message
                    else None
                ),
                "created_at": _fmt_dt(review.created_at),
                "github_pr_state": gh_state,
                "pr_has_active_review": review.pr_id in active_pr_ids,
                "pull_request": {
                    "id": str(pr.id),
                    "pr_number": pr.pr_number,
                    "title": pr.title,
                    "author": pr.author,
                    "status": pr.status,
                    "head_branch": pr.head_branch,
                    "base_branch": pr.base_branch,
                    "additions": pr.additions,
                    "deletions": pr.deletions,
                    "changed_files": pr.changed_files,
                },
                "repository": {
                    "id": str(pr.repo_id),
                    "name": getattr(repo, "name", "") if hasattr(repo, "name") else "",
                    "full_name": (
                        getattr(repo, "full_name", "")
                        if hasattr(repo, "full_name")
                        else ""
                    ),
                },
            }
        )

    result.extend(await _local_review_rows(db, current_user, limit))
    result.sort(key=lambda row: row.get("created_at") or "", reverse=True)
    return result[:limit]


@router.get("/{review_id}", response_model=dict[str, Any])
async def get_review(
    review_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _: None = Depends(require_feature("reviews")),
):
    """Get a single review detail by ID."""
    try:
        rid = uuid.UUID(review_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid review ID")

    review, pr, repo = await _ensure_review_access(db, rid, current_user.id)

    repo_info = {}
    installation_id = None
    if repo is not None:
        repo_info = {"id": str(repo.id), "name": repo.name, "full_name": repo.full_name}
        installation_id = repo.installation_id
        if getattr(repo, "source_kind", None) == "local_fs":
            repo_info["source_kind"] = "local_fs"

    local_changes = None
    if review.source == "local":
        from app.services.local_review_service import local_review_service

        local_changes = await local_review_service.changes_for_review(db, review)

    # Check if another review for this PR is already active.
    # Only the NEWEST non-terminal review per PR holds the lock — superseded
    # or orphaned reviews never block (Issue 5: lock exists only while active).
    pr_has_active = False
    if pr:
        other_active = await db.execute(
            select(Review)
            .where(
                Review.pr_id == pr.id,
                Review.status.in_(["queued", "pending", "running"]),
            )
            .order_by(Review.created_at.desc())
            .limit(1)
        )
        latest_active = other_active.scalars().first()
        if latest_active and latest_active.id != rid:
            pr_has_active = True
    elif review.source == "local" and review.repository_id is not None:
        other_local = await db.execute(
            select(Review.id)
            .where(
                Review.source == "local",
                Review.repository_id == review.repository_id,
                Review.status.in_(["queued", "pending", "running"]),
                Review.id != rid,
            )
            .limit(1)
        )
        pr_has_active = other_local.scalars().first() is not None

    # Latest execution for this PR (the most recent review, regardless of status)
    latest_review_id = None
    if pr:
        latest_res = await db.execute(
            select(Review.id)
            .where(Review.pr_id == pr.id)
            .order_by(Review.created_at.desc())
            .limit(1)
        )
        latest_review_id = latest_res.scalars().first()
        latest_review_id = str(latest_review_id) if latest_review_id else None

    # Real-time GitHub PR state
    gh_state = "unknown"
    if pr and repo_info.get("full_name") and installation_id:
        try:
            from app.services.github_service import github_service

            gh_result = await github_service.get_pull_request(
                repo_info["full_name"], pr.pr_number, installation_id
            )
            gh_state = gh_result.get("state", "unknown")
        except Exception:
            gh_state = "unknown"

    from app.services.review_execution_service import (
        get_latest_completed_execution,
        get_latest_execution,
    )
    current_execution = await get_latest_execution(db, review.id)
    last_completed = await get_latest_completed_execution(db, review.id)

    # Use the completed execution's data for display if the current one is still running, queued, failed, or cancelled
    use_last_completed = current_execution and current_execution.status in ("queued", "running", "pending", "failed", "cancelled") and last_completed
    display_execution = last_completed if use_last_completed else current_execution

    stats = display_execution.stats.copy() if display_execution and display_execution.stats else {}
    if display_execution:
        if display_execution.provider:
            stats["provider"] = stats.get("provider") or display_execution.provider
        if display_execution.model:
            stats["model"] = stats.get("model") or display_execution.model

    return {
        "id": str(review.id),
        "status": review.status,
        "source": review.source,
        "local_changes": local_changes,
        **selection_api_fields(current_execution),
        "summary": display_execution.summary if display_execution else None,
        "stats": stats,
        "started_at": _fmt_dt(review.started_at),
        "completed_at": _fmt_dt(review.completed_at),
        "error_message": (
            sanitize_error_message(current_execution.error_message)
            if current_execution and current_execution.error_message
            else None
        ),
        "created_at": _fmt_dt(review.created_at),
        "github_pr_state": gh_state,
        "pr_has_active_review": pr_has_active,
        "latest_review_id": latest_review_id,
        "pull_request": (
            {
                "id": str(pr.id) if pr else None,
                "pr_number": pr.pr_number if pr else None,
                "title": pr.title if pr else None,
                "author": pr.author if pr else None,
                "status": pr.status if pr else None,
                "head_branch": pr.head_branch if pr else None,
                "base_branch": pr.base_branch if pr else None,
                "additions": pr.additions if pr else None,
                "deletions": pr.deletions if pr else None,
                "changed_files": pr.changed_files if pr else None,
            }
            if pr
            else None
        ),
        "repository": repo_info,
        "current_execution": (
            {
                "id": str(current_execution.id),
                "execution_number": current_execution.execution_number,
                "status": current_execution.status,
                "provider": current_execution.provider,
                "model": current_execution.model,
                **selection_api_fields(current_execution),
                "summary": current_execution.summary,
                "stats": current_execution.stats or {},
                "error_message": sanitize_error_message(
                    current_execution.error_message
                ),
                "duration_ms": current_execution.duration_ms,
                "started_at": _fmt_dt(current_execution.started_at),
                "completed_at": _fmt_dt(current_execution.completed_at),
            }
            if current_execution
            else None
        ),
        "last_completed_execution": (
            {
                "id": str(last_completed.id),
                "execution_number": last_completed.execution_number,
                "status": last_completed.status,
                "provider": last_completed.provider,
                "model": last_completed.model,
                **selection_api_fields(last_completed),
                "summary": last_completed.summary,
                "stats": last_completed.stats or {},
                "duration_ms": last_completed.duration_ms,
                "started_at": _fmt_dt(last_completed.started_at),
                "completed_at": _fmt_dt(last_completed.completed_at),
            }
            if last_completed
            else None
        ),
    }


@router.post("/{review_id}/cancel", response_model=dict[str, Any])
async def cancel_review(
    review_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Cancel an ongoing review and immediately close the GitHub check run."""
    try:
        rid = uuid.UUID(review_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid review ID")

    review, pr, repo_owner = await _ensure_review_access(
        db, rid, current_user.id
    )

    if review.status not in ["pending", "running", "queued"]:
        return {"status": "success", "message": "Review already in terminal state"}

    # 1. Atomically mark the Review as cancelled. The status predicate
    # prevents a stale read from cancelling a review that has already reached
    # a terminal state in another transaction.
    cancel_result = await db.execute(
        update(Review)
        .where(
            Review.id == rid,
            Review.status.in_(["pending", "running", "queued"]),
        )
        .values(status="cancelled")
    )
    if cancel_result.rowcount == 0:
        return {"status": "success", "message": "Review already in terminal state"}
    from app.services.review_execution_service import mark_execution_final

    await mark_execution_final(db, rid, "cancelled", error_message="Cancelled by user")

    if pr:
        # 2a. Cancel the background job for THIS review.
        # Lifecycle jobs embed the review ID in delivery_id ("{action}-{review_id}").
        # Fall back to repo+PR match for webhook jobs (delivery GUID has no review link).
        from app.queue.models import ReviewJob

        job_cancel = await db.execute(
            update(ReviewJob)
            .where(
                ReviewJob.repo_id == pr.repo_id,
                ReviewJob.pr_number == pr.pr_number,
                ReviewJob.status.in_([JobStatus.QUEUED, JobStatus.RUNNING]),
                ReviewJob.delivery_id.like(f"%-{rid}"),
            )
            .values(status=JobStatus.CANCELLED)
        )
        if job_cancel.rowcount == 0:
            await db.execute(
                update(ReviewJob)
                .where(
                    ReviewJob.repo_id == pr.repo_id,
                    ReviewJob.pr_number == pr.pr_number,
                    ReviewJob.status.in_([JobStatus.QUEUED, JobStatus.RUNNING]),
                )
                .values(status=JobStatus.CANCELLED)
            )

        # 2b. Tell GitHub to close the check run as "cancelled"
        check_run_id = review.github_check_run_id
        if check_run_id:
            try:
                repo_result = await db.execute(
                    select(Repository).where(Repository.id == pr.repo_id)
                )
                repo = repo_result.scalars().first()

                if repo:
                    install_result = await db.execute(
                        select(Installation).where(
                            Installation.id == repo.installation_id
                        )
                    )
                    installation = install_result.scalars().first()

                    if installation:
                        from app.github.client import GitHubClient

                        owner, repo_name = repo.full_name.split("/", 1)
                        try:
                            await GitHubClient().update_check_run(
                                installation_id=installation.installation_id,
                                owner=owner,
                                repo=repo_name,
                                check_run_id=check_run_id,
                                status="completed",
                                output={
                                    "title": "Revora Review Cancelled",
                                    "summary": "The review was cancelled by the user.",
                                    "conclusion": "cancelled",
                                },
                            )
                            logger.info(
                                f"Closed GitHub check run {check_run_id} as cancelled for review {review_id}"
                            )
                        except Exception as e:
                            logger.warning(
                                f"Failed to close GitHub check run on cancel: {e}"
                            )
            except Exception as e:
                logger.error(f"Unexpected error in cancel_review DB lookup: {e}")
    else:
        # Local review: cancel only the exact job for this review's latest
        # execution (delivery_id is "local-{execution_id}"). A repository-wide
        # prefix match must never cancel another review's job.
        from app.queue.models import ReviewJob

        latest_exec_result = await db.execute(
            select(ReviewExecution.id)
            .where(ReviewExecution.review_id == rid)
            .order_by(ReviewExecution.execution_number.desc())
            .limit(1)
        )
        latest_execution_id = latest_exec_result.scalars().first()
        if latest_execution_id is not None:
            await db.execute(
                update(ReviewJob)
                .where(
                    ReviewJob.repo_id == repo_owner.id,
                    ReviewJob.status.in_([JobStatus.QUEUED, JobStatus.RUNNING]),
                    ReviewJob.delivery_id == f"local-{latest_execution_id}",
                )
                .values(status=JobStatus.CANCELLED)
            )

    await db.commit()

    return {"status": "success", "message": "Review cancelled"}
