import asyncio
import logging
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.deps import get_current_user
from app.core.deps_flags import require_feature
from app.db.session import get_db
from app.github.auth import github_app_auth
from app.github.errors import GitHubAuthError
from app.models.github import Installation, PullRequest, Repository
from app.models.review import Review
from app.models.sync_run import (
    SYNC_REASON_MANUAL,
    SYNC_STATUS_FAILED,
    SYNC_STATUS_PARTIAL,
    SYNC_STATUS_QUEUED,
    SYNC_STATUS_RUNNING,
    SYNC_STATUS_SUCCESS,
    SyncRun,
)
from app.models.user import User
from app.repositories.local import local_filesystem_source
from app.repositories.local_paths import (
    LocalRepositoryError,
    browse_local_directory,
)
from app.schemas.git_diff import StructuredDiff
from app.schemas.local_repo_git import (
    HealthCheckResult,
    HealthCheckState,
    LocalGitInfo,
    LocalHealthCheckRequest,
    LocalHealthConfigUpdate,
)
from app.schemas.repository import (
    LocalBrowseResponse,
    LocalRepositoryCreate,
    LocalRepositoryRead,
    RepositoryWorkspaceRead,
)
from app.security.error_sanitizer import sanitize_error_message
from app.services.api_key_service import api_key_service
from app.services.git_diff_parser import parse_unified_diff
from app.services.local_repo_git import (
    _run_git,
    commit_detail,
    get_local_git_info,
    is_safe_git_path,
    is_safe_git_ref,
    is_safe_health_url,
    list_branches,
    list_commits,
    repo_about,
    validate_git_sha,
    verify_health_endpoint,
)
from app.services.local_repository_service import local_repository_service
from app.services.local_repository_visibility import (
    is_private_for_visibility,
    resolve_local_visibility,
)
from app.services.provider_registry import provider_registry_service
from app.services.repository_service import repository_service
from app.services.sync_engine import record_sync_run

# A per-repository sync is considered "in progress" while its sync_runs row
# is running and younger than this. Older running rows are treated as stale
# (process died mid-sync) — the next sync request finalizes them as failed
# and proceeds. A single-repo pass over at most 500 open PRs completes in
# single-digit minutes, so 30 minutes is a safe staleness bound.
SYNC_IN_PROGRESS_WINDOW = timedelta(minutes=30)

logger = logging.getLogger(__name__)


def _installation_auth_http_exception(exc: GitHubAuthError) -> HTTPException:
    category = exc.category
    if category in {"suspended", "inaccessible", "reauthorization_required"}:
        return HTTPException(status_code=409, detail=f"GitHub installation is {category}.")
    if category == "rate_limited":
        return HTTPException(status_code=429, detail=exc.message)
    if category == "configuration_error":
        # exc.message names the exact missing/invalid setting where known
        # (never a value); keep it and add the admin path so the fix is
        # actionable from the toast alone.
        detail = exc.message or "GitHub App configuration error."
        return HTTPException(
            status_code=503,
            detail=f"{detail} An administrator can fix this in Admin Portal → "
            "Environment → GitHub App configuration, then restart the backend.",
        )
    if category == "app_mismatch":
        return HTTPException(
            status_code=503,
            detail="GitHub installation belongs to a different GitHub App than "
            "the configured GITHUB_APP_ID. An administrator must set "
            "GITHUB_APP_ID to the owning App in Admin Portal → Environment → "
            "GitHub App configuration, then restart the backend.",
        )
    return HTTPException(status_code=503, detail="GitHub authentication is temporarily unavailable.")


async def _get_owned_repository(
    db: AsyncSession,
    user: User,
    repository_id: uuid.UUID,
) -> Repository | None:
    """Resolve a repository through direct ownership or its installation.

    Direct owner_id covers local sources and every GitHub row after the
    ownership backfill; the installation branch keeps legacy rows usable.
    """
    installation_ids = select(Installation.id).where(
        Installation.user_id == user.id
    )
    result = await db.execute(
        select(Repository).where(
            Repository.id == repository_id,
            or_(
                Repository.owner_id == user.id,
                Repository.installation_id.in_(installation_ids),
            ),
        )
    )
    return result.scalars().first()


router = APIRouter()


@router.get("", response_model=list[dict[str, Any]])
async def list_repositories(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    include_removed: bool = False,
):
    """Return the current user's repositories.

    Active repositories by default. Pass include_removed=true to include
    removed (uninstalled) repositories — they keep their full review history
    and are reported with a "removed" status, removed_at and last-reviewed
    metadata so traceability is preserved while active lists stay clean.
    """
    # Get all installations for this user
    installations_result = await db.execute(
        select(Installation).where(Installation.user_id == current_user.id)
    )
    installations = installations_result.scalars().all()
    installation_ids = [i.id for i in installations]

    # GitHub repositories reach the owner through their installation; local
    # repositories carry direct ownership. The OR keeps one list while a
    # legacy GitHub row with a missing backfilled owner still resolves through
    # its installation.
    ownership = [Repository.owner_id == current_user.id]
    if installation_ids:
        ownership.append(Repository.installation_id.in_(installation_ids))
    q = select(Repository).where(or_(*ownership))
    if include_removed:
        q = q.where(Repository.removed_at.isnot(None)).order_by(
            Repository.removed_at.desc()
        )
    else:
        q = q.where(Repository.removed_at.is_(None)).order_by(
            Repository.full_name.asc()
        )
    repos_result = await db.execute(q)
    repos = repos_result.scalars().all()

    inst_by_id = {i.id: i for i in installations}

    # Durable per-repository sync state (browser-refresh safe): the latest
    # sync_runs row carrying details.repo_id. Matched in Python so the lookup
    # works on Postgres and SQLite alike. Stale running rows (> window) are
    # reported as "stale" so the UI never shows an eternal spinner after a
    # backend restart; the next sync request finalizes them.
    sync_state_by_repo: dict[str, dict[str, Any]] = {}
    try:
        runs_result = await db.execute(
            select(SyncRun).order_by(SyncRun.started_at.desc()).limit(100)
        )
        cutoff = datetime.now(UTC) - SYNC_IN_PROGRESS_WINDOW
        for run in runs_result.scalars().all():
            repo_key = _repo_run_key(run)
            if not repo_key or repo_key in sync_state_by_repo:
                continue
            status = run.status
            if status == SYNC_STATUS_RUNNING:
                started = run.started_at
                if started is not None and started.tzinfo is None:
                    started = started.replace(tzinfo=UTC)
                if started is None or started < cutoff:
                    status = "stale"
            sync_state_by_repo[repo_key] = {
                "status": status,
                "reason": run.reason,
                "started_at": (
                    run.started_at.isoformat() if run.started_at else None
                ),
                "completed_at": (
                    run.completed_at.isoformat() if run.completed_at else None
                ),
                "error": run.error,
                "prs_found": run.prs_found,
                "prs_updated": run.prs_updated,
                "jobs_enqueued": run.jobs_enqueued,
            }
    except Exception as e:
        logger.warning(f"Failed to load per-repo sync state: {e}")

    result = []
    for repo in repos:
        # Count reviews & check active review status for this repo via pull_requests
        pr_ids_result = await db.execute(
            select(PullRequest.id).where(PullRequest.repo_id == repo.id)
        )
        pr_ids = [r[0] for r in pr_ids_result.all()]

        total_reviews = 0
        active_review_status = None
        last_reviewed_at = None
        if pr_ids:
            count_result = await db.execute(
                select(func.count(Review.id)).where(Review.pr_id.in_(pr_ids))
            )
            total_reviews = count_result.scalar() or 0

            active_rev_result = await db.execute(
                select(Review.status)
                .where(
                    Review.pr_id.in_(pr_ids),
                    Review.status.in_(["queued", "pending", "running"]),
                )
                .order_by(Review.created_at.desc())
            )
            active_review_status = active_rev_result.scalars().first()

            last_review_result = await db.execute(
                select(func.max(Review.completed_at)).where(
                    Review.pr_id.in_(pr_ids),
                    Review.status == "completed",
                )
            )
            last_reviewed_at = last_review_result.scalar()

        # Local reviews have no pull request; they link through
        # repository_id + source='local'. Without this, local repository
        # cards can never show an in-flight review or a review count.
        local_count_result = await db.execute(
            select(func.count(Review.id)).where(
                Review.source == "local",
                Review.repository_id == repo.id,
            )
        )
        total_reviews += local_count_result.scalar() or 0

        if active_review_status is None:
            active_local_result = await db.execute(
                select(Review.status)
                .where(
                    Review.source == "local",
                    Review.repository_id == repo.id,
                    Review.status.in_(["queued", "pending", "running"]),
                )
                .order_by(Review.created_at.desc())
            )
            active_review_status = active_local_result.scalars().first()

        local_last_result = await db.execute(
            select(func.max(Review.completed_at)).where(
                Review.source == "local",
                Review.repository_id == repo.id,
                Review.status == "completed",
            )
        )
        local_last_reviewed_at = local_last_result.scalar()
        if local_last_reviewed_at and (
            last_reviewed_at is None or local_last_reviewed_at > last_reviewed_at
        ):
            last_reviewed_at = local_last_reviewed_at

        inst = inst_by_id.get(repo.installation_id)
        local_metadata = repo.source_metadata or {}

        # Status: removed | installation_suspended | installation_inaccessible |
        # installation_configuration_error | permission_required | disabled | active
        status = "active"
        if repo.removed_at is not None:
            status = "removed"
        elif repo.source_kind == "local_fs":
            # Local sources have no GitHub installation to suspend, but a
            # workspace can disappear or lose permission later. The adapter
            # reports that at analysis time; listing stays side-effect free.
            status = "disabled" if not repo.reviews_enabled else "active"
        elif inst is not None and inst.lifecycle_status == "suspended":
            status = "installation_suspended"
        elif inst is not None and inst.lifecycle_status == "inaccessible":
            status = "installation_inaccessible"
        elif inst is not None and inst.lifecycle_status == "configuration_error":
            status = "installation_configuration_error"
        elif inst is not None and not inst.permissions_ok:
            status = "permission_required"
        elif not repo.reviews_enabled:
            status = "disabled"

        result.append(
            {
                "id": str(repo.id),
                "name": repo.name,
                "full_name": repo.full_name,
                "description": repo.description,
                "language": repo.language,
                "is_private": repo.is_private,
                "is_archived": repo.is_archived,
                "reviews_enabled": repo.reviews_enabled,
                "source_kind": repo.source_kind or "github",
                "local_root_label": repo.local_root_label,
                "is_git": local_metadata.get("is_git"),
                "file_count": local_metadata.get("file_count"),
                "total_bytes": local_metadata.get("total_bytes"),
                "analysis_status": local_metadata.get("analysis_status"),
                "analysis_error": local_metadata.get("analysis_error"),
                "analysis_duration_ms": local_metadata.get("analysis_duration_ms"),
                "source_metadata": local_metadata,
                "last_analyzed_at": (
                    repo.last_analyzed_at.isoformat()
                    if repo.last_analyzed_at
                    else None
                ),
                "status": status,
                "removed_at": repo.removed_at.isoformat() if repo.removed_at else None,
                "total_reviews": total_reviews,
                "active_review_status": active_review_status,
                "last_reviewed_at": (
                    last_reviewed_at.isoformat() if last_reviewed_at else None
                ),
                "last_synced_at": (
                    repo.last_synced_at.isoformat() if repo.last_synced_at else None
                ),
                # Backend source of truth for sync status: survives browser
                # refresh (unlike frontend-only spinner flags). "running" →
                # sync in progress; "stale" → orphaned run, safe to re-sync.
                "sync_state": sync_state_by_repo.get(str(repo.id)),
                "settings": repo.settings or {},
                "permissions_ok": bool(inst.permissions_ok) if inst else True,
                "last_sync": (
                    {
                        "completed_at": (
                            inst.last_sync_completed_at.isoformat()
                            if inst and inst.last_sync_completed_at
                            else None
                        ),
                        "status": inst.last_sync_status if inst else None,
                        "error": inst.last_sync_error if inst else None,
                        "reason": inst.last_sync_reason if inst else None,
                    }
                    if inst
                    else None
                ),
            }
        )

    return result


def _local_repository_error(exc: LocalRepositoryError) -> HTTPException:
    if exc.code in {
        "local_repositories_disabled",
    }:
        return HTTPException(status_code=403, detail=exc.message)
    if exc.code == "local_repository_exists":
        return HTTPException(status_code=409, detail=exc.message)
    return HTTPException(status_code=422, detail=exc.message)


def _local_browse_error(exc: LocalRepositoryError) -> HTTPException:
    """Map a sandbox rejection to a status that never leaks a path."""
    if exc.code in {
        "local_repositories_disabled",
        "local_roots_not_configured",
        "local_roots_unavailable",
        "outside_allowed_roots",
        "symlink_not_allowed",
        "path_not_readable",
    }:
        return HTTPException(status_code=403, detail=exc.message)
    if exc.code == "path_not_found":
        return HTTPException(status_code=404, detail=exc.message)
    return HTTPException(status_code=400, detail=exc.message)


def _remember_local_repository(repo: Repository) -> None:
    """Mirror a connected checkout into the local workspace store.

    Best effort: the relational row is the source of truth, the JSON mirror is
    what makes a local-first install inspectable (and shows what was connected)
    without opening the database.
    """
    from app.storage.local_workspace_store import store

    try:
        store.save_repository(
            {
                "id": str(repo.id),
                "name": repo.name,
                "label": repo.local_root_label or repo.name,
                "full_name": repo.full_name,
                "settings": repo.settings or {},
                "created_at": repo.created_at.isoformat() if repo.created_at else None,
                "last_analyzed_at": repo.last_analyzed_at.isoformat()
                if repo.last_analyzed_at
                else None,
            }
        )
    except OSError:
        return


def _local_repository_read(
    repo: Repository,
    *,
    total_reviews: int = 0,
    active_review_status: str | None = None,
    last_reviewed_at: datetime | None = None,
) -> LocalRepositoryRead:
    metadata = repo.source_metadata or {}
    repo_settings = repo.settings or {}
    return LocalRepositoryRead(
        id=repo.id,
        name=repo.name,
        full_name=repo.full_name,
        description=repo.description,
        language=repo.language,
        # Never assert privacy we cannot verify. `visibility` is the single
        # source of truth; `is_private` is derived from it and stays null while
        # the GitHub remote has not been verified.
        is_private=(
            repo.is_private
            if repo.is_private is not None
            else is_private_for_visibility(repo.visibility)
        ),
        visibility=repo.visibility or "unknown",
        source_kind=repo.source_kind or "local_fs",
        root_label=repo.local_root_label,
        is_git=metadata.get("is_git"),
        file_count=metadata.get("file_count"),
        total_bytes=metadata.get("total_bytes"),
        reviews_enabled=repo.reviews_enabled,
        fallback_enabled=bool(repo_settings.get("fallback_enabled", False)),
        total_reviews=total_reviews,
        active_review_status=active_review_status,
        last_reviewed_at=(
            last_reviewed_at.isoformat() if last_reviewed_at else None
        ),
        settings=repo_settings,
        created_at=repo.created_at.isoformat() if repo.created_at else None,
        last_analyzed_at=(
            repo.last_analyzed_at.isoformat() if repo.last_analyzed_at else None
        ),
        analysis_status=metadata.get("analysis_status"),
        analysis_error=metadata.get("analysis_error"),
        analysis_duration_ms=metadata.get("analysis_duration_ms"),
    )


@router.get("/local", response_model=list[LocalRepositoryRead])
async def list_local_repositories(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """List local repositories owned by the caller (never exposes paths)."""
    result = await db.execute(
        select(Repository)
        .where(
            Repository.owner_id == current_user.id,
            Repository.source_kind == "local_fs",
            Repository.removed_at.is_(None),
        )
        .order_by(Repository.name.asc())
    )
    repos = result.scalars().all()

    # Review activity drives the card's active-review badge and count.
    # The partial unique index guarantees at most one active local review
    # per repository, so the active status is unambiguous.
    activity: dict[uuid.UUID, dict[str, Any]] = {}
    repo_ids = [repo.id for repo in repos]
    if repo_ids:
        activity_rows = (
            await db.execute(
                select(
                    Review.repository_id,
                    Review.status,
                    func.count(Review.id),
                    func.max(Review.completed_at),
                )
                .where(
                    Review.source == "local",
                    Review.repository_id.in_(repo_ids),
                )
                .group_by(Review.repository_id, Review.status)
            )
        ).all()
        for repo_id, status, count, max_completed in activity_rows:
            entry = activity.setdefault(
                repo_id,
                {"total_reviews": 0, "active_review_status": None, "last_reviewed_at": None},
            )
            entry["total_reviews"] += int(count or 0)
            if status in ("queued", "pending", "running"):
                entry["active_review_status"] = status
            if max_completed and (
                entry["last_reviewed_at"] is None
                or max_completed > entry["last_reviewed_at"]
            ):
                entry["last_reviewed_at"] = max_completed

    return [
        _local_repository_read(repo, **activity.get(repo.id, {}))  # type: ignore[arg-type]
        for repo in repos
    ]


@router.get("/local/browse", response_model=LocalBrowseResponse)
async def browse_local_directories(
    path: str | None = Query(default=None, max_length=4096),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _: None = Depends(require_feature("api_keys_add")),
):
    """Read-only folder browser, strictly inside the configured roots.

    The picker exists because the browser cannot read a host's absolute paths.
    It only lists directories under an operator-approved root, never executes
    or writes anything, and rejects traversal, device/UNC paths, symlink
    escapes and anything outside the roots.
    """
    if settings.deployment_mode() == "cloud" or not settings.ALLOW_LOCAL_REPOSITORIES:
        raise HTTPException(
            status_code=403,
            detail="Local repositories are not available in this deployment.",
        )
    try:
        listing = browse_local_directory(path)
    except LocalRepositoryError as exc:
        raise _local_browse_error(exc) from exc

    connected_hashes = set(
        (
            await db.execute(
                select(Repository.local_path_hash).where(
                    Repository.owner_id == current_user.id,
                    Repository.source_kind == "local_fs",
                    Repository.removed_at.is_(None),
                )
            )
        )
        .scalars()
        .all()
    )

    return LocalBrowseResponse(
        current_path=listing.current_path,
        parent_path=listing.parent_path,
        is_git_repo=listing.is_git_repo,
        can_select=listing.can_select,
        entries=[
            {
                "name": entry.name,
                "path": entry.path,
                "is_git_repo": entry.is_git_repo,
                "is_already_connected": entry.path_hash in connected_hashes,
            }
            for entry in listing.entries
        ],
        roots=[
            {"label": label, "path": root_path}
            for label, root_path in listing.roots
        ],
    )


@router.post("/local", response_model=LocalRepositoryRead, status_code=201)
async def register_local_repository(
    local_in: LocalRepositoryCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _: None = Depends(require_feature("api_keys_add")),
):
    """Register an absolute path under an operator-approved root.

    The path is validated and encrypted before persistence. Only the root
    label and aggregate metadata are returned.
    """
    try:
        repo = await local_repository_service.register(
            db,
            current_user,
            local_in.path,
            local_in.label,
        )
    except LocalRepositoryError as exc:
        raise _local_repository_error(exc) from exc
    _remember_local_repository(repo)
    return _local_repository_read(repo)


@router.post("/local/{repo_id}/validate", response_model=RepositoryWorkspaceRead)
async def validate_local_repository(
    repo_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _: None = Depends(require_feature("api_keys_add")),
):
    """Re-validate an owned local workspace without executing repository code."""
    repo = await local_repository_service.get_owned(db, current_user, repo_id)
    if repo is None:
        raise HTTPException(status_code=404, detail="Local repository not found")
    try:
        info = await local_filesystem_source.validate(repo)
    except LocalRepositoryError as exc:
        raise _local_repository_error(exc) from exc
    return RepositoryWorkspaceRead(
        repository_id=repo.id,
        source_kind="local_fs",
        display_name=info["display_name"],
        read_only=True,
        root_label=info["root_label"],
        is_git=info["is_git"],
        file_count=info["file_count"],
        total_bytes=info["total_bytes"],
    )


@router.delete("/local/{repo_id}", status_code=204)
async def disconnect_local_repository(
    repo_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _: None = Depends(require_feature("api_keys_add")),
):
    """Disconnect an owned local repository without deleting its history.

    The row is soft-removed, keeping analysis and review traceability while
    removing it from active lists.
    """
    repo = await local_repository_service.get_owned(db, current_user, repo_id)
    if repo is None:
        raise HTTPException(status_code=404, detail="Local repository not found")
    repo.removed_at = datetime.now(UTC)
    await db.commit()
    from app.storage.local_workspace_store import store

    try:
        store.delete_repository(str(repo.id))
    except OSError:
        pass


@router.get("/local/{repo_id}/git", response_model=LocalGitInfo)
async def get_local_repository_git(
    repo_id: uuid.UUID,
    refresh: bool = Query(
        default=False,
        description="Re-verify the GitHub remote instead of using the cached "
        "visibility (used by the explicit \"Refresh metadata\" action).",
    ),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Read-only git metadata for an owned local repository.

    Never returns the local path. Visibility and GitHub identity (owner, repo,
    avatar) come from the value cached on the repository row and are only
    re-verified when the cache is stale or ``refresh`` is requested, so listing
    repositories never costs one GitHub call per card.
    """
    repo = await local_repository_service.get_owned(db, current_user, repo_id)
    if repo is None:
        raise HTTPException(status_code=404, detail="Local repository not found")
    try:
        path = local_filesystem_source.resolve_path(repo)
    except LocalRepositoryError as exc:
        raise HTTPException(status_code=422, detail=exc.message) from exc
    info = await get_local_git_info(path)
    github = await resolve_local_visibility(
        db,
        current_user,
        repo,
        origin=info["origin"],
        refresh=refresh,
    )
    metadata = repo.source_metadata or {}
    health_check: HealthCheckState | None = None
    raw_health = metadata.get("health_check")
    if isinstance(raw_health, dict):
        health_check = HealthCheckState(**raw_health)
    configured_url = metadata.get("health_check_url")
    if configured_url and health_check is None:
        health_check = HealthCheckState(url=configured_url)
    return LocalGitInfo(
        has_remote=bool(info["has_remote"]),
        origin=_sanitize_remote(info["origin"]),
        branch=info["branch"],
        latest_commit=info["latest_commit"],
        status=info["status"],
        github=github,
        health_check=health_check,
        visibility=repo.visibility or "unknown",
        is_private=(
            repo.is_private
            if repo.is_private is not None
            else is_private_for_visibility(repo.visibility)
        ),
    )


def _sanitize_remote(origin: str | None) -> str | None:
    """Strip embedded credentials from a git remote URL before returning it."""
    if not origin:
        return None
    text = origin.strip()
    # https://user:token@host/... -> https://host/...
    if "://" in text:
        scheme, rest = text.split("://", 1)
        if "@" in rest:
            userinfo, host = rest.split("@", 1)
            rest = host
        return f"{scheme}://{rest}"
    # scp-style git@github.com:owner/repo.git -> keep host, drop any leading user
    if "@" in text and not text.startswith("@"):
        head, tail = text.split("@", 1)
        return tail
    return text


def _is_safe_repo_path(path: str) -> bool:
    """Reject absolute paths, drive letters and `..` traversal."""
    return is_safe_git_path(path)


async def _owned_local_repo_path(
    db: AsyncSession, current_user: User, repo_id: uuid.UUID
) -> str:
    """Resolve an owner-scoped local repository to its real path.

    Raises 404 when the repository is not owned and 422 when the path cannot
    be safely resolved. The resolved path is never returned to the client.
    """
    repo = await local_repository_service.get_owned(db, current_user, repo_id)
    if repo is None:
        raise HTTPException(status_code=404, detail="Local repository not found")
    try:
        return local_filesystem_source.resolve_path(repo)
    except LocalRepositoryError as exc:
        raise HTTPException(status_code=422, detail=exc.message) from exc


@router.get("/local/{repo_id}/git/branches", response_model=dict[str, Any])
async def get_local_repository_branches(
    repo_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Read-only branch list (local + remote) for an owned local repository."""
    path = await _owned_local_repo_path(db, current_user, repo_id)
    return await list_branches(path)


@router.get("/local/{repo_id}/git/commits", response_model=dict[str, Any])
async def get_local_repository_commits(
    repo_id: uuid.UUID,
    branch: str = Query(default="HEAD"),
    limit: int = Query(default=50, ge=1, le=100),
    skip: int = Query(default=0, ge=0),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Paginated read-only commit list for an owned local repository."""
    if not is_safe_git_ref(branch):
        raise HTTPException(status_code=422, detail="Invalid branch reference.")
    path = await _owned_local_repo_path(db, current_user, repo_id)
    return await list_commits(path, branch=branch, limit=limit, skip=skip)


@router.get("/local/{repo_id}/git/commits/{sha}", response_model=dict[str, Any])
async def get_local_repository_commit(
    sha: str,
    repo_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Read-only single commit detail (metadata + changed files)."""
    safe_sha = validate_git_sha(sha)
    if safe_sha is None:
        raise HTTPException(status_code=422, detail="Invalid commit reference.")
    path = await _owned_local_repo_path(db, current_user, repo_id)
    detail = await commit_detail(path, safe_sha)
    if detail is None:
        raise HTTPException(status_code=404, detail="Commit not found")
    return detail


@router.get(
    "/local/{repo_id}/git/commits/{sha}/files",
    response_model=dict[str, Any],
)
async def get_local_repository_commit_files(
    sha: str,
    repo_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Read-only changed-file list for a single commit."""
    safe_sha = validate_git_sha(sha)
    if safe_sha is None:
        raise HTTPException(status_code=422, detail="Invalid commit reference.")
    path = await _owned_local_repo_path(db, current_user, repo_id)
    detail = await commit_detail(path, safe_sha)
    if detail is None:
        raise HTTPException(status_code=404, detail="Commit not found")
    return {"sha": detail.get("sha"), "files": detail.get("files", [])}


@router.get("/local/{repo_id}/git/about", response_model=dict[str, Any])
async def get_local_repository_about(
    repo_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Read-only 'about' metadata for an owned local repository."""
    path = await _owned_local_repo_path(db, current_user, repo_id)
    about = await repo_about(path)
    repo = await local_repository_service.get_owned(db, current_user, repo_id)
    if repo is not None:
        about["name"] = repo.name
        about["description"] = repo.description
        about["language"] = repo.language or about.get("primary_language")
    else:
        about["language"] = about.get("primary_language")
    return about


@router.get("/local/{repo_id}/git/diff", response_model=StructuredDiff)
async def get_local_repository_diff(
    repo_id: uuid.UUID,
    sha: str | None = Query(default=None),
    path: str | None = Query(default=None),
    context: int = Query(default=3, ge=0, le=20),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Structured, read-only diff for an owned local repository.

    With `sha`, shows that commit; otherwise shows the working-tree diff.
    `path` optionally filters to a repo-relative file. The response is a
    structured `StructuredDiff` (no raw unified text); binary and >500KB
    diffs are returned as placeholders.
    """
    safe_sha = validate_git_sha(sha) if sha is not None else None
    if sha is not None and safe_sha is None:
        raise HTTPException(status_code=422, detail="Invalid commit reference.")
    if path is not None and not _is_safe_repo_path(path):
        raise HTTPException(status_code=422, detail="Invalid path filter.")
    resolved = await _owned_local_repo_path(db, current_user, repo_id)
    # --no-ext-diff: a configured external diff program must never run on a
    # local checkout, so diffing stays a pure read of the repository.
    args: list[str] = ["diff", "-M", "--no-ext-diff", f"--unified={context}"]
    if safe_sha:
        args = ["show", safe_sha, "--no-ext-diff", f"--unified={context}"]
    if path:
        args += ["--", path]
    text = await _run_git(args, resolved)
    if text is None:
        raise HTTPException(status_code=422, detail="Unable to read diff.")
    return parse_unified_diff(text)


@router.patch("/local/{repo_id}/health-config", response_model=dict[str, Any])
async def set_local_health_config(
    repo_id: uuid.UUID,
    local_in: LocalHealthConfigUpdate | None = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _: None = Depends(require_feature("api_keys_add")),
):
    """Set or clear the user-configured local application health check URL."""
    repo = await local_repository_service.get_owned(db, current_user, repo_id)
    if repo is None:
        raise HTTPException(status_code=404, detail="Local repository not found")
    url = local_in.url if local_in is not None else None
    if url is not None and not await is_safe_health_url(url):
        raise HTTPException(
            status_code=422,
            detail="Health check URL must be an http(s) URL without credentials or a fragment.",
        )
    metadata = dict(repo.source_metadata or {})
    if url is None:
        metadata.pop("health_check_url", None)
    else:
        metadata["health_check_url"] = url
    repo.source_metadata = metadata
    db.add(repo)
    await db.commit()
    return {"health_check_url": metadata.get("health_check_url")}


@router.post("/local/{repo_id}/health-check", response_model=HealthCheckResult)
async def verify_local_repository_health(
    repo_id: uuid.UUID,
    local_in: LocalHealthCheckRequest | None = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Verify the configured (or supplied) health check URL once.

    The request is a single bounded GET with redirects disabled. The result
    is stored on the repository metadata.
    """
    repo = await local_repository_service.get_owned(db, current_user, repo_id)
    if repo is None:
        raise HTTPException(status_code=404, detail="Local repository not found")
    metadata = repo.source_metadata or {}
    url = local_in.url if local_in is not None and local_in.url else metadata.get("health_check_url")
    if not url:
        raise HTTPException(status_code=422, detail="No health check URL configured.")
    if not await is_safe_health_url(url):
        raise HTTPException(status_code=422, detail="Unsafe health check URL.")
    result = await verify_health_endpoint(url)
    checked_at = datetime.now(UTC).isoformat()
    state: dict[str, Any] = {
        "url": url,
        "last_checked_at": checked_at,
        "last_ok": bool(result["ok"]),
        "last_status_code": result.get("status_code"),
        "last_error_type": result.get("error_type"),
    }
    metadata = dict(repo.source_metadata or {})
    metadata["health_check"] = state
    repo.source_metadata = metadata
    db.add(repo)
    await db.commit()
    response = HealthCheckResult(
        ok=bool(result["ok"]),
        status_code=result.get("status_code"),
        error_type=result.get("error_type"),
        latency_ms=result.get("latency_ms"),
        checked_at=datetime.now(UTC),
    )
    return response


def _repo_run_key(run: SyncRun) -> str | None:
    """Return the repository id a sync_runs row belongs to, if any."""
    try:
        details = run.details or {}
        return details.get("repo_id")
    except Exception:
        return None


async def _find_active_repo_sync(
    db: AsyncSession, repo_id: uuid.UUID
) -> SyncRun | None:
    """Return the in-progress (non-stale) sync_runs row for a repository.

    Matches QUEUED and RUNNING rows by details.repo_id in Python so the
    lookup works identically on Postgres and SQLite (no JSON operators).
    A QUEUED run means a sync was requested and will execute; a second
    request while queued must return "in_progress" instead of duplicating.
    """
    cutoff = datetime.now(UTC) - SYNC_IN_PROGRESS_WINDOW
    res = await db.execute(
        select(SyncRun)
        .where(SyncRun.status.in_([SYNC_STATUS_QUEUED, SYNC_STATUS_RUNNING]))
        .order_by(SyncRun.started_at.desc())
        .limit(50)
    )
    for run in res.scalars().all():
        if _repo_run_key(run) != str(repo_id):
            continue
        started = run.started_at
        if started is not None and started.tzinfo is None:
            started = started.replace(tzinfo=UTC)
        if started is not None and started < cutoff:
            continue
        return run
    return None


async def _finalize_stale_repo_syncs(db: AsyncSession, repo_id: uuid.UUID) -> None:
    """Mark orphaned running sync rows for a repository as failed.

    A running row older than the in-progress window means the process died
    mid-sync (restart/crash). Best-effort: never raises.
    """
    try:
        cutoff = datetime.now(UTC) - SYNC_IN_PROGRESS_WINDOW
        res = await db.execute(
            select(SyncRun)
            .where(SyncRun.status == SYNC_STATUS_RUNNING)
            .order_by(SyncRun.started_at.desc())
            .limit(50)
        )
        for run in res.scalars().all():
            if _repo_run_key(run) != str(repo_id):
                continue
            started = run.started_at
            if started is not None and started.tzinfo is None:
                started = started.replace(tzinfo=UTC)
            if started is not None and started < cutoff:
                await record_sync_run(
                    db,
                    run.reason,
                    SYNC_STATUS_FAILED,
                    error="Sync process ended before completion (stale run).",
                    details={**(run.details or {}), "stale": True},
                    run_id=run.id,
                )
    except Exception as e:
        logger.warning(f"Failed to finalize stale sync rows for {repo_id}: {e}")


async def _background_sync_all(user_id: uuid.UUID) -> dict[str, Any]:
    """Run a full manual sync pass in the background (own DB session).

    Powers POST /sync-all and POST /refresh-installation so neither holds
    an HTTP request open past the 15s frontend timeout.
    """
    from app.db.session import AsyncSessionLocal as _SessionLocal

    try:
        async with _SessionLocal() as db:
            result = await repository_service.refresh_installation(db, user_id)
        logger.info(f"Background sync-all for user {user_id}: {result.get('status')}")
        return result
    except Exception as e:
        logger.error(f"Background sync-all failed for user {user_id}: {e}", exc_info=True)
        return {"status": "failed", "error": str(e)}


@router.post("/sync-all", response_model=dict, status_code=202)
async def sync_all_repositories(
    background_tasks: BackgroundTasks,
    current_user: User = Depends(get_current_user),
):
    """Start a full synchronization in the background (returns immediately).

    Delegates to the sync engine (manual reason): repositories added/updated/
    removed, PRs reconciled, missed reviews enqueued — with the same
    history-preserving semantics as the automatic recovery passes.
    Poll the repositories list (last_synced_at / last_sync) to observe
    completion; the run itself is recorded in sync_runs like every pass.
    """
    background_tasks.add_task(_background_sync_all, current_user.id)
    return {
        "status": "accepted",
        "message": "Full repository sync started in the background.",
    }


@router.post("/{repo_id}/sync", response_model=dict, status_code=202)
async def sync_repository(
    repo_id: str,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Start repository synchronization in the background (returns immediately).

    PR reconciliation itself is delegated to the sync engine, which fetches
    only open PRs (paginated), reconciles closed/merged states, isolates
    per-PR failures, and enqueues reviews exclusively for eligible open PRs.
    Poll the repository's `last_synced_at` / `sync_state` to observe
    completion — the sync survives browser refresh and is never duplicated:
    a second request while a sync is running returns "in_progress".
    """
    try:
        try:
            rid = uuid.UUID(repo_id)
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid repository ID")

        # Ownership is enforced in the query itself: a user must never be able
        # to trigger work (or consume GitHub installation credentials) for
        # another tenant's repository. A foreign repo is indistinguishable
        # from a missing one (404).
        repo = await _get_owned_repository(db, current_user, rid)
        if not repo:
            raise HTTPException(status_code=404, detail="Repository not found")
        if repo.source_kind == "local_fs":
            raise HTTPException(
                status_code=400,
                detail="GitHub synchronization is not available for local repositories.",
            )
        if repo.removed_at is not None:
            raise HTTPException(
                status_code=400,
                detail="Repository was removed from Revora. Re-add it by installing the GitHub App before syncing.",
            )

        # Get installation
        inst_result = await db.execute(
            select(Installation).where(Installation.id == repo.installation_id)
        )
        installation = inst_result.scalars().first()
        if not installation:
            raise HTTPException(
                status_code=404,
                detail="GitHub App Installation not found for this repository.",
            )

        # Fail fast when GitHub authentication is broken; the background
        # pass obtains its own installation token when it runs.
        try:
            await github_app_auth.get_installation_token(
                installation.installation_id
            )
        except GitHubAuthError as e:
            raise _installation_auth_http_exception(e) from e
        except Exception as e:
            raise HTTPException(
                status_code=503,
                detail=(
                    "Failed to authenticate with GitHub App: "
                    f"{sanitize_error_message(e)}"
                ),
            ) from e

        # Duplicate-sync guard (browser refresh / double-click safe): an
        # in-progress sync owns this repository, so do not schedule another.
        await _finalize_stale_repo_syncs(db, repo.id)
        active = await _find_active_repo_sync(db, repo.id)
        if active is not None:
            return {
                "status": "in_progress",
                "message": "Repository sync is already running in the background.",
                "run_id": str(active.id),
            }

        # Durable sync state: the running row lets the UI restore the active
        # sync after a browser refresh (GET /repositories → sync_state) and
        # is finalized by the background task on success/partial/failure.
        run = await record_sync_run(
            db,
            SYNC_REASON_MANUAL,
            SYNC_STATUS_RUNNING,
            triggered_by=current_user.id,
            details={"repo_id": str(repo.id), "full_name": repo.full_name},
        )

        # The heavy PR reconciliation runs in the background so the HTTP
        # request returns immediately regardless of PR count. Actual work is
        # delegated to the sync engine (open-only, paginated, per-PR error
        # isolation) instead of duplicating a long-running loop here.
        background_tasks.add_task(
            _background_single_repo_sync, repo.id, run.id, current_user.id
        )
        return {
            "status": "accepted",
            "message": "Repository sync started in the background.",
            "run_id": str(run.id),
        }

    except HTTPException:
        raise
    except Exception as e:
        print(f"Error starting repository sync: {e}")
        raise HTTPException(
            status_code=500,
            detail=f"Failed to start repository sync: {sanitize_error_message(e)}",
        )


async def _background_single_repo_sync(
    repo_id: uuid.UUID,
    run_id: uuid.UUID | None = None,
    user_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    """Reconcile one repository's PRs against GitHub (background task).

    Shares pagination, open-only review eligibility, closed/merged state
    reconciliation, per-PR error isolation, and idempotency with the
    startup/background/manual sync passes — so historically closed/merged
    PRs keep metadata-only treatment and never create Review,
    ReviewExecution, or ReviewJob rows.

    Acquires a per-repository advisory lock (pg_try_advisory_lock(hashtext(repo_id::text)))
    so this path never reconciles the same repository concurrently.
    Full installation-wide passes use a separate global lock and will skip
    repositories that are already being synced via their per-repo lock.
    Finalizes the sync_runs row created by the endpoint so the UI can
    restore/observe the sync after refresh.
    """
    from app.db.session import AsyncSessionLocal
    from app.services import sync_engine

    counts: dict[str, Any] = {
        "prs_found": 0,
        "prs_updated": 0,
        "jobs_enqueued": 0,
        "failures": {},
    }

    async def _finalize(status: str, error: str | None = None) -> None:
        if run_id is None:
            return
        try:
            async with AsyncSessionLocal() as adb:
                failures = dict(counts.get("failures", {}) or {})
                # Preserve the run's original reason (manual / webhook / login)
                # instead of overwriting it.
                reason_res = await adb.execute(
                    select(SyncRun.reason).where(SyncRun.id == run_id)
                )
                reason = reason_res.scalars().first() or SYNC_REASON_MANUAL
                await record_sync_run(
                    adb,
                    reason,
                    status,
                    counts={
                        "repo_count": 1,
                        "prs_found": counts.get("prs_found", 0),
                        "prs_updated": counts.get("prs_updated", 0),
                        "jobs_enqueued": counts.get("jobs_enqueued", 0),
                    },
                    error=error,
                    details=(
                        {**(await _run_details(adb)), "failures": failures}
                        if failures
                        else await _run_details(adb)
                    ),
                    triggered_by=user_id,
                    run_id=run_id,
                )
        except Exception as fe:
            logger.warning(f"Failed to finalize sync run {run_id}: {fe}")

    async def _run_details(adb) -> dict[str, Any]:
        try:
            res = await adb.execute(select(SyncRun).where(SyncRun.id == run_id))
            existing = res.scalars().first()
            return dict(existing.details or {}) if existing else {}
        except Exception:
            return {}

    try:
        async with AsyncSessionLocal() as db:
            # Acquire per-repository advisory lock to prevent concurrent syncs
            # of the same repository. Uses hashtext(repo_id::text) for the key.
            # If another sync for this repo is running, wait briefly then fail honestly.
            # We do NOT use the global full-pass lock; full passes will skip
            # repos with recent last_synced_at or detect contention via lock.
            repo_lock_key = f"hashtext('{repo_id}'::text)"
            locked = True
            from app.db.session import supports_advisory_locks

            if supports_advisory_locks(db):
                try:
                    locked = await db.scalar(
                        text(f"SELECT pg_try_advisory_lock({repo_lock_key})"),
                    )
                except Exception:
                    # Unknown backend: proceed without the lock, but make the
                    # session usable again first — a failed statement aborts the
                    # transaction and every later query would fail.
                    try:
                        await db.rollback()
                    except Exception:  # pragma: no cover - defensive
                        pass
                    locked = True

            if not locked:
                logger.warning(
                    f"Background sync could not acquire per-repo lock for repo {repo_id}; "
                    f"another sync for this repository is in progress"
                )
                await _finalize(
                    SYNC_STATUS_FAILED,
                    error="Could not acquire per-repository synchronization lock; another sync is in progress",
                )
                return counts

            try:
                repo_res = await db.execute(
                    select(Repository).where(Repository.id == repo_id)
                )
                repo = repo_res.scalars().first()
                if (
                    not repo
                    or repo.removed_at is not None
                    or not repo.reviews_enabled
                    or repo.is_archived
                ):
                    logger.info(
                        f"Background sync skipped for repo {repo_id}: unavailable"
                    )
                    await _finalize(SYNC_STATUS_SUCCESS)
                    return counts
                inst_res = await db.execute(
                    select(Installation).where(Installation.id == repo.installation_id)
                )
                inst = inst_res.scalars().first()
                if not inst or not inst.permissions_ok:
                    logger.info(
                        f"Background sync skipped for repo {repo_id}: installation not ready"
                    )
                    await _finalize(SYNC_STATUS_SUCCESS)
                    return counts

                headers = {
                    "Accept": "application/vnd.github+json",
                    "X-GitHub-Api-Version": "2022-11-28",
                }
                now = datetime.now(UTC)
                prs_found, prs_updated, jobs_enqueued = (
                    await sync_engine._sync_repository_prs(
                        db, repo, inst, headers, counts, now
                    )
                )
                counts["prs_found"] += prs_found
                counts["prs_updated"] += prs_updated
                counts["jobs_enqueued"] += jobs_enqueued
                repo.last_synced_at = now
                db.add(repo)
                await db.commit()
                logger.info(
                    f"Background sync for {repo.full_name}: {prs_found} open PR(s), "
                    f"{jobs_enqueued} job(s) enqueued, "
                    f"{len(counts['failures'])} failure(s)"
                )
                await _finalize(
                    SYNC_STATUS_PARTIAL if counts["failures"] else SYNC_STATUS_SUCCESS,
                    error=(
                        "; ".join(
                            f"{k}: {v}"
                            for k, v in list(counts["failures"].items())[:5]
                        )
                        or None
                    ),
                )
            finally:
                # Release the session-level advisory lock. On PostgreSQL an
                # aborted transaction makes pg_advisory_unlock fail, so roll
                # back first and retry once; shield the unlock from
                # cancellation; log failures loudly instead of swallowing.
                # SQLite ignores rollback since it doesn't support advisory
                # locks and its tests still need the session intact.
                try:
                    await asyncio.shield(
                        db.execute(text(f"SELECT pg_advisory_unlock({repo_lock_key})"))
                    )
                except Exception as unlock_exc:
                    if getattr(getattr(db, "bind", None), "dialect", None).name == "postgresql":
                        try:
                            await db.rollback()
                        except Exception as rb_exc:
                            logger.warning(f"Per-repo sync rollback before lock release failed: {rb_exc}")
                        try:
                            await asyncio.shield(
                                db.execute(text(f"SELECT pg_advisory_unlock({repo_lock_key})"))
                            )
                        except Exception as retry_exc:
                            logger.warning(
                                f"Per-repo advisory lock release failed for repo {repo_id}: {retry_exc}"
                            )
                    else:
                        logger.warning(
                            f"Per-repo advisory lock unlock not supported or failed for repo {repo_id}: {unlock_exc}"
                        )
    except Exception as e:
        logger.error(
            f"Background repository sync failed for {repo_id}: {e}", exc_info=True
        )
        counts["failures"][str(repo_id)] = sanitize_error_message(
            f"{type(e).__name__}: {e}"
        )
        await _finalize(SYNC_STATUS_FAILED, error=sanitize_error_message(e))
    return counts


async def _background_single_repo_sync_with_retry(
    repo_id: uuid.UUID,
    run_id: uuid.UUID,
    user_id: uuid.UUID | None,
    max_retries: int = 3,
) -> None:
    """Execute background sync with retry on lock contention.

    If the per-repo lock is unavailable (another sync for this repo is running),
    wait with exponential backoff and retry. After max_retries, finalize as FAILED.
    """
    from app.db.session import AsyncSessionLocal as _SessionLocal

    for attempt in range(max_retries):
        try:
            await _background_single_repo_sync(repo_id, run_id, user_id)
            return  # Success
        except Exception as e:
            # Check if it's a lock contention error by checking the sync run status
            async with _SessionLocal() as db:
                run = await db.execute(select(SyncRun).where(SyncRun.id == run_id))
                run = run.scalars().first()
                if run and run.status == SYNC_STATUS_FAILED:
                    # Already finalized as failed by _background_single_repo_sync
                    return

            if attempt == max_retries - 1:
                # Final attempt failed - finalize as FAILED
                logger.error(
                    f"Background sync for repo {repo_id} failed after {max_retries} retries: {e}"
                )
                async with _SessionLocal() as db:
                    await record_sync_run(
                        db,
                        SYNC_REASON_MANUAL,
                        SYNC_STATUS_FAILED,
                        error=f"Max retries exceeded: {e}",
                        run_id=run_id,
                    )
                return
            # Exponential backoff
            await asyncio.sleep(2 ** attempt)


async def _process_queued_sync(run_id: uuid.UUID, user_id: uuid.UUID | None) -> None:
    """Pick up a QUEUED sync run, transition to RUNNING, and execute with retries.

    This replaces the fire-and-forget asyncio.create_task pattern with a
    durable queue backed by sync_runs. The QUEUED run survives backend restarts
    and is picked up by startup recovery.
    """
    from app.db.session import AsyncSessionLocal as _SessionLocal2

    async with _SessionLocal2() as db:
        run = await db.execute(select(SyncRun).where(SyncRun.id == run_id))
        run = run.scalars().first()
        if not run or run.status != SYNC_STATUS_QUEUED:
            return  # Already picked up, cancelled, or not queued

        repo_id = uuid.UUID(run.details["repo_id"])

        # Transition to RUNNING
        await record_sync_run(db, run.reason, SYNC_STATUS_RUNNING, run_id=run_id)

    # Execute with retry logic (handles lock contention)
    await _background_single_repo_sync_with_retry(repo_id, run_id, user_id)


# --- GitHub Stats Proxy ---


@router.get("/{repo_id}/github-stats", response_model=dict[str, Any])
async def get_repo_github_stats(
    repo_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Fetch live GitHub stats (stars, forks, issues, contributors, avatar) for a repository.

    This proxies the GitHub API request using the secure installation token
    so the frontend never needs a personal access token.
    """
    try:
        rid = uuid.UUID(repo_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid repository ID")

    repo = await _get_owned_repository(db, current_user, rid)
    if not repo:
        raise HTTPException(status_code=404, detail="Repository not found")
    if repo.source_kind == "local_fs":
        raise HTTPException(
            status_code=400,
            detail="GitHub statistics are not available for local repositories.",
        )

    installations_result = await db.execute(
        select(Installation).where(Installation.user_id == current_user.id)
    )
    installations = installations_result.scalars().all()
    inst = next((i for i in installations if i.id == repo.installation_id), None)
    if not inst:
        raise HTTPException(status_code=404, detail="Installation not found")

    parts = repo.full_name.split("/")
    if len(parts) != 2:
        raise HTTPException(status_code=400, detail="Invalid repository full name format.")
    owner, repo_name = parts

    try:
        token = await github_app_auth.get_installation_token(inst.installation_id)
    except GitHubAuthError as e:
        raise _installation_auth_http_exception(e) from e
    except Exception as e:
        raise HTTPException(
            status_code=503,
            detail=(
                "Failed to authenticate with GitHub App: "
                f"{sanitize_error_message(e)}"
            ),
        ) from e

    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }

    async with httpx.AsyncClient(timeout=10.0) as client:
        # Fetch main repo data
        repo_res = await client.get(
            f"https://api.github.com/repos/{owner}/{repo_name}",
            headers=headers,
        )
        if not repo_res.is_success:
            raise HTTPException(status_code=502, detail="Failed to fetch repository data from GitHub.")

        gh_data = repo_res.json()

        # Fetch contributor count using pagination trick (HEAD with per_page=1 then parse Link header)
        contrib_res = await client.get(
            f"https://api.github.com/repos/{owner}/{repo_name}/contributors?per_page=1&anon=true",
            headers=headers,
        )
        contributors = 0
        if contrib_res.is_success:
            link_header = contrib_res.headers.get("link", "")
            if 'rel="last"' in link_header:
                # Extract page number from link header: ...<url?page=N>; rel="last"
                import re
                match = re.search(r'[?&]page=(\d+)[^>]*>;\s*rel="last"', link_header)
                if match:
                    contributors = int(match.group(1))
            else:
                # If there's no "last" link, all contributors fit on one page
                contrib_list = contrib_res.json()
                if isinstance(contrib_list, list):
                    contributors = len(contrib_list)

        return {
            "stars": gh_data.get("stargazers_count", 0),
            "forks": gh_data.get("forks_count", 0),
            "open_issues": gh_data.get("open_issues_count", 0),
            "contributors": contributors,
            "owner_avatar_url": gh_data.get("owner", {}).get("avatar_url", None),
            "homepage": gh_data.get("homepage") or None,
            "topics": gh_data.get("topics", []),
            "watchers": gh_data.get("watchers_count", 0),
        }


# --- Repository Model Configuration ---


class RepoConfigUpdate(BaseModel):
    assigned_provider: str | None = None
    assigned_model: str | None = None
    assigned_key_id: str | None = None
    reviews_enabled: bool | None = None
    fallback_enabled: bool | None = None


# PROVIDER_MODELS is now dynamically queried via ModelDiscoveryEngine.


@router.get("/available-models", response_model=dict[str, list[dict[str, Any]]])
async def get_available_models(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Return live LLM models available from the user's actual API keys by querying each provider endpoint."""
    import logging as _logging

    from cryptography.fernet import InvalidToken

    from app.ai.discovery.engine import (
        SYNCED_CATALOGUE_PROVIDERS,
        discovery_engine,
    )
    from app.core.security import encryption_service
    from app.services.model_discovery import model_discovery_engine
    from app.services.model_overrides import model_overrides_service

    logger = _logging.getLogger(__name__)

    api_keys_list = await api_key_service.get_all_for_user(db, current_user.id)
    # Build a dict of provider -> decrypted api key (usable keys only).
    # Provider-status filter (C1): blocked providers never contribute models.
    from app.services.provider_registry import provider_registry_service

    usable_providers = {
        p.name.lower()
        for p in await provider_registry_service.get_usable(db)
    }
    disabled_overrides = await model_overrides_service.get_disabled_map(db)

    # Standard providers accept one credential; OpenAI-compatible endpoints
    # are user-owned and must be probed individually because each row carries
    # its own base URL and catalogue.
    provider_targets: dict[str, list[tuple[str, str | None]]] = {}
    for key_obj in api_keys_list:
        if key_obj.is_valid and key_obj.is_enabled:
            provider = key_obj.provider.lower()
            if provider not in usable_providers:
                continue
            if provider == "openai_compatible":
                if not key_obj.base_url:
                    continue
                if key_obj.encrypted_key:
                    try:
                        raw_key = encryption_service.decrypt(key_obj.encrypted_key)
                    except InvalidToken as exc:
                        # A credential that cannot be decrypted cannot be probed;
                        # log the reason without the key material or its path.
                        logger.warning(
                            "skipping undecryptable openai_compatible credential: %s",
                            type(exc).__name__,
                        )
                        continue
                else:
                    # Local OpenAI-compatible servers commonly run without
                    # authentication; the empty credential is not an error.
                    raw_key = ""
                provider_targets.setdefault(provider, []).append(
                    (raw_key, key_obj.base_url)
                )
                continue
            try:
                raw_key = encryption_service.decrypt(key_obj.encrypted_key)
            except InvalidToken as exc:
                logger.warning(
                    "skipping undecryptable %s credential: %s",
                    provider,
                    type(exc).__name__,
                )
                continue
            if provider not in provider_targets:
                provider_targets[provider] = [(raw_key, None)]

    # Probe every provider concurrently: each branch is an independent external
    # HTTP round-trip, so the endpoint costs the slowest provider instead of the
    # sum of all. The DB session is only touched before the gather (and by the
    # synced-catalogue branch, one task at a time), never by concurrent tasks
    # at once.
    catalogue_lock = asyncio.Lock()

    async def _probe(
        provider: str, raw_key: str, base_url: str | None
    ) -> tuple[str, list[dict[str, Any]]] | None:
        try:
            if provider in SYNCED_CATALOGUE_PROVIDERS:
                # Ensure the models are synced using our dynamic engine
                async with catalogue_lock:
                    try:
                        db_models = await discovery_engine.sync_provider_models(db, provider, force=False)
                    except Exception:
                        db_models = await discovery_engine.get_cached_models(db, provider)

                models = [
                    {
                        "model_name": m.model_id,
                        "canonical_model_name": m.model_id,
                        "accessible": True,
                        "deprecated": False,
                        "preview": False,
                        "enterprise_only": False,
                        "metadata": {"description": m.description, "context_window": m.context_window, "is_free": m.is_free}
                    }
                    for m in db_models
                ]
            else:
                models = await model_discovery_engine.get_available_models(
                    provider, raw_key, base_url=base_url
                )

            blocked = disabled_overrides.get(provider, set())
            for model in models or []:
                model_name = (
                    model.get("canonical_model_name")
                    or model.get("model_name")
                    or model.get("model")
                )
                model["admin_disabled"] = model_name in blocked
            if models:
                return provider, sorted(models, key=lambda x: x["model_name"])
        except Exception as e:
            logger.warning(f"Live model fetch failed for provider '{provider}': {e}")
        return None

    probe_results = await asyncio.gather(
        *(
            _probe(provider, raw_key, base_url)
            for provider, targets in provider_targets.items()
            for raw_key, base_url in targets
        )
    )
    available: dict[str, list[dict[str, Any]]] = {}
    for result in probe_results:
        if result is None:
            continue
        provider, models = result
        merged = available.setdefault(provider, [])
        seen = {item.get("model_name") for item in merged}
        for model in models:
            if model.get("model_name") not in seen:
                merged.append(model)
                seen.add(model.get("model_name"))
        merged.sort(key=lambda item: item["model_name"])

    # Managed providers (kLLM, kLLM Cloud) have no user key: their catalogue
    # comes from the server-side readiness projection and includes
    # administrator-approved models. Each managed provider reads from its own
    # source: kLLM Cloud options come from the cloud snapshot/approval gate and
    # must never be served from local kLLM readiness.
    from app.core.config import settings as _settings
    from app.services import kllm_cloud_service

    if _settings.KLLM_ENABLED or _settings.KLLM_CLOUD_ENABLED:
        from app.services import kllm_service

        for provider in await provider_registry_service.get_usable(db):
            if not provider.is_managed:
                continue
            try:
                if provider.slug == kllm_cloud_service.PROVIDER_SLUG:
                    if not _settings.KLLM_CLOUD_ENABLED:
                        continue
                    managed_models = await kllm_cloud_service.model_options(
                        db, surface="review"
                    )
                else:
                    if not _settings.KLLM_ENABLED:
                        continue
                    managed_models = await kllm_service.get_model_options(db)
            except Exception as exc:
                logger.warning(
                    "managed catalogue unavailable for %s: %s",
                    provider.slug,
                    type(exc).__name__,
                )
                continue
            blocked = disabled_overrides.get(provider.name, set()) | (
                disabled_overrides.get(provider.slug, set())
            )
            for model in managed_models:
                model["admin_disabled"] = model["model_name"] in blocked
            if managed_models:
                available[provider.name] = sorted(
                    managed_models, key=lambda x: x["model_name"]
                )

    return available


@router.patch("/{repo_id}/config", response_model=dict[str, Any])
async def update_repository_config(
    repo_id: str,
    config: RepoConfigUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _: None = Depends(require_feature("routing_mapping")),
):
    """Update repository model configuration and review settings."""
    try:
        rid = uuid.UUID(repo_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid repository ID")

    # Ownership is checked before any provider or review state is touched.
    repo = await _get_owned_repository(db, current_user, rid)
    if not repo:
        raise HTTPException(status_code=404, detail="Repository not found")

    # Check if a review is currently pending or running for this repo
    pr_ids_check = await db.execute(
        select(PullRequest.id).where(PullRequest.repo_id == repo.id)
    )
    existing_pr_ids = [r[0] for r in pr_ids_check.all()]
    if existing_pr_ids:
        active_rev_check = await db.execute(
            select(Review.status).where(
                Review.pr_id.in_(existing_pr_ids),
                Review.status.in_(["queued", "pending", "running"]),
            )
        )
        active_status = active_rev_check.scalars().first()
        if active_status:
            raise HTTPException(
                status_code=400,
                detail=f"Model configuration is locked while a Pull Request review is currently {active_status}. Please wait until the review completes.",
            )

    # Phase 4: blocked providers cannot be mapped (additive — zero-state
    # flows unchanged); checked before model discovery so no provider API
    # call is made for a disabled provider.
    provider_row = None
    if config.assigned_provider is not None:
        usable, provider_row = await provider_registry_service.usability(
            db, config.assigned_provider
        )
        if not usable:
            detail = (
                provider_row.status_message
                if provider_row is not None and provider_row.status_message
                else f"Provider '{config.assigned_provider}' is not available for new mappings."
            )
            raise HTTPException(status_code=400, detail=detail)
    else:
        # Partial update (model only): resolve the currently mapped provider so
        # a managed mapping is validated the same way.
        current_provider = (repo.settings or {}).get("assigned_provider")
        if current_provider:
            _, provider_row = await provider_registry_service.usability(
                db, current_provider
            )

    is_managed = bool(provider_row is not None and provider_row.is_managed)

    if is_managed:
        # Managed providers never use a user key. Each one is validated against
        # the catalogue that actually serves it: kLLM Cloud models are
        # namespaced ('kllm-cloud:<model>') and only the cloud relay knows them,
        # so they must never be checked against local kLLM readiness. The cloud
        # gate also owns approval and the per-surface (Chat/Review) flag, so a
        # model an administrator disabled, left unapproved, or turned off for
        # Reviews cannot be saved. Local kLLM keeps its existing readiness and
        # review-demand loading policy. Never substitute another model.
        if config.assigned_model is not None:
            from app.services import kllm_cloud_service

            if provider_row.slug == kllm_cloud_service.PROVIDER_SLUG:
                try:
                    await kllm_cloud_service.ensure_model_ready(
                        db, config.assigned_model, surface="review"
                    )
                except kllm_cloud_service.KllmCloudError as exc:
                    raise HTTPException(status_code=400, detail=exc.message) from exc
            else:
                from app.services.kllm_service import KllmError, ensure_model_selectable

                try:
                    await ensure_model_selectable(db, config.assigned_model)
                except KllmError as exc:
                    raise HTTPException(status_code=400, detail=exc.message) from exc

    # Validate model if assigned_model and assigned_key_id are provided
    elif config.assigned_provider and config.assigned_model and config.assigned_key_id:
        from app.ai.discovery.engine import (
            SYNCED_CATALOGUE_PROVIDERS,
            discovery_engine,
        )
        from app.core.security import encryption_service
        from app.services.model_discovery import model_discovery_engine

        # Get the API key to validate access
        db_key = await api_key_service.get_by_id(db, uuid.UUID(config.assigned_key_id))
        if (
            db_key is None
            or str(db_key.user_id) != str(current_user.id)
            or not db_key.is_valid
            or not db_key.is_enabled
        ):
            raise HTTPException(status_code=400, detail="Invalid API key selected.")

        try:
            raw_key = encryption_service.decrypt(db_key.encrypted_key)
        except Exception:
            raise HTTPException(status_code=500, detail="Failed to decrypt API key.")

        # Allow deprecated assignment? Let's check if the model exists and is accessible.
        if config.assigned_provider in SYNCED_CATALOGUE_PROVIDERS:
            db_models = await discovery_engine.get_cached_models(db, config.assigned_provider)
            models = [
                {
                    "model_name": m.model_id,
                    "canonical_model_name": m.model_id,
                    "accessible": True,
                }
                for m in db_models
            ]
        else:
            endpoint_kwargs = (
                {"base_url": db_key.base_url} if db_key.base_url else {}
            )
            try:
                models = await model_discovery_engine.get_available_models(
                    config.assigned_provider,
                    raw_key,
                    **endpoint_kwargs,
                )
            except Exception:
                # Discovery now raises typed errors (auth/busy/unavailable)
                # instead of returning []. Surface as 400 so model assignment
                # validation keeps its previous user-facing contract.
                raise HTTPException(
                    status_code=400,
                    detail=f"Model '{config.assigned_model}' could not be verified with the selected API key.",
                )
        target_model = next(
            (
                m
                for m in models
                if m["canonical_model_name"] == config.assigned_model
                or m.get("model_name") == config.assigned_model
            ),
            None,
        )

        if not target_model:
            raise HTTPException(
                status_code=400,
                detail=f"Model '{config.assigned_model}' not found in provider's available models.",
            )
        if not target_model["accessible"]:
            raise HTTPException(
                status_code=400,
                detail=f"Model '{config.assigned_model}' is currently inaccessible with your API key.",
            )
        from app.services.model_overrides import model_overrides_service

        if await model_overrides_service.is_model_disabled(
            db, config.assigned_provider, config.assigned_model
        ):
            raise HTTPException(
                status_code=400,
                detail=f"Model '{config.assigned_model}' is temporarily disabled by admin.",
            )

    # Update fields
    if config.reviews_enabled is not None:
        repo.reviews_enabled = config.reviews_enabled

    settings = dict(repo.settings or {})
    if config.assigned_provider is not None:
        settings["assigned_provider"] = config.assigned_provider
    if config.assigned_model is not None:
        settings["assigned_model"] = config.assigned_model
    if config.assigned_key_id is not None:
        settings["assigned_key_id"] = config.assigned_key_id
    if is_managed:
        # A managed mapping has no user key; drop any stale reference.
        settings["assigned_key_id"] = None
    if config.fallback_enabled is not None:
        settings["fallback_enabled"] = bool(config.fallback_enabled)
    repo.settings = settings

    db.add(repo)
    await db.commit()
    await db.refresh(repo)

    # Keep the local workspace mirror in step with the mapping that was saved.
    if getattr(repo, "source_kind", None) == "local_fs":
        _remember_local_repository(repo)

    # Count reviews
    pr_ids_result = await db.execute(
        select(PullRequest.id).where(PullRequest.repo_id == repo.id)
    )
    pr_ids = [r[0] for r in pr_ids_result.all()]
    total_reviews = 0
    if pr_ids:
        count_result = await db.execute(
            select(func.count(Review.id)).where(Review.pr_id.in_(pr_ids))
        )
        total_reviews = count_result.scalar() or 0

    return {
        "id": str(repo.id),
        "name": repo.name,
        "full_name": repo.full_name,
        "description": repo.description,
        "language": repo.language,
        "is_private": repo.is_private,
        "reviews_enabled": repo.reviews_enabled,
        "fallback_enabled": bool((repo.settings or {}).get("fallback_enabled", False)),
        "total_reviews": total_reviews,
        "last_synced_at": (
            repo.last_synced_at.isoformat() if repo.last_synced_at else None
        ),
        "settings": repo.settings or {},
    }


# --- Repository Lifecycle Endpoints ---


@router.post("/refresh-installation", response_model=dict, status_code=202)
async def refresh_installation(
    background_tasks: BackgroundTasks,
    current_user: User = Depends(get_current_user),
):
    """Refresh all repositories from GitHub App installation (background).

    Same background full sync as POST /sync-all: compares local database
    against GitHub and marks new/removed/updated repos. Preserves review
    history and audit logs. Returns immediately to stay under the frontend
    HTTP timeout.
    """
    background_tasks.add_task(_background_sync_all, current_user.id)
    return {
        "status": "accepted",
        "message": "Installation refresh started in the background.",
    }


@router.get("/sync-runs", response_model=list[dict[str, Any]])
async def list_sync_runs(
    limit: int = Query(50, ge=1, le=200),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Recent synchronization passes triggered by this user (audit trail).

    Only the caller's own runs are returned. System-wide passes (startup /
    background / recovery) aggregate every tenant's repositories and failure
    details, so exposing them to authenticated users would leak other
    tenants' repository names and activity.
    """
    runs_result = await db.execute(
        select(SyncRun)
        .where(SyncRun.triggered_by == current_user.id)
        .order_by(SyncRun.started_at.desc())
        .limit(limit)
    )
    runs = runs_result.scalars().all()

    return [
        {
            "id": str(run.id),
            "reason": run.reason,
            "status": run.status,
            "started_at": run.started_at.isoformat() if run.started_at else None,
            "completed_at": run.completed_at.isoformat() if run.completed_at else None,
            "error": run.error,
            "repo_count": run.repo_count,
            "repos_added": run.repos_added,
            "repos_updated": run.repos_updated,
            "repos_removed": run.repos_removed,
            "repos_failed": run.repos_failed,
            "prs_found": run.prs_found,
            "prs_updated": run.prs_updated,
            "jobs_enqueued": run.jobs_enqueued,
            "details": run.details,
        }
        for run in runs
    ]


@router.get("/{repo_id}/status", response_model=dict)
async def get_repository_status(
    repo_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Get detailed status for a repository including GitHub state."""
    try:
        rid = uuid.UUID(repo_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid repository ID")

    try:
        result = await repository_service.get_repository_status(
            db, rid, current_user.id
        )
        return result
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=f"Failed to get repository status: {sanitize_error_message(e)}",
        )
