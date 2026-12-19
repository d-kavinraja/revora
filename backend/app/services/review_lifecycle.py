"""ReviewLifecycleService — review retry, restart, rerun, and cancel operations.

One Review row per pull request lifecycle: rerun/retry/restart REUSE the
existing review row (status/summary updated in place). Each run is tracked
as a ReviewExecution row for history.
"""

import logging
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.github.visibility import repository_privacy_payload
from app.models.audit import AuditLog
from app.models.github import Installation, PullRequest, Repository
from app.models.review import Review
from app.queue.dispatcher import enqueue_lifecycle_job
from app.queue.models import JobStatus, ReviewJob
from app.security.error_sanitizer import sanitize_error_message
from app.services.github_service import github_service
from app.services.installation_lifecycle import (
    CONFIGURATION_ERROR,
    INACCESSIBLE,
    REAUTHORIZATION_REQUIRED,
    SUSPENDED,
    block_reason,
    can_attempt_token,
    github_app_credentials_configured,
    is_app_mismatch,
    missing_github_app_settings,
    refresh_installation_from_github,
)

logger = logging.getLogger(__name__)


# Raised when an action conflicts with another active review on the same PR
# (e.g. rerun attempted while a newer review for the same PR is still running).
class ReviewLifecycleConflict(Exception):
    pass


# ── Action matrix ────────────────────────────────────────────────
# Only these status-action combos are allowed. Active statuses
# (queued/pending/running) expose Cancel ONLY — rerun/retry/restart on an
# active review would permit duplicate executions for the same PR.
_ALLOWED_ACTIONS = {
    "rerun": ("completed",),
    "retry": ("failed", "timed_out"),
    "restart": ("stopped", "cancelled"),
    "cancel": ("queued", "pending", "running"),
}


class ReviewLifecycleService:
    """Manages review lifecycle actions."""

    @staticmethod
    def _installation_block_message(installation: Installation, action: str) -> str:
        """Actionable reason a rerun/retry/restart cannot proceed right now.

        The persisted ``lifecycle_status`` alone collapsed missing credentials,
        an invalid private key, an App mismatch, suspension, deletion and
        rate-limit backoff into one opaque ``configuration_error``. Each
        branch below names the concrete cause (variable names only, never
        values) and the fix, so an administrator can act without reading logs.
        """
        reason = block_reason(installation)
        status = installation.lifecycle_status
        admin_hint = (
            "Ask a Revora administrator to check Admin Portal → Environment → "
            "GitHub App configuration."
        )
        if reason == SUSPENDED:
            return (
                "GitHub App installation is suspended; "
                f"cannot {action} a review until the installation owner "
                f"unsuspends it. {admin_hint}"
            )
        if reason == "app_mismatch" or installation.last_auth_error_category == "app_mismatch":
            return (
                "GitHub App installation belongs to a different GitHub App than "
                "the configured GITHUB_APP_ID; "
                f"cannot {action} a review. An administrator must set "
                "GITHUB_APP_ID to the App that owns this installation (Admin "
                "Portal → Environment → GitHub App), then restart the backend, "
                "or reinstall the correct GitHub App."
            )
        if reason == CONFIGURATION_ERROR:
            missing = missing_github_app_settings()
            if missing:
                return (
                    f"GitHub App is not configured (missing: {', '.join(missing)}); "
                    f"cannot {action} a review. Set the missing setting(s) in "
                    "Admin Portal → Environment → GitHub App configuration and "
                    "restart the backend. GitHub OAuth sign-in is a separate "
                    "integration and is not affected."
                )
            return (
                "GitHub App installation is configuration_error: GitHub "
                "rejected the configured App credentials (check GITHUB_APP_ID "
                f"and GITHUB_APP_PRIVATE_KEY); cannot {action} a review. {admin_hint}"
            )
        if reason == INACCESSIBLE:
            return (
                "GitHub App installation is inaccessible: it was deleted, "
                "uninstalled, or no longer exists on GitHub; "
                f"cannot {action} a review. Reinstall the GitHub App on the "
                f"repository to restore access. {admin_hint}"
            )
        if reason == REAUTHORIZATION_REQUIRED:
            return (
                "GitHub App installation is missing required permissions "
                "(contents: read, pull_requests: write, checks: write); "
                f"cannot {action} a review. Reauthorize the GitHub App "
                f"installation with those permissions. {admin_hint}"
            )
        if reason == "legacy_app_id_unverified":
            return (
                "GitHub App installation has not been verified against the "
                f"configured GITHUB_APP_ID yet; cannot {action} a review. "
                f"{admin_hint} Retrying re-verifies the installation."
            )
        if reason == "backoff":
            retry_hint = (
                f" Retry after {installation.retry_after.isoformat()}."
                if installation.retry_after is not None
                else ""
            )
            return (
                "GitHub App installation is temporarily unavailable "
                f"(backing off after an auth failure); cannot {action} a "
                f"review yet.{retry_hint} {admin_hint}"
            )
        return (
            f"GitHub App installation is {status}; "
            f"cannot {action} a review until it is accessible again. {admin_hint}"
        )

    @staticmethod
    def _ensure_review_target_usable(
        repo: Repository, installation: Installation, action: str
    ) -> None:
        """Reject execution paths for removed repos or revoked installations.

        Every lifecycle action (rerun/retry/restart) revalidates state so a
        cached token or stale UI state can never revive a review for a
        repository that was uninstalled in the meantime.
        """
        if repo.removed_at is not None:
            raise ValueError(
                "Repository was removed from Revora. Re-add it by installing "
                f"the GitHub App before attempting to {action} a review."
            )
        if not can_attempt_token(installation):
            raise ValueError(
                ReviewLifecycleService._installation_block_message(installation, action)
            )

    @classmethod
    async def _ensure_review_target_usable_after_recheck(
        cls,
        db: AsyncSession,
        repo: Repository,
        installation: Installation,
        action: str,
    ) -> None:
        """Sync gate, preceded by one bounded metadata recheck when stale.

        Persisted lifecycle status can be stale: an administrator may have
        fixed GITHUB_APP_ID / GITHUB_APP_PRIVATE_KEY (and restarted) since the
        failure was recorded, or a legacy row may never have had its app_id
        learned. Blocking forever on that cached verdict — with no recheck on
        the rerun path and the sync pass unable to probe app-mismatch rows —
        was the permanent ``configuration_error`` trap. An explicit user
        rerun is a deliberate retry, so probe once here when credentials are
        configured and the block is not a proven App mismatch or an active
        rate-limit backoff. The probe outcome is persisted either way.
        """
        if repo.removed_at is not None or can_attempt_token(installation):
            cls._ensure_review_target_usable(repo, installation, action)
            return
        if (
            github_app_credentials_configured()
            and not is_app_mismatch(installation)
            and not (
                installation.last_auth_error_category == "rate_limited"
                and installation.retry_after is not None
                and block_reason(installation) == "backoff"
            )
        ):
            try:
                await refresh_installation_from_github(installation)
                db.add(installation)
                await db.commit()
            except Exception as exc:  # never mask the precise gate message
                logger.warning(f"Installation recheck failed before {action}: {exc}")
                try:
                    await db.rollback()
                except Exception:
                    pass
        cls._ensure_review_target_usable(repo, installation, action)

    async def _validate_and_get_pr_data(
        self,
        db: AsyncSession,
        review: Review,
        action: str,
        skip_github: bool = False,
        skip_installation_gate: bool = False,
    ) -> tuple[PullRequest, Repository, Installation]:
        """Validate action against the matrix, fetch PR/repo/installation,
        optionally check real-time PR state from GitHub, and return
        (pr, repo, installation).

        Raises ValueError on any validation failure.
        """
        # Action matrix check
        allowed_statuses = _ALLOWED_ACTIONS.get(action, ())
        if review.status not in allowed_statuses:
            raise ValueError(
                f"Cannot {action} a review with status '{review.status}'. "
                f"Allowed statuses: {'/'.join(allowed_statuses)}"
            )

        # Fetch PR
        pr_result = await db.execute(
            select(PullRequest).where(PullRequest.id == review.pr_id)
        )
        pr = pr_result.scalars().first()
        if not pr:
            raise ValueError("Pull request not found for this review.")

        # Per-PR active-review guard: never allow a second execution for a PR
        # that already has an active review. The caller holds the PR row lock,
        # so this check is race-safe against concurrent lifecycle actions.
        if action != "cancel":
            other_active = await db.execute(
                select(Review.id)
                .where(
                    Review.pr_id == review.pr_id,
                    Review.id != review.id,
                    Review.status.in_(["queued", "pending", "running"]),
                )
                .limit(1)
            )
            if other_active.scalars().first() is not None:
                raise ReviewLifecycleConflict(
                    f"Cannot {action} this review while another review for pull request "
                    f"#{pr.pr_number} is still in progress. Wait for it to finish first."
                )

        # Fetch repo
        repo_result = await db.execute(
            select(Repository).where(Repository.id == pr.repo_id)
        )
        repo = repo_result.scalars().first()
        if not repo:
            raise ValueError("Repository not found.")

        # Fetch installation
        inst_result = await db.execute(
            select(Installation).where(Installation.id == repo.installation_id)
        )
        installation = inst_result.scalars().first()
        if not installation:
            raise ValueError("GitHub App installation not found.")

        if action != "cancel":
            if skip_installation_gate:
                # Snapshot rerun: the verified stored diff replaces live
                # GitHub access, but a removed repository stays blocked —
                # uninstalling the App is a deliberate revocation of the repo,
                # not a stale auth verdict.
                if repo.removed_at is not None:
                    self._ensure_review_target_usable(repo, installation, action)
            else:
                await self._ensure_review_target_usable_after_recheck(
                    db, repo, installation, action
                )

        # Real-time PR state check from GitHub
        if action != "cancel" and not skip_github:
            gh_pr = await github_service.get_pull_request(
                repo.full_name, pr.pr_number, installation.installation_id
            )
            gh_state = gh_pr.get("state", "unknown")
            if gh_state == "unknown":
                logger.warning(
                    f"GitHub PR state is unknown for {repo.full_name}#{pr.pr_number} "
                    f"(installation {installation.installation_id}) — allowing {action} anyway"
                )
            elif gh_state != "open":
                raise ValueError(
                    f"Cannot {action} review on a {gh_state} pull request. "
                    "Lifecycle actions are only allowed on open pull requests."
                )

        return pr, repo, installation

    async def cancel_review(
        self,
        db: AsyncSession,
        review_id: UUID,
        user_id: UUID,
        ip_address: str | None = None,
        user_agent: str | None = None,
    ) -> dict[str, Any]:
        """Cancel a queued or running review."""
        review_result = await db.execute(select(Review).where(Review.id == review_id))
        review = review_result.scalars().first()
        if not review:
            raise ValueError("Review not found.")

        if review.status not in _ALLOWED_ACTIONS["cancel"]:
            return {
                "status": "success",
                "message": f"Review already in terminal state: {review.status}",
            }

        old_status = review.status
        await db.execute(
            __import__("sqlalchemy")
            .update(Review)
            .where(Review.id == review_id)
            .values(status="cancelled")
        )
        from app.services.review_execution_service import mark_execution_final

        await mark_execution_final(
            db, review_id, "cancelled", error_message="Cancelled by user"
        )

        pr_result = await db.execute(
            select(PullRequest).where(PullRequest.id == review.pr_id)
        )
        pr = pr_result.scalars().first()

        if pr:
            # Cancel the job for THIS review.
            # Lifecycle jobs embed the review ID in delivery_id ("{action}-{review_id}").
            # Fall back to repo+PR match for webhook jobs (delivery GUID has no review link).
            job_cancel = await db.execute(
                __import__("sqlalchemy")
                .update(ReviewJob)
                .where(
                    ReviewJob.repo_id == pr.repo_id,
                    ReviewJob.pr_number == pr.pr_number,
                    ReviewJob.status.in_([JobStatus.QUEUED, JobStatus.RUNNING]),
                    ReviewJob.delivery_id.like(f"%-{review_id}"),
                )
                .values(status=JobStatus.CANCELLED)
            )
            if job_cancel.rowcount == 0:
                await db.execute(
                    __import__("sqlalchemy")
                    .update(ReviewJob)
                    .where(
                        ReviewJob.repo_id == pr.repo_id,
                        ReviewJob.pr_number == pr.pr_number,
                        ReviewJob.status.in_([JobStatus.QUEUED, JobStatus.RUNNING]),
                    )
                    .values(status=JobStatus.CANCELLED)
                )

            check_run_id = review.github_check_run_id
            if check_run_id:
                try:
                    repo_result = await db.execute(
                        select(Repository).where(Repository.id == pr.repo_id)
                    )
                    repo = repo_result.scalars().first()
                    if repo:
                        inst_result = await db.execute(
                            select(Installation).where(
                                Installation.id == repo.installation_id
                            )
                        )
                        installation = inst_result.scalars().first()
                        if (
                            installation
                            and can_attempt_token(installation)
                            and repo.removed_at is None
                        ):
                            from app.github.client import GitHubClient

                            owner, repo_name = repo.full_name.split("/", 1)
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
                except Exception as e:
                    logger.warning(f"Failed to close GitHub check run on cancel: {e}")

        await db.commit()

        await self._audit(
            db,
            actor_id=str(user_id),
            action="review.cancelled",
            entity_type="review",
            entity_id=str(review_id),
            details={"old_status": old_status},
            ip_address=ip_address,
            user_agent=user_agent,
        )
        await db.commit()

        return {"status": "success", "message": "Review cancelled."}

    async def rerun_completed_review(
        self,
        db: AsyncSession,
        review_id: UUID,
        user_id: UUID,
        ip_address: str | None = None,
        user_agent: str | None = None,
    ) -> dict[str, Any]:
        return await self._lifecycle_action(
            "rerun",
            db,
            review_id,
            user_id,
            ip_address,
            user_agent,
        )

    async def retry_failed_review(
        self,
        db: AsyncSession,
        review_id: UUID,
        user_id: UUID,
        ip_address: str | None = None,
        user_agent: str | None = None,
    ) -> dict[str, Any]:
        return await self._lifecycle_action(
            "retry",
            db,
            review_id,
            user_id,
            ip_address,
            user_agent,
        )

    async def restart_stopped_review(
        self,
        db: AsyncSession,
        review_id: UUID,
        user_id: UUID,
        ip_address: str | None = None,
        user_agent: str | None = None,
    ) -> dict[str, Any]:
        return await self._lifecycle_action(
            "restart",
            db,
            review_id,
            user_id,
            ip_address,
            user_agent,
        )

    async def _lifecycle_action(
        self,
        action: str,
        db: AsyncSession,
        review_id: UUID,
        user_id: UUID,
        ip_address: str | None = None,
        user_agent: str | None = None,
    ) -> dict[str, Any]:
        """Shared implementation for rerun/retry/restart.

        Validates the action, checks real-time PR status, REUSES the existing
        review row (updates it in place), records a ReviewExecution, and
        enqueues a job. Never creates a new Review row.
        """
        review_result = await db.execute(select(Review).where(Review.id == review_id))
        review = review_result.scalars().first()
        if not review:
            raise ValueError("Review not found.")

        # Local review: no pull request, no installation and no GitHub state to
        # validate. rerun/retry/restart all mean "collect the current local
        # changes again and run the same review row", which the local review
        # service owns. This branch must run before any PR lookup.
        if review.source == "local":
            if action == "cancel":
                raise ValueError("Cancel is handled by the review cancel endpoint.")
            from app.models.user import User
            from app.services.local_review_service import (
                LocalReviewError,
                local_review_service,
            )

            user = await db.get(User, user_id)
            if user is None:
                raise ValueError("Review not found.")
            try:
                result = await local_review_service.rerun(
                    db, user, review, ip_address, user_agent
                )
            except LocalReviewError as exc:
                raise ValueError(exc.message) from exc
            return {
                "status": "success",
                "message": f"Review {action} initiated.",
                "new_review_id": result["review_id"],
            }

        # Snapshot rerun (Scenario A): when a prior execution stored its diff
        # for exactly the PR's current head commit, the rerun reviews that
        # verified change set locally and must not depend on live GitHub App
        # access at all. A removed repository is still blocked (in
        # _validate_and_get_pr_data via skip_installation_gate).
        snapshot_execution_id: str | None = None
        snapshot_diff_digest: str | None = None
        use_snapshot = False

        # Pre-check PR state via GitHub BEFORE taking the DB row lock, so the
        # external HTTP call never holds a PostgreSQL transaction/lock open.
        # Skipped entirely on the snapshot path: no live state is consulted,
        # so nothing can silently substitute different commits.
        if action != "cancel":
            pr_pre_result = await db.execute(
                select(PullRequest).where(PullRequest.id == review.pr_id)
            )
            pr_pre = pr_pre_result.scalars().first()
            repo_pre = None
            inst_pre = None
            if pr_pre is not None:
                repo_pre_result = await db.execute(
                    select(Repository).where(Repository.id == pr_pre.repo_id)
                )
                repo_pre = repo_pre_result.scalars().first()
                if repo_pre is not None:
                    inst_pre_result = await db.execute(
                        select(Installation).where(
                            Installation.id == repo_pre.installation_id
                        )
                    )
                    inst_pre = inst_pre_result.scalars().first()
            if (
                pr_pre is not None
                and repo_pre is not None
                and repo_pre.removed_at is None
            ):
                from app.services.review_execution_service import (
                    get_execution_diff_snapshot,
                )

                snapshot = await get_execution_diff_snapshot(
                    db, review.id, pr_pre.head_sha
                )
                if snapshot is not None:
                    snapshot_execution, _plain_diff = snapshot
                    snapshot_execution_id = str(snapshot_execution.id)
                    snapshot_diff_digest = snapshot_execution.diff_digest
                    use_snapshot = True
            if not use_snapshot:
                if repo_pre is not None and inst_pre is not None:
                    await self._ensure_review_target_usable_after_recheck(
                        db, repo_pre, inst_pre, action
                    )
                if pr_pre is not None and repo_pre is not None and inst_pre is not None:
                    gh_pr = await github_service.get_pull_request(
                        repo_pre.full_name, pr_pre.pr_number, inst_pre.installation_id
                    )
                    gh_state = gh_pr.get("state", "unknown")
                    if gh_state not in ("unknown", "open"):
                        raise ValueError(
                            f"Cannot {action} review on a {gh_state} pull request. "
                            "Lifecycle actions are only allowed on open pull requests."
                        )

        # Lock the PR row to serialize concurrent lifecycle actions for the same PR
        pr_lock = await db.execute(
            select(PullRequest).where(PullRequest.id == review.pr_id).with_for_update()
        )
        pr_lock.fetchone()

        pr, repo, installation = await self._validate_and_get_pr_data(
            db, review, action, skip_github=True, skip_installation_gate=use_snapshot
        )

        settings = repo.settings or {}

        # Reuse the SAME review row — never insert another one.
        # (Summary/stats/error content lives on ReviewExecution rows; the last
        # completed execution stays readable, so the frontend keeps showing
        # the previous result while the new run is in flight.)
        review.status = "queued"
        review.started_at = None
        review.completed_at = None
        db.add(review)
        await db.commit()
        await db.refresh(review)

        # Record this run as a new execution on the reused review row.
        # Resolve through the same repository-mapping -> routing fallback
        # resolver used everywhere else; never read only repo settings.
        from app.services.review_execution_service import create_execution
        from app.services.review_selection import (
            merge_configuration_snapshot,
            resolve_selection,
        )

        selection = await resolve_selection(db, str(user_id), repo)
        provider = selection.provider or ""
        model = selection.model or ""
        key_id = selection.api_key_id or ""

        execution = await create_execution(
            db,
            review.id,
            trigger=action,
            commit_sha=pr.head_sha,
            provider=selection.provider,
            model=selection.model,
            configuration_snapshot=merge_configuration_snapshot(settings, selection),
            api_key_id=self._safe_uuid(key_id),
            repository_full_name=repo.full_name,
            base_branch=pr.base_branch,
            head_branch=pr.head_branch,
            pr_number=pr.pr_number,
        )
        await db.commit()

        payload = {
            "installation": {"id": installation.installation_id},
            "repository": {
                "owner": {"login": repo.full_name.split("/")[0]},
                "name": repo.name,
                "full_name": repo.full_name,
                **(repository_privacy_payload(repo.visibility)),
                "id": repo.github_id,
            },
            "pull_request": {
                "number": pr.pr_number,
                "title": pr.title,
                "body": "",
                "head": {"sha": pr.head_sha, "ref": pr.head_branch},
                "base": {"ref": pr.base_branch},
                "user": {"login": pr.author},
                "additions": pr.additions,
                "deletions": pr.deletions,
                "changed_files": pr.changed_files,
            },
            "_lifecycle": {
                "action": action,
                "original_review_id": str(review_id),
                "new_review_id": str(review.id),
                "execution_id": str(execution.id),
                "provider": provider,
                "model": model,
                "api_key_id": key_id,
            },
        }
        if use_snapshot:
            # The worker verifies digest + commit identity before trusting
            # this; anything else falls back to the live GitHub path.
            payload["_snapshot"] = {
                "execution_id": snapshot_execution_id,
                "diff_digest": snapshot_diff_digest,
                "commit_sha": pr.head_sha,
            }

        # Execution context has been merged directly into the ReviewExecution row.
        # Enqueue the background job (separate transaction).
        # delivery_id is unique per execution (the review row is reused across
        # reruns, so a review-based id would be deduped by the queue).
        delivery_id = f"{action}-{execution.id}"
        try:
            await enqueue_lifecycle_job(
                db,
                payload,
                delivery_id,
                repo_id=pr.repo_id,
                pr_number=pr.pr_number,
                head_sha=pr.head_sha,
            )
        except Exception as e:
            logger.error(
                f"Failed to enqueue lifecycle job for review {review.id}: {e}",
                exc_info=True,
            )
            await db.rollback()
            review.status = "failed"
            db.add(review)
            await db.commit()
            from app.services.review_execution_service import (
                mark_execution_final as _mark_final,
            )

            await _mark_final(
                db,
                review.id,
                "failed",
                error_message=sanitize_error_message(
                    f"Failed to enqueue {action} job: {e}"
                ),
            )
            await db.commit()

        await self._audit(
            db,
            actor_id=str(user_id),
            action=f"review.{action}",
            entity_type="review",
            entity_id=str(review.id),
            details={
                "review_id": str(review.id),
                "execution_id": str(execution.id),
                "action": action,
                "provider": provider,
                "model": model,
            },
            ip_address=ip_address,
            user_agent=user_agent,
        )
        await db.commit()

        return {
            "status": "success",
            "message": f"Review {action} initiated.",
            "new_review_id": str(review.id),
        }

    async def get_review_history(
        self,
        db: AsyncSession,
        pr_id: UUID | None,
        current_review_id: UUID,
        *,
        source: str | None = None,
        repository_id: UUID | None = None,
    ) -> dict[str, Any]:
        """Return all review lifecycles for the PR plus the current review's executions.

        ONE Review row per logical PR: reopen/synchronize/rerun/retry/restart
        reuse the same row and append a ReviewExecution. Older rows can still
        exist from before the reuse fix — all of them remain visible here as
        history. Execution history lives in review_executions.

        Local reviews have no PR (``pr_id is None``); they must never be
        scoped by ``pr_id IS NULL``, which would leak every user's local
        reviews. A local review's lifecycle history is exactly its own row
        (reruns append executions to that same row).
        """
        from sqlalchemy.orm import joinedload

        from app.models.execution import ReviewExecution
        from app.services.review_selection import selection_api_fields

        if source == "local" or pr_id is None:
            reviews_stmt = (
                select(Review)
                .options(joinedload(Review.pull_request))
                .where(Review.id == current_review_id)
            )
            if repository_id is not None:
                reviews_stmt = reviews_stmt.where(
                    Review.repository_id == repository_id
                )
            reviews_result = await db.execute(reviews_stmt)
        else:
            reviews_result = await db.execute(
                select(Review)
                .options(joinedload(Review.pull_request))
                .where(Review.pr_id == pr_id)
                .order_by(Review.created_at.desc())
            )
        reviews = reviews_result.scalars().unique().all()

        lifecycles = []
        for r in reviews:
            lifecycles.append(
                {
                    "id": str(r.id),
                    "source": r.source or "github",
                    "repository_id": (
                        str(r.repository_id) if r.repository_id else None
                    ),
                    "status": r.status,
                    "started_at": r.started_at.isoformat() if r.started_at else None,
                    "completed_at": (
                        r.completed_at.isoformat() if r.completed_at else None
                    ),
                    "created_at": r.created_at.isoformat() if r.created_at else None,
                    "github_check_run_id": r.github_check_run_id,
                    "pull_request": {
                        "pr_number": r.pull_request.pr_number if r.pull_request else None,
                        "title": r.pull_request.title if r.pull_request else None,
                    }
                }
            )

        # The execution list is complete and unpaginated (no limit/offset), so
        # its length is the authoritative total number of executions for this
        # review. Clients (the collapsed Review History header) count from it
        # and must not derive a count from the lifecycle rows above.
        exec_result = await db.execute(
            select(ReviewExecution)
            .where(ReviewExecution.review_id == current_review_id)
            .order_by(ReviewExecution.execution_number.asc())
        )
        executions = []
        for e in exec_result.scalars().all():
            executions.append(
                {
                    "id": str(e.id),
                    "execution_number": e.execution_number,
                    "trigger": e.trigger,
                    "status": e.status,
                    "started_at": e.started_at.isoformat() if e.started_at else None,
                    "completed_at": (
                        e.completed_at.isoformat() if e.completed_at else None
                    ),
                    "duration_ms": e.duration_ms,
                    "model": e.model,
                    "provider": e.provider,
                    **selection_api_fields(e),
                    "tokens": e.tokens or {},
                    "summary": e.summary,
                    "stats": e.stats or {},
                    "error_message": e.error_message,
                }
            )

        return {
            "lifecycles": lifecycles,
            "executions": executions,
        }

    async def get_review_timeline(
        self,
        db: AsyncSession,
        review_id: UUID,
    ) -> list[dict[str, Any]]:
        from sqlalchemy import text

        stmt = text(
            """
            SELECT id, stage, status, started_at, completed_at, duration_ms, message, metrics
            FROM review_timelines
            WHERE review_id = :review_id
            ORDER BY COALESCE(started_at, created_at) ASC
        """
        )
        result = await db.execute(stmt, {"review_id": str(review_id)})
        rows = result.fetchall()

        return [
            {
                "id": str(r[0]),
                "stage": r[1],
                "status": r[2],
                "started_at": r[3].isoformat() if r[3] else None,
                "completed_at": r[4].isoformat() if r[4] else None,
                "duration_ms": r[5],
                "message": r[6],
                "metrics": r[7] or {},
            }
            for r in rows
        ]

    def _safe_uuid(self, value: str | None) -> UUID | None:
        if not value:
            return None
        try:
            return UUID(value)
        except ValueError:
            logger.warning("Invalid UUID value")
            return None

    async def _audit(
        self,
        db: AsyncSession,
        actor_id: str,
        action: str,
        entity_type: str,
        entity_id: str,
        details: dict[str, Any] | None = None,
        ip_address: str | None = None,
        user_agent: str | None = None,
    ):
        log = AuditLog(
            actor_id=actor_id,
            action=action,
            entity_type=entity_type,
            entity_id=entity_id,
            details=details or {},
            ip_address=ip_address,
            user_agent=user_agent,
        )
        db.add(log)
        await db.flush()


review_lifecycle_service = ReviewLifecycleService()
