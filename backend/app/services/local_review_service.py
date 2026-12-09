"""Start Local Reviews with the existing Review Engine.

This module is the only new orchestration in the local review path. It:

1. resolves an owned local repository to its workspace path,
2. collects the change set (services.local_change_collector),
3. creates the SAME Review / ReviewExecution rows a GitHub review uses,
4. stores an immutable LocalReviewSnapshot for that execution,
5. enqueues the existing review worker job.

It does not build prompts, choose models, verify findings or write summaries.
All of that stays in the review pipeline, unchanged.

Identity: a local review has no pull request. Review.pr_id stays NULL and the
review is owned through Review.repository_id. The queue row uses pr_number=0
because ReviewJob.pr_number is NOT NULL, and that placeholder is never read as
review identity anywhere.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any

from sqlalchemy import and_, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.audit import AuditLog
from app.models.execution import ReviewExecution
from app.models.github import Repository
from app.models.local_review import (
    LocalReviewSnapshot,
    encrypt_json_payload,
    encrypt_snapshot_text,
)
from app.models.review import Review
from app.models.verification import VerificationResultModel
from app.repositories.local import local_filesystem_source
from app.repositories.local_paths import LocalRepositoryError
from app.security.error_sanitizer import sanitize_error_message
from app.services.local_change_collector import (
    LocalChangeError,
    LocalChangeSet,
    collect_changes,
)
from app.services.local_repository_service import local_repository_service

logger = logging.getLogger(__name__)

ACTIVE_STATUSES = ("queued", "pending", "running")

#: Repository history filters exposed to the Reviews page. Each maps to the
#: authoritative Review.status values it covers; "all"/empty means no filter.
HISTORY_STATUS_FILTERS: dict[str, tuple[str, ...]] = {
    "completed": ("completed",),
    "in_progress": ACTIVE_STATUSES,
    "failed": ("failed", "timed_out"),
    "cancelled": ("cancelled", "stopped"),
}

_SEVERITY_KEYS = ("critical", "high", "medium", "low")


class LocalReviewError(Exception):
    """Actionable Local Review failure with a stable code and HTTP status."""

    def __init__(self, message: str, code: str, status_code: int = 422):
        super().__init__(message)
        self.message = message
        self.code = code
        self.status_code = status_code


def _review_payload_title(repo: Repository) -> str:
    return f"Local changes in {repo.name}"


def _fmt_dt(value) -> str | None:
    return value.isoformat() if value is not None else None


def _duration_ms(started, completed) -> int | None:
    if started is None or completed is None:
        return None
    try:
        return int((completed - started).total_seconds() * 1000)
    except (TypeError, ValueError):
        return None


def _empty_findings() -> dict[str, int]:
    counts = {"total": 0}
    counts.update({key: 0 for key in _SEVERITY_KEYS})
    return counts


def _severity_bucket(value: str | None) -> str:
    normalized = (value or "").strip().lower()
    return normalized if normalized in _SEVERITY_KEYS else "other"


def _history_title(repo: Repository, snapshot: LocalReviewSnapshot | None) -> str:
    """Meaningful title for a local review when no explicit title is stored.

    Local reviews have no pull request title. The branch comparison is the
    stable, useful identity the developer recognises in history.
    """
    if snapshot and snapshot.head_ref and snapshot.base_ref:
        return f"Local changes: {snapshot.head_ref} → {snapshot.base_ref}"
    return f"Local changes in {repo.name}"


class LocalReviewService:
    """Creates Local Reviews by reusing the Review Engine."""

    async def _owned_repository(
        self, db: AsyncSession, user, repo_id: uuid.UUID
    ) -> Repository:
        repo = await local_repository_service.get_owned(db, user, repo_id)
        if repo is None:
            raise LocalReviewError(
                "Local repository not found", "not_found", status_code=404
            )
        return repo

    def _workspace(self, repo: Repository) -> str:
        try:
            return local_filesystem_source.resolve_path(repo)
        except LocalRepositoryError as exc:
            raise LocalReviewError(exc.message, exc.code, status_code=422) from exc

    async def collect(
        self, db: AsyncSession, user, repo_id: uuid.UUID, base_ref: str | None
    ) -> tuple[Repository, str, LocalChangeSet]:
        """Resolve the repository and collect its current change set."""
        repo = await self._owned_repository(db, user, repo_id)
        workspace = self._workspace(repo)
        try:
            changes = await collect_changes(workspace, base_ref)
        except LocalChangeError as exc:
            raise LocalReviewError(exc.message, exc.code, status_code=422) from exc
        return repo, workspace, changes

    async def preview(
        self, db: AsyncSession, user, repo_id: uuid.UUID, base_ref: str | None
    ) -> dict[str, Any]:
        """Describe what would be reviewed without creating a review."""
        _repo, _workspace, changes = await self.collect(db, user, repo_id, base_ref)
        return changes.summary()

    async def active_review(
        self, db: AsyncSession, repo_id: uuid.UUID
    ) -> Review | None:
        result = await db.execute(
            select(Review)
            .where(
                Review.source == "local",
                Review.repository_id == repo_id,
                Review.status.in_(ACTIVE_STATUSES),
            )
            .order_by(Review.created_at.desc())
            .limit(1)
        )
        return result.scalars().first()

    async def history(
        self,
        db: AsyncSession,
        user,
        repo_id: uuid.UUID,
        *,
        limit: int = 20,
        offset: int = 0,
        status: str | None = None,
    ) -> dict[str, Any]:
        """Repository-scoped review history from persisted review data.

        One row per ``Review`` (newest first). Reruns reuse the Review row and
        append a ``ReviewExecution``, so history never duplicates a review:
        the page reports the latest execution plus an execution count, and
        findings are counted only for that latest execution.

        The summary is repository-wide; ``total`` in pagination reflects the
        requested status filter.
        """
        repo = await self._owned_repository(db, user, repo_id)

        normalized_status = (status or "").strip().lower()
        status_filter: tuple[str, ...] | None = None
        if normalized_status and normalized_status != "all":
            status_filter = HISTORY_STATUS_FILTERS.get(normalized_status)
            if status_filter is None:
                raise LocalReviewError(
                    "Unknown review status filter.",
                    "invalid_status_filter",
                    status_code=422,
                )

        scope = (Review.source == "local", Review.repository_id == repo.id)

        # ── Repository-wide summary (independent of pagination/filter) ──
        status_rows = (
            await db.execute(
                select(Review.status, func.count())
                .where(*scope)
                .group_by(Review.status)
            )
        ).all()
        status_counts: dict[str, int] = {
            str(value): int(count) for value, count in status_rows
        }

        repo_review_ids = select(Review.id).where(*scope)
        latest_numbers = (
            select(
                ReviewExecution.review_id.label("review_id"),
                func.max(ReviewExecution.execution_number).label("max_number"),
            )
            .where(ReviewExecution.review_id.in_(repo_review_ids))
            .group_by(ReviewExecution.review_id)
            .subquery()
        )
        latest_execution_ids = select(ReviewExecution.id).join(
            latest_numbers,
            and_(
                ReviewExecution.review_id == latest_numbers.c.review_id,
                ReviewExecution.execution_number == latest_numbers.c.max_number,
            ),
        )
        severity_rows = (
            await db.execute(
                select(VerificationResultModel.severity, func.count())
                .where(
                    VerificationResultModel.execution_id.in_(latest_execution_ids)
                )
                .group_by(VerificationResultModel.severity)
            )
        ).all()
        summary_findings = _empty_findings()
        for severity, count in severity_rows:
            bucket = _severity_bucket(severity)
            summary_findings["total"] += int(count)
            if bucket in _SEVERITY_KEYS:
                summary_findings[bucket] += int(count)

        summary = {
            "total_reviews": sum(status_counts.values()),
            "completed": status_counts.get("completed", 0),
            "in_progress": sum(
                status_counts.get(value, 0) for value in ACTIVE_STATUSES
            ),
            "failed": status_counts.get("failed", 0)
            + status_counts.get("timed_out", 0),
            "cancelled": status_counts.get("cancelled", 0)
            + status_counts.get("stopped", 0),
            "total_findings": summary_findings["total"],
            "critical_findings": summary_findings["critical"],
            "high_findings": summary_findings["high"],
        }

        # ── Paginated page of reviews ──
        filters = list(scope)
        if status_filter is not None:
            filters.append(Review.status.in_(status_filter))

        total = int(
            await db.scalar(
                select(func.count()).select_from(Review).where(*filters)
            )
            or 0
        )
        rows = (
            await db.execute(
                select(Review)
                .where(*filters)
                .order_by(Review.created_at.desc(), Review.id.desc())
                .limit(limit + 1)
                .offset(offset)
            )
        ).scalars().all()
        has_more = len(rows) > limit
        page = list(rows[:limit])

        review_ids = [review.id for review in page]
        latest_by_review: dict[uuid.UUID, ReviewExecution] = {}
        execution_counts: dict[uuid.UUID, int] = {}
        snapshots: dict[uuid.UUID, LocalReviewSnapshot] = {}
        findings_by_execution: dict[uuid.UUID, dict[str, int]] = {}

        if review_ids:
            executions = (
                await db.execute(
                    select(ReviewExecution)
                    .where(ReviewExecution.review_id.in_(review_ids))
                    .order_by(
                        ReviewExecution.review_id,
                        ReviewExecution.execution_number.desc(),
                    )
                )
            ).scalars().all()
            for execution in executions:
                execution_counts[execution.review_id] = (
                    execution_counts.get(execution.review_id, 0) + 1
                )
                latest_by_review.setdefault(execution.review_id, execution)

            snapshot_rows = (
                await db.execute(
                    select(LocalReviewSnapshot)
                    .where(LocalReviewSnapshot.review_id.in_(review_ids))
                    .order_by(LocalReviewSnapshot.created_at.desc())
                )
            ).scalars().all()
            for snapshot in snapshot_rows:
                snapshots.setdefault(snapshot.review_id, snapshot)

            page_latest_ids = [e.id for e in latest_by_review.values()]
            findings_by_execution = {
                execution_id: _empty_findings()
                for execution_id in page_latest_ids
            }
            if page_latest_ids:
                finding_rows = (
                    await db.execute(
                        select(
                            VerificationResultModel.execution_id,
                            VerificationResultModel.severity,
                            func.count(),
                        )
                        .where(
                            VerificationResultModel.execution_id.in_(
                                page_latest_ids
                            )
                        )
                        .group_by(
                            VerificationResultModel.execution_id,
                            VerificationResultModel.severity,
                        )
                    )
                ).all()
                for execution_id, severity, count in finding_rows:
                    counts = findings_by_execution[execution_id]
                    bucket = _severity_bucket(severity)
                    counts["total"] += int(count)
                    if bucket in _SEVERITY_KEYS:
                        counts[bucket] += int(count)

        items: list[dict[str, Any]] = []
        for review in page:
            latest = latest_by_review.get(review.id)
            snapshot = snapshots.get(review.id)
            findings = (
                findings_by_execution.get(latest.id, _empty_findings())
                if latest is not None
                else _empty_findings()
            )
            items.append(
                {
                    "id": str(review.id),
                    "title": _history_title(repo, snapshot),
                    "source": "local",
                    "repository_id": str(repo.id),
                    "status": review.status,
                    "created_at": _fmt_dt(review.created_at),
                    "started_at": _fmt_dt(review.started_at),
                    "completed_at": _fmt_dt(review.completed_at),
                    "duration_ms": (
                        (latest.duration_ms or _duration_ms(
                            latest.started_at, latest.completed_at
                        ))
                        if latest is not None
                        else _duration_ms(review.started_at, review.completed_at)
                    ),
                    "current_branch": (
                        snapshot.head_ref
                        if snapshot is not None
                        else (latest.head_branch if latest is not None else None)
                    ),
                    "target_branch": (
                        snapshot.base_ref
                        if snapshot is not None
                        else (latest.base_branch if latest is not None else None)
                    ),
                    "head_sha": (
                        snapshot.head_sha
                        if snapshot is not None
                        else (latest.commit_sha if latest is not None else None)
                    ),
                    "additions": snapshot.additions if snapshot is not None else None,
                    "deletions": snapshot.deletions if snapshot is not None else None,
                    "changed_files": (
                        snapshot.changed_files if snapshot is not None else None
                    ),
                    "truncated": snapshot.truncated if snapshot is not None else None,
                    "execution_count": execution_counts.get(review.id, 0),
                    "latest_execution": (
                        {
                            "id": str(latest.id),
                            "execution_number": latest.execution_number,
                            "status": latest.status,
                            "trigger": latest.trigger,
                            "started_at": _fmt_dt(latest.started_at),
                            "completed_at": _fmt_dt(latest.completed_at),
                            "duration_ms": latest.duration_ms
                            or _duration_ms(latest.started_at, latest.completed_at),
                            "summary": latest.summary,
                            "provider": latest.provider,
                            "model": latest.model,
                            "error_message": (
                                sanitize_error_message(latest.error_message)
                                if latest.error_message
                                else None
                            ),
                        }
                        if latest is not None
                        else None
                    ),
                    "findings": findings,
                    "pull_request": None,
                }
            )

        return {
            "repository": {
                "id": str(repo.id),
                "name": repo.name,
                "full_name": repo.full_name,
                "description": repo.description,
                "source_kind": repo.source_kind,
                "root_label": repo.local_root_label,
                "visibility": repo.visibility,
                "is_private": repo.is_private,
                "reviews_enabled": repo.reviews_enabled,
            },
            "summary": summary,
            "reviews": items,
            "pagination": {
                "limit": limit,
                "offset": offset,
                "total": total,
                "has_more": has_more,
            },
        }

    async def _lock_repository(
        self, db: AsyncSession, repo_id: uuid.UUID
    ) -> None:
        """Serialize concurrent starts for the same repository.

        PostgreSQL takes a row lock so the check-then-insert below cannot
        interleave. SQLite (dev and tests) ignores FOR UPDATE, so the
        partial unique index on active local reviews is the backend-neutral
        guarantee; both are handled by :meth:`_flush_active`.
        """
        await db.execute(
            select(Repository.id).where(Repository.id == repo_id).with_for_update()
        )

    async def _flush_active(
        self, db: AsyncSession, review: Review, repo_id: uuid.UUID
    ) -> None:
        """Flush the new review, translating the active-review race to a 409.

        The insert runs inside a SAVEPOINT so a losing concurrent start only
        discards its own row. A session-wide ROLLBACK here would also throw
        away unrelated work the caller already had in the transaction.
        """
        try:
            async with db.begin_nested():
                db.add(review)
                await db.flush()
        except IntegrityError as exc:
            raise LocalReviewError(
                "A local review is already running for this repository. "
                "Wait for it to finish or cancel it before starting another.",
                "review_in_progress",
                status_code=409,
            ) from exc

    def ensure_not_active(self, active: Review | None) -> None:
        if active is not None:
            raise LocalReviewError(
                "A local review is already running for this repository. "
                "Wait for it to finish or cancel it before starting another.",
                "review_in_progress",
                status_code=409,
            )

    async def start(
        self,
        db: AsyncSession,
        user,
        repo_id: uuid.UUID,
        base_ref: str | None = None,
        ip_address: str | None = None,
        user_agent: str | None = None,
    ) -> dict[str, Any]:
        """Create the review row, the execution, the snapshot and the job."""
        repo, _workspace, changes = await self.collect(
            db, user, repo_id, base_ref
        )
        await self._lock_repository(db, repo.id)
        self.ensure_not_active(await self.active_review(db, repo_id))

        review = Review(
            pr_id=None,
            source="local",
            repository_id=repo.id,
            status="queued",
        )
        await self._flush_active(db, review, repo_id)

        result = await self._create_execution_and_job(
            db, user, repo, review, changes, action="local_review"
        )
        await self._audit(
            db,
            actor_id=str(user.id),
            action="review.local_started",
            entity_id=str(review.id),
            details={
                "review_id": str(review.id),
                "execution_id": str(result["execution_id"]),
                "repository_id": str(repo.id),
                "base_ref": changes.base_ref,
                "head_sha": changes.head_sha,
                "changed_files": len(changes.files),
                "diff_digest": changes.digest,
            },
            ip_address=ip_address,
            user_agent=user_agent,
        )
        await db.commit()
        return result

    async def rerun(
        self,
        db: AsyncSession,
        user,
        review: Review,
        ip_address: str | None = None,
        user_agent: str | None = None,
    ) -> dict[str, Any]:
        """Re-collect the change set and run the same review row again."""
        if review.source != "local" or review.repository_id is None:
            raise LocalReviewError(
                "This is not a local review.", "not_local_review", status_code=404
            )
        if review.status in ACTIVE_STATUSES:
            raise LocalReviewError(
                "This review is still running. Cancel it before re-running.",
                "review_in_progress",
                status_code=409,
            )
        repo = await self._owned_repository(db, user, review.repository_id)
        workspace = self._workspace(repo)
        previous = await self._latest_snapshot(db, review.id)
        base_ref = previous.base_ref if previous is not None else None
        try:
            changes = await collect_changes(workspace, base_ref)
        except LocalChangeError as exc:
            raise LocalReviewError(exc.message, exc.code, status_code=422) from exc

        review.status = "queued"
        review.started_at = None
        review.completed_at = None
        db.add(review)
        await db.flush()

        result = await self._create_execution_and_job(
            db, user, repo, review, changes, action="rerun"
        )
        await self._audit(
            db,
            actor_id=str(user.id),
            action="review.local_rerun",
            entity_id=str(review.id),
            details={
                "review_id": str(review.id),
                "execution_id": str(result["execution_id"]),
                "diff_digest": changes.digest,
            },
            ip_address=ip_address,
            user_agent=user_agent,
        )
        await db.commit()
        return result

    async def _create_execution_and_job(
        self,
        db: AsyncSession,
        user,
        repo: Repository,
        review: Review,
        changes: LocalChangeSet,
        *,
        action: str,
    ) -> dict[str, Any]:
        from app.queue.dispatcher import enqueue_lifecycle_job
        from app.services.review_execution_service import create_execution
        from app.services.review_selection import (
            merge_configuration_snapshot,
            resolve_selection,
        )

        selection = await resolve_selection(db, str(user.id), repo)
        execution = await create_execution(
            db,
            review.id,
            trigger="local",
            commit_sha=changes.head_sha,
            provider=selection.provider,
            model=selection.model,
            configuration_snapshot=merge_configuration_snapshot(
                dict(repo.settings or {}), selection
            ),
            api_key_id=self._safe_uuid(selection.api_key_id),
            repository_full_name=repo.full_name,
            base_branch=changes.base_ref,
            head_branch=changes.head_ref,
            pr_number=None,
            source="local",
        )

        # The diff and the captured file contents are repository-controlled
        # text that may hold credentials, so they are encrypted at rest with
        # the application's existing Fernet service. diff_digest stays the
        # SHA-256 of the plaintext, so integrity is re-verifiable.
        snapshot_fields = changes.to_snapshot_fields()
        snapshot_fields["diff_text"] = encrypt_snapshot_text(
            snapshot_fields["diff_text"]
        )
        snapshot_fields["file_contents_text"] = encrypt_json_payload(
            changes.contents_payload()
        )
        snapshot = LocalReviewSnapshot(
            review_id=review.id,
            execution_id=execution.id,
            repository_id=repo.id,
            **snapshot_fields,
        )
        db.add(snapshot)
        await db.flush()

        payload = {
            "repository": {
                "owner": {"login": repo.full_name.split("/")[0]},
                "name": repo.name,
                "full_name": repo.full_name,
                "id": repo.github_id,
            },
            "pull_request": {
                "number": 0,
                "title": _review_payload_title(repo),
                "body": "",
                "head": {"sha": changes.head_sha, "ref": changes.head_ref},
                "base": {"ref": changes.base_ref},
                "user": {"login": ""},
            },
            "_local": {
                "review_id": str(review.id),
                "execution_id": str(execution.id),
                "repository_id": str(repo.id),
                "diff_digest": changes.digest,
                "changed_files": len(changes.files),
                "truncated": changes.truncated,
            },
            "_lifecycle": {
                "action": action,
                "new_review_id": str(review.id),
                "execution_id": str(execution.id),
                "source": "local",
                "provider": selection.provider or "",
                "model": selection.model or "",
                "api_key_id": selection.api_key_id or "",
            },
        }

        # The queue row needs a 40-char head sha and a non-null pr_number.
        # Neither is review identity for a local review: identity is the
        # Review row plus its LocalReviewSnapshot.
        head_sha = (changes.head_sha or "0" * 40)[:40].ljust(40, "0")
        try:
            job = await enqueue_lifecycle_job(
                db,
                payload,
                f"local-{execution.id}",
                repo_id=repo.id,
                pr_number=0,
                head_sha=head_sha,
            )
        except Exception as exc:  # pragma: no cover - defensive
            logger.error(
                f"Failed to enqueue local review job for {review.id}: {exc}",
                exc_info=True,
            )
            await db.rollback()
            raise LocalReviewError(
                "The review could not be queued. Try again.",
                "enqueue_failed",
                status_code=503,
            ) from exc
        if job is None:
            logger.warning(
                f"Local review job for execution {execution.id} was already queued"
            )

        return {
            "status": "queued",
            "review_id": str(review.id),
            "execution_id": str(execution.id),
            "repository_id": str(repo.id),
            "changes": changes.summary(),
        }

    async def _latest_snapshot(
        self, db: AsyncSession, review_id: uuid.UUID
    ) -> LocalReviewSnapshot | None:
        result = await db.execute(
            select(LocalReviewSnapshot)
            .where(LocalReviewSnapshot.review_id == review_id)
            .order_by(LocalReviewSnapshot.created_at.desc())
            .limit(1)
        )
        return result.scalars().first()

    async def get_snapshot(
        self,
        db: AsyncSession,
        review_id: uuid.UUID,
        execution_id: uuid.UUID | None = None,
    ) -> LocalReviewSnapshot | None:
        """Return the snapshot for an execution (latest when unspecified)."""
        if execution_id is not None:
            result = await db.execute(
                select(LocalReviewSnapshot).where(
                    LocalReviewSnapshot.execution_id == execution_id
                )
            )
            return result.scalars().first()
        return await self._latest_snapshot(db, review_id)

    async def changes_for_review(
        self, db: AsyncSession, review: Review
    ) -> dict[str, Any] | None:
        """Client-facing change set summary for a local review."""
        if review.source != "local":
            return None
        snapshot = await self._latest_snapshot(db, review.id)
        if snapshot is None:
            return None
        return {
            "review_id": str(review.id),
            "execution_id": str(snapshot.execution_id),
            "repository_id": str(snapshot.repository_id),
            "base_ref": snapshot.base_ref,
            "head_ref": snapshot.head_ref,
            "head_sha": snapshot.head_sha,
            "detached": snapshot.detached,
            "changed_files": snapshot.changed_files,
            "additions": snapshot.additions,
            "deletions": snapshot.deletions,
            "by_source": snapshot.by_source or {},
            "truncated": snapshot.truncated,
            "truncation_reasons": list(snapshot.truncation or []),
            "diff_digest": snapshot.diff_digest,
            "collected_at": (
                snapshot.collected_at.isoformat()
                if snapshot.collected_at is not None
                else None
            ),
            "files": list(snapshot.files or []),
        }

    @staticmethod
    def _safe_uuid(value: str | None) -> uuid.UUID | None:
        if not value:
            return None
        try:
            return uuid.UUID(str(value))
        except (ValueError, TypeError, AttributeError):
            return None

    async def _audit(
        self,
        db: AsyncSession,
        *,
        actor_id: str,
        action: str,
        entity_id: str,
        details: dict[str, Any] | None = None,
        ip_address: str | None = None,
        user_agent: str | None = None,
    ) -> None:
        db.add(
            AuditLog(
                actor_id=actor_id,
                action=action,
                entity_type="review",
                entity_id=entity_id,
                details=details or {},
                ip_address=ip_address,
                user_agent=user_agent,
            )
        )
        await db.flush()

    def sanitize_error(self, message: str) -> str:
        return sanitize_error_message(message)


local_review_service = LocalReviewService()
