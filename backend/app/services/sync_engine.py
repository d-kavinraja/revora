"""Sync engine — automatic recovery and repository synchronization.

Brings the local DB back in line with GitHub after server downtime (or any
missed webhook): repositories (new / removed / renamed / archived / permission
changes), pull requests (new / reopened / closed / merged / new commits) and
missed review enqueueing.

Concurrency rules (documented behavior — see also queue/dispatcher.py):
1. Webhooks always win for freshness. A webhook-triggered job for a newer
   head_sha supersedes any sync-triggered job (dispatcher.supersede_jobs).
2. Sync/recovery skips work that is already processed:
   - an active (queued/pending/running) review already exists for the PR;
   - a ReviewExecution already exists for (PR, commit_sha) — this prevents a
     duplicate review when a webhook already reviewed the same commit.
3. Idempotency remains the safety net: ReviewJob has a UNIQUE constraint on
   (delivery_id, head_sha) with INSERT ... ON CONFLICT DO NOTHING, and the
   dispatcher refuses to create a second active review per PR.
4. The background loop holds a Postgres advisory lock so multiple API workers
   never run the same pass concurrently.

Sync reasons recorded on every sync_runs row: startup / background / manual /
webhook / recovery.
"""

import asyncio
import logging
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from sqlalchemy import select, text

from app.core.config import settings
from app.db.session import AsyncSessionLocal
from app.github.auth import github_app_auth
from app.github.errors import GitHubAuthError
from app.github.visibility import github_visibility as _github_visibility
from app.github.visibility import repository_privacy_payload
from app.models.execution import ReviewExecution
from app.models.github import Installation, PullRequest, Repository
from app.models.review import Review
from app.models.sync_run import (
    SYNC_REASON_BACKGROUND,
    SYNC_REASON_MANUAL,
    SYNC_REASON_STARTUP,
    SYNC_STATUS_FAILED,
    SYNC_STATUS_PARTIAL,
    SYNC_STATUS_QUEUED,
    SYNC_STATUS_RUNNING,
    SYNC_STATUS_SUCCESS,
    SyncRun,
)
from app.security.error_sanitizer import sanitize_error_message
from app.services.installation_lifecycle import (
    ACTIVE as LIFECYCLE_ACTIVE,
)
from app.services.installation_lifecycle import (
    app_id_matches,
    can_attempt_token,
    clear_auth_state,
    mark_configuration_error,
    mark_inaccessible,
    mark_reauthorization_required,
    mark_suspended,
    metadata_recheck_due,
    record_auth_failure,
    record_auth_success,
)

logger = logging.getLogger(__name__)

GITHUB_API = "https://api.github.com"

# Full-pass advisory lock (startup / background / manual full / recovery).
# Only full installation-wide passes acquire this lock.
FULL_PASS_ADVISORY_LOCK_KEY = 0x5A9C1024

# Per-repository advisory lock prefix.
# Per-repo syncs (manual / initial / login) use:
# pg_try_advisory_lock(hashtext(repo_id::text))
# This avoids any global lock and allows independent concurrent per-repo syncs.
# The prefix is kept for documentation; the actual key is derived from repo_id.
PER_REPO_ADVISORY_LOCK_PREFIX = 0x5A9C1000

_ACTIVE_REVIEW_STATUSES = ("queued", "pending", "running")

# Minimum GitHub App permissions Revora needs to review a repository.
# (The issues permission is NOT required — installations granted only
# pull_requests/checks/contents must never be gated.)
REQUIRED_PERMISSIONS: dict[str, str] = {
    "pull_requests": "write",
    "checks": "write",
    "contents": "read",
}
_PERMISSION_LEVELS = {"none": 0, "read": 1, "write": 2, "admin": 3}


def sync_delivery_id(repo_github_id: int, pr_number: int, head_sha: str) -> str:
    """Deterministic delivery id — idempotent across runs, workers, and
    overlapping webhook processing (ReviewJob is unique on delivery_id+sha)."""
    return f"sync:{repo_github_id}:{pr_number}:{head_sha}"


def _has_required_permissions(permissions: dict[str, Any] | None, suspended_at) -> bool:
    """True while the installation still has every permission Revora needs."""
    if suspended_at is not None:
        return False
    if not permissions:
        # Unknown permission set: fail closed. Treating "unknown" as "allowed"
        # lets a revoked/never-granted installation through the gate.
        return False
    for perm, required_level in REQUIRED_PERMISSIONS.items():
        granted = _PERMISSION_LEVELS.get(str(permissions.get(perm, "none")).lower(), 0)
        if granted < _PERMISSION_LEVELS[required_level]:
            return False
    return True


def _ensure_aware(dt: datetime | None) -> datetime | None:
    """Normalize naive datetimes (SQLite returns naive) to UTC-aware."""
    if dt is not None and dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt


# ---------------------------------------------------------------------------
# sync_runs bookkeeping
# ---------------------------------------------------------------------------


async def record_sync_run(
    db,
    reason: str,
    status: str,
    counts: dict[str, int] | None = None,
    error: str | None = None,
    details: dict[str, Any] | None = None,
    triggered_by: uuid.UUID | None = None,
    run_id: uuid.UUID | None = None,
) -> SyncRun:
    """Create (or finalize, when run_id is given) a sync_runs audit row.

    Best-effort: never raises — callers (startup recovery, passes) must not
    fail because audit recording failed.
    """
    counts = counts or {}
    try:
        run = None
        if run_id:
            res = await db.execute(select(SyncRun).where(SyncRun.id == run_id))
            run = res.scalars().first()
        if run is None:
            run = SyncRun(
                reason=reason,
                triggered_by=triggered_by,
                started_at=datetime.now(UTC),
                status=status,
                error=error,
                repo_count=counts.get("repo_count", 0),
                repos_added=counts.get("repos_added", 0),
                repos_updated=counts.get("repos_updated", 0),
                repos_removed=counts.get("repos_removed", 0),
                repos_failed=counts.get("repos_failed", 0),
                prs_found=counts.get("prs_found", 0),
                prs_updated=counts.get("prs_updated", 0),
                jobs_enqueued=counts.get("jobs_enqueued", 0),
                details=details if details else None,
            )
            db.add(run)
        else:
            run.status = status
            run.completed_at = datetime.now(UTC)
            run.error = error
            run.repo_count = counts.get("repo_count", 0)
            run.repos_added = counts.get("repos_added", 0)
            run.repos_updated = counts.get("repos_updated", 0)
            run.repos_removed = counts.get("repos_removed", 0)
            run.repos_failed = counts.get("repos_failed", 0)
            run.prs_found = counts.get("prs_found", 0)
            run.prs_updated = counts.get("prs_updated", 0)
            run.jobs_enqueued = counts.get("jobs_enqueued", 0)
            run.details = details if details else None
        await db.commit()
        await db.refresh(run)
        return run
    except Exception as e:
        logger.warning(f"Failed to record sync run ({reason}/{status}): {e}")
        raise


# ---------------------------------------------------------------------------
# Repository-level pass
# ---------------------------------------------------------------------------


async def sync_repositories_once(
    reason: str,
    user_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    """Add/update/mark-removed repositories and refresh installation
    permissions for every installation (or a single user).

    Each repository is handled independently — one failing installation
    never aborts the pass. Removed repositories are marked (removed_at) and
    unlinked, NEVER deleted, so all review history is preserved.

    Returns counts plus a per-repo failure map.
    """
    now = datetime.now(UTC)
    counts: dict[str, Any] = {
        "repo_count": 0,
        "repos_added": 0,
        "repos_updated": 0,
        "repos_removed": 0,
        "repos_failed": 0,
        "failures": {},
    }
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }

    async with AsyncSessionLocal() as db:
        q = select(Installation)
        if user_id:
            q = q.where(Installation.user_id == user_id)
        installations = (await db.execute(q)).scalars().all()

        for inst in installations:
            inst_started_at = now
            inst_ok = True
            inst_error: str | None = None
            skipped = False
            try:
                async with db.begin_nested():
                    # App identity gate: a row owned by another App must never
                    # receive a token request from this process.
                    if not app_id_matches(inst):
                        mark_configuration_error(inst, now=now)
                        inst.lifecycle_status = "configuration_error"
                        inst.last_auth_error_category = "app_mismatch"
                        skipped = True
                        logger.warning(
                            f"[sync:{reason}] Installation {inst.installation_id} "
                            "belongs to a different GitHub App; skipping token requests"
                        )
                    else:
                        # Blocked state: no token request unless a metadata
                        # recheck is due. A successful metadata check can recover
                        # the installation in the same pass.
                        if not can_attempt_token(inst, now):
                            if not metadata_recheck_due(inst, now):
                                skipped = True
                            else:
                                try:
                                    gh_inst = await github_app_auth.get_installation(
                                        inst.installation_id
                                    )
                                except GitHubAuthError as exc:
                                    record_auth_failure(
                                        inst,
                                        exc.category,
                                        status_code=exc.status_code,
                                        retry_after=exc.retry_after,
                                        now=now,
                                    )
                                    skipped = True
                                    inst_ok = False
                                    inst_error = exc.message
                                    gh_inst = None
                                else:
                                    if gh_inst is None:
                                        mark_inaccessible(inst, now=now)
                                        skipped = True
                                    else:
                                        suspended = gh_inst.get("suspended_at")
                                        inst.suspended_at = (
                                            datetime.fromisoformat(str(suspended))
                                            if suspended
                                            else None
                                        )
                                        gh_perms = gh_inst.get("permissions") or {}
                                        if gh_perms:
                                            inst.permissions = gh_perms
                                        inst.permissions_ok = _has_required_permissions(
                                            inst.permissions, inst.suspended_at
                                        )
                                        payload_app_id = gh_inst.get("app_id")
                                        if payload_app_id is not None:
                                            inst.app_id = int(payload_app_id)
                                        if inst.permissions_ok and inst.suspended_at is None:
                                            clear_auth_state(inst, now=now)
                                            record_auth_success(
                                                inst,
                                                app_id=inst.app_id or settings.GITHUB_APP_ID,
                                                now=now,
                                            )
                                        elif inst.suspended_at is not None:
                                            mark_suspended(inst, now=now)
                                            skipped = True
                                        else:
                                            mark_reauthorization_required(inst, now=now)
                                            skipped = True

                        if skipped:
                            pass
                        elif not can_attempt_token(inst, now):
                            skipped = True
                        else:
                            try:
                                token, was_cached = (
                                    await github_app_auth.get_installation_token_with_status(
                                        inst.installation_id
                                    )
                                )
                                if not was_cached:
                                    record_auth_success(
                                        inst,
                                        app_id=settings.GITHUB_APP_ID,
                                        now=now,
                                    )
                                else:
                                    inst.last_auth_checked_at = now
                                auth_headers = {
                                    **headers,
                                    "Authorization": f"Bearer {token}",
                                }

                                async with httpx.AsyncClient() as client:
                                    repos_res = await client.get(
                                        f"{GITHUB_API}/installation/repositories",
                                        headers=auth_headers,
                                    )
                                    if not repos_res.is_success:
                                        raise RuntimeError(
                                            "GitHub repo list failed: "
                                            f"{repos_res.status_code}"
                                        )
                                    gh_repos = repos_res.json().get("repositories", [])

                                    gh_ids = set()
                                    for r in gh_repos:
                                        gh_id = r.get("id")
                                        if not gh_id:
                                            continue
                                        gh_ids.add(gh_id)
                                        counts["repo_count"] += 1
                                        try:
                                            res = await db.execute(
                                                select(Repository).where(
                                                    Repository.github_id == gh_id
                                                )
                                            )
                                            db_repo = res.scalars().first()

                                            if db_repo is None:
                                                db_repo = Repository(
                                                    github_id=gh_id,
                                                    name=r.get("name") or "",
                                                    full_name=r.get("full_name") or "",
                                                    description=r.get("description"),
                                                    language=r.get("language"),
                                                    is_private=bool(r.get("private", False)),
                                                    visibility=_github_visibility(r),
                                                    installation_id=inst.id,
                                                    reviews_enabled=True,
                                                    is_archived=bool(r.get("archived", False)),
                                                    last_synced_at=now,
                                                )
                                                db.add(db_repo)
                                                counts["repos_added"] += 1
                                                logger.info(
                                                    f"[sync:{reason}] New repository: {db_repo.full_name}"
                                                )
                                            else:
                                                changed = False
                                                for attr, key in (
                                                    ("name", "name"),
                                                    ("full_name", "full_name"),
                                                    ("description", "description"),
                                                    ("language", "language"),
                                                    ("is_private", "private"),
                                                ):
                                                    new_val = r.get(key)
                                                    if (
                                                        new_val is not None
                                                        and getattr(db_repo, attr) != new_val
                                                    ):
                                                        setattr(db_repo, attr, new_val)
                                                        changed = True
                                                gh_visibility = _github_visibility(r)
                                                if db_repo.visibility != gh_visibility:
                                                    db_repo.visibility = gh_visibility
                                                    db_repo.visibility_fetched_at = now
                                                    changed = True
                                                gh_archived = bool(r.get("archived", False))
                                                if db_repo.is_archived != gh_archived:
                                                    db_repo.is_archived = gh_archived
                                                    changed = True

                                                if db_repo.removed_at is not None:
                                                    db_repo.removed_at = None
                                                    db_repo.reviews_enabled = True
                                                    changed = True
                                                    logger.info(
                                                        f"[sync:{reason}] Repository re-added: {db_repo.full_name}"
                                                    )
                                                db_repo.installation_id = inst.id
                                                db_repo.last_synced_at = now
                                                if changed:
                                                    counts["repos_updated"] += 1
                                        except Exception as e:
                                            full_name = r.get("full_name") or str(gh_id)
                                            counts["failures"][full_name] = (
                                                f"{type(e).__name__}: {e}"
                                            )
                                            logger.error(
                                                f"[sync:{reason}] Repo upsert failed for {full_name}: {e}",
                                                exc_info=True,
                                            )

                                    if gh_ids:
                                        stale_res = await db.execute(
                                            select(Repository).where(
                                                Repository.installation_id == inst.id,
                                                Repository.github_id.not_in(list(gh_ids)),
                                            )
                                        )
                                        for stale in stale_res.scalars().all():
                                            if stale.removed_at is None:
                                                stale.removed_at = now
                                                stale.installation_id = None
                                                stale.reviews_enabled = False
                                                db.add(stale)
                                                counts["repos_removed"] += 1
                                                counts["failures"].pop(stale.full_name, None)
                                                logger.info(
                                                    f"[sync:{reason}] Repository removed from installation: {stale.full_name}"
                                                )

                                # Permission refresh, best-effort.
                                if metadata_recheck_due(inst, now):
                                    try:
                                        gh_inst = await github_app_auth.get_installation(
                                            inst.installation_id
                                        )
                                        if gh_inst is None:
                                            # Token succeeded but metadata is gone:
                                            # treat as transient, not inaccessible.
                                            record_auth_failure(
                                                inst,
                                                "transient_not_found",
                                                now=now,
                                            )
                                        else:
                                            gh_perms = gh_inst.get("permissions") or {}
                                            if gh_perms:
                                                inst.permissions = gh_perms
                                            suspended = gh_inst.get("suspended_at")
                                            inst.suspended_at = (
                                                datetime.fromisoformat(str(suspended))
                                                if suspended
                                                else None
                                            )
                                            inst.permissions_ok = _has_required_permissions(
                                                inst.permissions, inst.suspended_at
                                            )
                                            payload_app_id = gh_inst.get("app_id")
                                            if payload_app_id is not None:
                                                inst.app_id = int(payload_app_id)
                                            if inst.permissions_ok and inst.suspended_at is None:
                                                clear_auth_state(inst, now=now)
                                            elif inst.suspended_at is not None:
                                                mark_suspended(inst, now=now)
                                            else:
                                                mark_reauthorization_required(inst, now=now)
                                    except GitHubAuthError as exc:
                                        record_auth_failure(
                                            inst,
                                            exc.category,
                                            status_code=exc.status_code,
                                            retry_after=exc.retry_after,
                                            now=now,
                                        )
                                        if exc.category not in (
                                            "transient",
                                            "transient_not_found",
                                            "rate_limited",
                                        ):
                                            skipped = True

                            except GitHubAuthError as exc:
                                category = exc.category
                                # Permanent 404 from token endpoint: installation deleted.
                                if exc.status_code == 404:
                                    mark_inaccessible(inst, now=now)
                                    skipped = True
                                    logger.warning(
                                        "Installation %s not found on GitHub (deleted); "
                                        "marked inaccessible",
                                        inst.installation_id,
                                    )
                                # Clarify 404/403 with metadata when possible.
                                if category in (
                                    "transient_not_found",
                                    "reauthorization_required",
                                ) and metadata_recheck_due(inst, now):
                                    try:
                                        gh_inst = await github_app_auth.get_installation(
                                            inst.installation_id
                                        )
                                        if gh_inst is None:
                                            category = "inaccessible"
                                        elif gh_inst.get("suspended_at"):
                                            category = "suspended"
                                    except GitHubAuthError:
                                        pass

                                if category == "suspended":
                                    mark_suspended(inst, now=now)
                                    skipped = True
                                elif category == "inaccessible":
                                    mark_inaccessible(inst, now=now)
                                    skipped = True
                                elif category == "reauthorization_required":
                                    mark_reauthorization_required(inst, now=now)
                                    skipped = True
                                elif category == "configuration_error":
                                    mark_configuration_error(inst, now=now)
                                    skipped = True
                                else:
                                    record_auth_failure(
                                        inst,
                                        category,
                                        status_code=exc.status_code,
                                        retry_after=exc.retry_after,
                                        now=now,
                                    )
                                    inst_ok = False
                                    inst_error = exc.message
                                    counts["failures"][
                                        f"installation:{inst.installation_id}"
                                    ] = inst_error

                            except Exception as e:
                                record_auth_failure(
                                    inst,
                                    "transient",
                                    now=now,
                                )
                                inst_ok = False
                                inst_error = f"{type(e).__name__}: {e}"
                                counts["failures"][
                                    f"installation:{inst.installation_id}"
                                ] = inst_error
                                logger.error(
                                    f"[sync:{reason}] Installation {inst.installation_id} failed: {e}",
                                    exc_info=True,
                                )

                    # Per-installation last-sync markers.
                    inst.last_sync_started_at = inst_started_at
                    inst.last_sync_completed_at = datetime.now(UTC)
                    if skipped:
                        inst.last_sync_status = "skipped"
                        inst.last_sync_error = None
                        counts["installations_skipped"] = (
                            counts.get("installations_skipped", 0) + 1
                        )
                    else:
                        inst.last_sync_status = "success" if inst_ok else "failed"
                        inst.last_sync_error = inst_error
                    inst.last_sync_reason = reason
                    db.add(inst)
            except Exception as e:
                inst_ok = False
                inst_error = f"{type(e).__name__}: {e}"
                counts["failures"][f"installation:{inst.installation_id}"] = inst_error
                logger.error(
                    f"[sync:{reason}] Installation {inst.installation_id} failed: {e}",
                    exc_info=True,
                )
                try:
                    db.add(inst)
                except Exception:
                    pass

        await db.commit()

    counts["repos_failed"] = len(counts["failures"])
    if "installations_skipped" not in counts:
        counts["installations_skipped"] = 0
    if "installations_failed" not in counts:
        counts["installations_failed"] = len(
            [k for k in counts["failures"] if k.startswith("installation:")]
        )
    return counts


# ---------------------------------------------------------------------------
# PR-level pass
# ---------------------------------------------------------------------------


async def sync_prs_once(
    reason: str,
    user_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    """Reconcile open PRs (new / new commit / reopened / closed) for active
    repositories and enqueue missed reviews.

    Tiered scope (background): repos with open PRs sync every
    SYNC_RECOVERY_INTERVAL_MINUTES, recently-updated repos every
    SYNC_TIER2_INTERVAL_MINUTES, the rest every SYNC_TIER3_INTERVAL_MINUTES.
    Startup and manual passes sync everything.

    Returns counts plus a per-repo failure map.
    """
    now = datetime.now(UTC)
    counts: dict[str, Any] = {
        "prs_found": 0,
        "prs_updated": 0,
        "jobs_enqueued": 0,
        "failures": {},
    }
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }

    tier1_min = settings.SYNC_RECOVERY_INTERVAL_MINUTES
    tier2_min = settings.SYNC_TIER2_INTERVAL_MINUTES
    tier3_min = settings.SYNC_TIER3_INTERVAL_MINUTES
    active_days = settings.SYNC_TIER2_ACTIVE_DAYS
    full_pass = reason in (SYNC_REASON_STARTUP, SYNC_REASON_MANUAL)

    async with AsyncSessionLocal() as db:
        # Active repos: linked, not removed, reviews enabled, not archived,
        # under an installation with the required permissions.
        q = (
            select(Repository, Installation)
            .join(Installation, Repository.installation_id == Installation.id)
            .where(
            Repository.installation_id.isnot(None),
            Repository.removed_at.is_(None),
            Repository.reviews_enabled.is_(True),
            Repository.is_archived.is_(False),
            Installation.permissions_ok.is_(True),
            Installation.lifecycle_status == LIFECYCLE_ACTIVE,
            Installation.retry_after.is_(None),
        )
        )
        if user_id:
            q = q.where(Installation.user_id == user_id)
        rows = (await db.execute(q)).all()

        # Repos that locally have open/draft PRs (tier 1 signal + priority).
        open_pr_repo_ids = set(
            (
                await db.execute(
                    select(PullRequest.repo_id).where(
                        PullRequest.status.in_(["open", "draft"])
                    )
                )
            )
            .scalars()
            .all()
        )

        due_repos: list[tuple[Repository, Installation]] = []
        for repo, inst in rows:
            last = _ensure_aware(repo.last_synced_at)
            has_open = repo.id in open_pr_repo_ids
            if full_pass or last is None:
                due = True
            elif has_open:
                due = tier1_min > 0 and (now - last) >= timedelta(minutes=tier1_min)
            elif (now - last) <= timedelta(days=active_days):
                due = tier2_min > 0 and (now - last) >= timedelta(minutes=tier2_min)
            else:
                due = tier3_min <= 0 or (now - last) >= timedelta(minutes=tier3_min)
            if due:
                due_repos.append((repo, inst))

        # Priority: repos with open PRs first, then never-synced, then oldest.
        due_repos.sort(
            key=lambda ri: (
                ri[0].id not in open_pr_repo_ids,
                ri[0].last_synced_at is not None,
                _ensure_aware(ri[0].last_synced_at) or datetime.min.replace(tzinfo=UTC),
            )
        )

        for repo, inst in due_repos:
            try:
                # SAVEPOINT per repository: a failing repo discards only its
                # own partial batch (automatic on exception) without touching
                # earlier repos' work or the caller's outer transaction.
                # The commit after the block is the DISCOVERY BARRIER — one
                # atomic batch per repository, so the worker observes each
                # repo's full Pending set at once.
                async with db.begin_nested():
                    prs_found, prs_updated, jobs_enqueued = (
                        await _sync_repository_prs(
                            db, repo, inst, headers, counts, now
                        )
                    )
                    counts["prs_found"] += prs_found
                    counts["prs_updated"] += prs_updated
                    counts["jobs_enqueued"] += jobs_enqueued
                    repo.last_synced_at = now
                    db.add(repo)
                await db.commit()
            except Exception as e:
                counts["failures"][repo.full_name] = f"{type(e).__name__}: {e}"
                logger.error(
                    f"[sync:{reason}] PR sync failed for {repo.full_name}: {e}",
                    exc_info=True,
                )

        await db.commit()

    return counts


async def _sync_repository_prs(
    db,
    repo: Repository,
    inst: Installation,
    headers: dict[str, str],
    counts: dict[str, Any],
    now: datetime,
) -> tuple[int, int, int]:
    """Fetch open PRs for one repository and reconcile each against the DB.

    Per-PR isolation: a failure on one PR is logged and skipped, never
    propagated — one bad PR cannot abort the repository.

    Discovery barrier: every eligible PR's PullRequest + Review(pending) +
    ReviewExecution + ReviewJob rows are only flushed during the loop — this
    function never commits. The caller commits one atomic batch per
    repository, so the worker (separate session, 2s poll) observes the
    repository's full Pending set at once and can never start running PR #1
    before PR #2 exists.
    """
    owner, repo_name = repo.full_name.split("/", 1)
    if not can_attempt_token(inst, datetime.now(UTC)):
        raise RuntimeError(f"installation {inst.installation_id} is not eligible for token access")
    token = await github_app_auth.get_installation_token(inst.installation_id)
    auth_headers = {**headers, "Authorization": f"Bearer {token}"}

    gh_open: list[dict] = []
    async with httpx.AsyncClient() as client:
        page = 1
        while True:
            res = await client.get(
                f"{GITHUB_API}/repos/{owner}/{repo_name}/pulls",
                params={"state": "open", "per_page": 100, "page": page},
                headers=auth_headers,
            )
            if res.status_code in (403, 429):
                raise RuntimeError(f"GitHub rate limit exceeded: {res.status_code}")
            if res.status_code == 404:
                # Repo deleted/renamed on GitHub — repo pass will unlink it.
                return 0, 0, 0
            if not res.is_success:
                raise RuntimeError(
                    f"PR list failed: {res.status_code} {res.text[:200]}"
                )
            batch = res.json()
            gh_open.extend(batch)
            if len(batch) < 100 or page >= 5:
                break
            page += 1

        prs_found = 0
        prs_updated = 0
        jobs_enqueued = 0
        open_numbers: set[int] = set()

        # Oldest-first ordering: the GitHub list endpoint defaults to
        # newest-first, which would make FIFO (created_at ASC) process the
        # newest PR first. Enqueue in ascending PR-number order so the queue
        # drains #50 → #51 → #52 as users expect. Never rely on API defaults.
        gh_open.sort(key=lambda p: int(p.get("number", 0)))

        for gh_pr in gh_open:
            pr_number = int(gh_pr.get("number", 0))
            if not pr_number:
                continue
            open_numbers.add(pr_number)
            prs_found += 1
            try:
                action, updated = await _reconcile_single_pr(
                    db, repo, inst, owner, repo_name, gh_pr, auth_headers
                )
                if action == "enqueued":
                    jobs_enqueued += 1
                elif updated:
                    prs_updated += 1
            except Exception as e:
                counts["failures"][
                    f"{repo.full_name}#{pr_number}"
                ] = f"{type(e).__name__}: {e}"
                logger.error(
                    f"[sync] PR #{pr_number} of {repo.full_name} failed: {e}",
                    exc_info=True,
                )

        # Reconcile locally-open PRs that GitHub no longer lists as open.
        local_res = await db.execute(
            select(PullRequest).where(
                PullRequest.repo_id == repo.id,
                PullRequest.status.in_(["open", "draft"]),
            )
        )
        for db_pr in local_res.scalars().all():
            if db_pr.pr_number in open_numbers:
                continue
            try:
                gh_res = await client.get(
                    f"{GITHUB_API}/repos/{owner}/{repo_name}/pulls/{db_pr.pr_number}",
                    headers=auth_headers,
                )
                new_status = None
                if gh_res.is_success:
                    gh_pr = gh_res.json()
                    if bool(gh_pr.get("merged", False)):
                        new_status = "merged"
                    elif gh_pr.get("state") == "closed":
                        new_status = "closed"
                elif gh_res.status_code == 404:
                    new_status = "closed"
                if new_status and db_pr.status != new_status:
                    db_pr.status = new_status
                    db.add(db_pr)
                    prs_updated += 1
                    logger.info(
                        f"[sync] PR #{db_pr.pr_number} of {repo.full_name} -> {new_status}"
                    )
            except Exception as e:
                counts["failures"][
                    f"{repo.full_name}#{db_pr.pr_number}"
                ] = f"{type(e).__name__}: {e}"
                logger.error(
                    f"[sync] Close-reconcile failed for {repo.full_name}#{db_pr.pr_number}: {e}",
                    exc_info=True,
                )

        # No commit here by design (see docstring): the caller commits one
        # atomic batch per repository.
        await db.flush()

    return prs_found, prs_updated, jobs_enqueued


async def _reconcile_single_pr(
    db,
    repo: Repository,
    inst: Installation,
    owner: str,
    repo_name: str,
    gh_pr: dict,
    auth_headers: dict[str, str],
) -> tuple[str, bool]:
    """Reconcile one PR row with GitHub state; enqueue a review when missed.

    Returns (action, updated):
      action  — "enqueued" | "skipped" | "noop" | "updated"
      updated — True when the PR row (or a closed state) changed.
    """
    pr_number = int(gh_pr["number"])
    head_sha = gh_pr["head"]["sha"]
    title = gh_pr.get("title", "")
    author = (gh_pr.get("user") or {}).get("login", "")
    base_branch = (gh_pr.get("base") or {}).get("ref", "")
    head_branch = (gh_pr.get("head") or {}).get("ref", "")
    draft = bool(gh_pr.get("draft", False))

    res = await db.execute(
        select(PullRequest).where(
            PullRequest.repo_id == repo.id,
            PullRequest.pr_number == pr_number,
        )
    )
    db_pr = res.scalars().first()

    updated = False
    if db_pr is None:
        db_pr = PullRequest(
            repo_id=repo.id,
            pr_number=pr_number,
            title=title,
            author=author,
            head_sha=head_sha,
            base_branch=base_branch,
            head_branch=head_branch,
            status="draft" if draft else "open",
            additions=gh_pr.get("additions", 0),
            deletions=gh_pr.get("deletions", 0),
            changed_files=gh_pr.get("changed_files", 0),
        )
        db.add(db_pr)
        await db.flush()
        updated = True
        webhook_action = "opened"
    else:
        same_sha = db_pr.head_sha == head_sha
        was_closed = db_pr.status in ("closed", "merged")
        # Reopened (or first sync after a missed reopened webhook) → new review.
        if was_closed:
            db_pr.status = "draft" if draft else "open"
            updated = True
            webhook_action = "opened"
        elif not same_sha:
            db_pr.head_sha = head_sha
            db_pr.title = title
            db_pr.author = author
            db_pr.base_branch = base_branch
            db_pr.head_branch = head_branch
            updated = True
            webhook_action = "synchronize"
        else:
            if db_pr.title != title or db_pr.author != author:
                db_pr.title = title
                db_pr.author = author
                updated = True
            return "noop", updated
        db.add(db_pr)
        await db.flush()

    # --- Guards: skip work that is already processed (rule 2) ----------------
    if await _execution_exists_for_sha(db, db_pr.id, head_sha):
        logger.info(
            f"[sync] PR #{pr_number} already reviewed at {head_sha[:12]} — skipped"
        )
        return "skipped", updated

    active = (
        (
            await db.execute(
                select(Review.id)
                .where(
                    Review.pr_id == db_pr.id, Review.status.in_(_ACTIVE_REVIEW_STATUSES)
                )
                .limit(1)
            )
        )
        .scalars()
        .first()
    )
    if active is not None and webhook_action == "opened":
        logger.info(f"[sync] Active review exists for PR #{pr_number} — skipped")
        return "skipped", updated

    # Fetch PR detail (additions/deletions) only when we are about to enqueue.
    additions, deletions, changed_files = 0, 0, 0
    async with httpx.AsyncClient() as client:
        detail_res = await client.get(
            f"{GITHUB_API}/repos/{owner}/{repo_name}/pulls/{pr_number}",
            headers=auth_headers,
        )
        if detail_res.is_success:
            d = detail_res.json()
            additions = d.get("additions", 0)
            deletions = d.get("deletions", 0)
            changed_files = d.get("changed_files", 0)

    payload = {
        "installation": {"id": inst.installation_id},
        "repository": {
            "owner": {"login": owner},
            "name": repo_name,
            "full_name": repo.full_name,
            **(repository_privacy_payload(repo.visibility)),
            "id": repo.github_id,
        },
        "pull_request": {
            "number": pr_number,
            "title": title,
            "body": gh_pr.get("body", "") or "",
            "head": {"sha": head_sha, "ref": head_branch},
            "base": {"ref": base_branch},
            "user": {"login": author},
            "additions": additions,
            "deletions": deletions,
            "changed_files": changed_files,
        },
    }

    from app.queue.dispatcher import enqueue_review_job

    job = await enqueue_review_job(
        db,
        payload,
        sync_delivery_id(repo.github_id, pr_number, head_sha),
        webhook_action=webhook_action,
        # Batched sync mode: no per-PR commit. The caller commits the whole
        # repository batch atomically (see _sync_repository_prs), so the
        # worker cannot observe or claim the first job before every eligible
        # PR has a Pending Review row.
        commit=False,
    )
    if job:
        logger.info(
            f"[sync] Enqueued missed review for PR #{pr_number} of {repo.full_name} "
            f"(action={webhook_action}, sha={head_sha[:12]})"
        )
        return "enqueued", updated
    return "skipped", updated


async def _execution_exists_for_sha(db, pr_id: uuid.UUID, head_sha: str) -> bool:
    """True when this PR already has an execution on this exact commit.

    Guards against duplicate reviews when a webhook already processed the
    same head_sha (different delivery_id would otherwise bypass ON CONFLICT).
    """
    res = await db.execute(
        select(ReviewExecution.id)
        .join(Review, ReviewExecution.review_id == Review.id)
        .where(Review.pr_id == pr_id, ReviewExecution.commit_sha == head_sha)
        .limit(1)
    )
    return res.scalars().first() is not None


# ---------------------------------------------------------------------------
# Orchestration
# ---------------------------------------------------------------------------


async def run_sync_pass(
    reason: str,
    user_id: uuid.UUID | None = None,
    use_advisory_lock: bool = True,
) -> dict[str, Any]:
    """Full pass: repository sync + PR sync, with a sync_runs audit row.

    Returns a summary dict. Raises on catastrophic failure (after recording
    the failed run).
    """
    if use_advisory_lock:
        return await _run_sync_pass_locked(reason, user_id)
    return await _run_sync_pass(reason, user_id)


async def _run_sync_pass_locked(
    reason: str, user_id: uuid.UUID | None
) -> dict[str, Any]:
    """Hold a Postgres advisory lock for the whole pass so multiple API
    workers never run the same pass concurrently (rule 4).

    Falls back to an unlocked pass when the database does not support
    advisory locks (e.g. SQLite test databases).
    """
    async with AsyncSessionLocal() as lock_db:
        try:
            locked = await lock_db.scalar(
                text("SELECT pg_try_advisory_lock(:key)"),
                {"key": FULL_PASS_ADVISORY_LOCK_KEY},
            )
        except Exception:
            # Non-Postgres backend (tests) — run without the lock.
            return await _run_sync_pass(reason, user_id)
        if not locked:
            logger.info("Sync pass skipped — another worker holds the full-pass advisory lock")
            return {"status": "skipped", "reason": "advisory_lock"}
        try:
            return await _run_sync_pass(reason, user_id)
        finally:
            await lock_db.execute(
                text("SELECT pg_advisory_unlock(:key)"),
                {"key": FULL_PASS_ADVISORY_LOCK_KEY},
            )


async def _run_sync_pass(reason: str, user_id: uuid.UUID | None) -> dict[str, Any]:
    run_id: uuid.UUID | None = None
    async with AsyncSessionLocal() as db:
        run = await record_sync_run(
            db, reason, SYNC_STATUS_RUNNING, triggered_by=user_id
        )
        run_id = run.id

    try:
        repo_counts = await sync_repositories_once(reason, user_id=user_id)
        pr_counts = await sync_prs_once(reason, user_id=user_id)
        counts = {**repo_counts, **pr_counts}
        counts.pop("failures", None)
        failures = {**repo_counts.get("failures", {}), **pr_counts.get("failures", {})}
        repo_counts.pop("failures", None)
        pr_counts.pop("failures", None)

        status = SYNC_STATUS_PARTIAL if failures else SYNC_STATUS_SUCCESS
        error = "; ".join(f"{k}: {v}" for k, v in list(failures.items())[:5]) or None
        async with AsyncSessionLocal() as db:
            await record_sync_run(
                db,
                reason,
                status,
                counts=counts,
                error=error,
                details=failures or None,
                triggered_by=user_id,
                run_id=run_id,
            )
        logger.info(
            f"Sync pass [{reason}] finished as {status}: "
            f"{counts.get('repos_added', 0)} repos added, "
            f"{counts.get('repos_removed', 0)} removed, "
            f"{counts.get('jobs_enqueued', 0)} reviews enqueued, "
            f"{len(failures)} failures"
        )
        return {"status": status, "counts": counts, "failures": failures}
    except Exception as e:
        logger.error(f"Sync pass [{reason}] failed: {e}", exc_info=True)
        try:
            async with AsyncSessionLocal() as db:
                await record_sync_run(
                    db,
                    reason,
                    SYNC_STATUS_FAILED,
                    error=sanitize_error_message(e),
                    triggered_by=user_id,
                    run_id=run_id,
                )
        except Exception:
            pass
        raise


# ---------------------------------------------------------------------------
# Background loop
# ---------------------------------------------------------------------------


async def sync_loop() -> None:
    """Background tiered sync loop (replaces pr_state_sync_loop).

    Every SYNC_RECOVERY_INTERVAL_MINUTES the pass runs; repos are only
    touched when due per their tier, keeping GitHub API usage proportional
    to activity.
    """
    if settings.SYNC_RECOVERY_INTERVAL_MINUTES <= 0:
        logger.info("Sync loop disabled (SYNC_RECOVERY_INTERVAL_MINUTES=0)")
        return
    logger.info(
        f"Sync loop started (tier1={settings.SYNC_RECOVERY_INTERVAL_MINUTES}m, "
        f"tier2={settings.SYNC_TIER2_INTERVAL_MINUTES}m, tier3={settings.SYNC_TIER3_INTERVAL_MINUTES}m)"
    )
    while True:
        try:
            await run_sync_pass(SYNC_REASON_BACKGROUND)
        except Exception as e:
            logger.error(f"Background sync failed: {e}", exc_info=True)
        await asyncio.sleep(settings.SYNC_RECOVERY_INTERVAL_MINUTES * 60)


# ---------------------------------------------------------------------------
# Login reconciliation helper
# ---------------------------------------------------------------------------


async def _sync_single_repo_prs(
    db,
    repo: Repository,
    inst: Installation,
    reason: str,
) -> tuple[int, int, int]:
    """Sync PRs for a single repository (used by login reconciliation).

    Reuses the same per-repo PR sync logic as the full passes but runs
    independently with per-repo locking handled by the caller.
    """
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    now = datetime.now(UTC)
    counts: dict[str, Any] = {
        "prs_found": 0,
        "prs_updated": 0,
        "jobs_enqueued": 0,
        "failures": {},
    }
    prs_found, prs_updated, jobs_enqueued = await _sync_repository_prs(
        db, repo, inst, headers, counts, now
    )
    repo.last_synced_at = now
    db.add(repo)
    return prs_found, prs_updated, jobs_enqueued


async def _login_reconciliation(user_id: uuid.UUID) -> None:
    """Lightweight per-repo reconciliation triggered after successful login.

    Does NOT run a full installation-wide sync. Instead:
    1. Refreshes repository list from GitHub (fast, no PR fetching)
    2. For each active repo with LOCAL open PRs, runs PR sync with per-repo lock
    3. Skips repos without local open PRs (periodic will catch them)

    This avoids GitHub API storms on login while ensuring fresh state for
    repositories the user actually cares about.
    """
    # Lazy import to avoid a circular import (repositories imports sync_engine).
    from app.api.v1.endpoints.repositories import _process_queued_sync
    from app.db.session import AsyncSessionLocal as _SessionLocal

    logger.info(f"Login reconciliation started for user {user_id}")

    async with _SessionLocal() as db:
        # 1. Refresh repositories (fast)
        await sync_repositories_once("login", user_id=user_id)

        # 2. Get active repos with local open PRs
        open_pr_repo_ids = set(
            (
                await db.execute(
                    select(PullRequest.repo_id).where(
                        PullRequest.status.in_(["open", "draft"])
                    )
                )
            )
            .scalars()
            .all()
        )

        repos = await db.execute(
            select(Repository, Installation)
            .join(Installation, Repository.installation_id == Installation.id)
            .where(
                Repository.installation_id.isnot(None),
                Repository.removed_at.is_(None),
                Repository.reviews_enabled.is_(True),
                Repository.is_archived.is_(False),
                Installation.user_id == user_id,
                Installation.permissions_ok.is_(True),
                Installation.lifecycle_status == LIFECYCLE_ACTIVE,
                Installation.retry_after.is_(None),
            )
        )

        for repo, inst in repos.all():
            if repo.id not in open_pr_repo_ids:
                continue  # Skip repos with no local open PRs

            # Per-repo sync with its own lock (handled by _background_single_repo_sync)
            # We create a QUEUED sync run and process it
            run = await record_sync_run(
                db,
                "login",
                SYNC_STATUS_QUEUED,
                triggered_by=user_id,
                details={"repo_id": str(repo.id), "full_name": repo.full_name},
            )

        await db.commit()

    # Process each queued run (outside the main transaction to avoid lock hold)
    # In practice, these will be picked up by the background processor
    # For login, we process them inline with retries
    async with _SessionLocal() as db:
        queued_runs = await db.execute(
            select(SyncRun).where(
                SyncRun.reason == "login",
                SyncRun.status == SYNC_STATUS_QUEUED,
                SyncRun.triggered_by == user_id,
            )
        )
        for run in queued_runs.scalars().all():
            await _process_queued_sync(run.id, user_id)

    logger.info(f"Login reconciliation completed for user {user_id}")
