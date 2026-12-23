import asyncio
import hashlib
import hmac
import logging
import re
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from sqlalchemy import select

from app.core.config import settings
from app.db.session import AsyncSessionLocal
from app.github.auth import github_app_auth
from app.github.visibility import github_visibility as _github_visibility
from app.models.github import Installation, PullRequest, Repository
from app.models.sync_run import (
    SYNC_REASON_WEBHOOK,
    SYNC_STATUS_QUEUED,
)
from app.models.user import User
from app.services.github_service import github_service
from app.services.installation_lifecycle import (
    clear_auth_state,
    mark_reauthorization_required,
    mark_suspended,
    record_auth_success,
)
from app.services.sync_engine import _has_required_permissions, record_sync_run

logger = logging.getLogger(__name__)


def _payload_app_id(payload: dict[str, Any]) -> int | None:
    installation_payload = payload.get("installation", {}) or {}
    raw = installation_payload.get("app_id")
    if raw is None:
        return None
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None


def _app_id_allowed(payload: dict[str, Any]) -> bool:
    """Fail closed unless the delivery provably targets this GitHub App.

    An unset GITHUB_APP_ID or a payload without installation.app_id means the
    origin cannot be verified, so the event is ignored instead of trusted.
    """
    configured = settings.GITHUB_APP_ID
    if not configured:
        return False
    payload_id = _payload_app_id(payload)
    if payload_id is None:
        return False
    return str(payload_id) == str(configured)


async def _schedule_initial_repo_syncs(
    repos: list[Repository], user_id, source: str
) -> None:
    """Trigger an immediate background initial sync for newly added repos.

    Repository add previously persisted rows and waited (up to minutes) for
    the periodic loop. Each repo gets its own durable sync_runs row with
    status=QUEUED. A background processor picks up QUEUED runs and executes
    them with per-repo locking. This ensures durability across restarts.
    """
    # Lazy import: the endpoints layer imports services, not vice versa.
    from app.api.v1.endpoints.repositories import _process_queued_sync

    # Capture plain values up front: the caller's session may expire attrs.
    targets = [(r.id, r.full_name) for r in repos]
    for repo_id, full_name in targets:
        try:
            async with AsyncSessionLocal() as db:
                run = await record_sync_run(
                    db,
                    SYNC_REASON_WEBHOOK,
                    SYNC_STATUS_QUEUED,
                    triggered_by=user_id,
                    details={
                        "repo_id": str(repo_id),
                        "full_name": full_name,
                        "source": source,
                    },
                )
            # Schedule via background task processor (not fire-and-forget asyncio.create_task)
            # The processor will pick up the QUEUED run and transition it to RUNNING.
            asyncio.create_task(_process_queued_sync(run.id, user_id))
            print(
                f"Scheduled initial background sync for {full_name} "
                f"(source={source}, run={run.id})."
            )
        except Exception as e:
            logger.warning(
                f"Failed to schedule initial sync for {full_name}: {e}"
            )


async def handle_installation_created(payload: dict[str, Any], delivery_id: str):
    print(f"[{delivery_id}] Handling installation.created event...")
    if not _app_id_allowed(payload):
        print(f"[{delivery_id}] Ignoring installation.created for a different GitHub App.")
        return
    installation_payload = payload.get("installation", {})
    inst_id = installation_payload.get("id")
    account = installation_payload.get("account", {})
    account_id = account.get("id")
    account_login = account.get("login")
    account_type = account.get("type")
    repository_selection = installation_payload.get("repository_selection")
    permissions = installation_payload.get("permissions", {})
    events = installation_payload.get("events", [])
    payload_app_id = _payload_app_id(payload)

    sender = payload.get("sender", {})
    sender_github_id = sender.get("id")
    sender_login = sender.get("login")

    async with AsyncSessionLocal() as db:
        user = None
        if sender_github_id:
            result = await db.execute(
                select(User).where(User.github_id == sender_github_id)
            )
            user = result.scalars().first()
        if not user and sender_login:
            result = await db.execute(
                select(User).where(User.github_username == sender_login)
            )
            user = result.scalars().first()

        if not user:
            print(
                f"[{delivery_id}] Sender '{sender_login}' (github_id={sender_github_id}) "
                f"is not a registered Revora user. Installation {inst_id} will not be linked."
            )
            return

        res = await db.execute(
            select(Installation).where(Installation.installation_id == inst_id)
        )
        db_inst = res.scalars().first()
        permissions_ok = _has_required_permissions(permissions, None)
        if not db_inst:
            db_inst = Installation(
                installation_id=inst_id,
                account_id=account_id,
                account_login=account_login,
                account_type=account_type,
                user_id=user.id,
                repository_selection=repository_selection,
                permissions=permissions,
                events=events,
                app_id=payload_app_id
                if payload_app_id is not None
                else (int(settings.GITHUB_APP_ID) if settings.GITHUB_APP_ID else None),
                permissions_ok=permissions_ok,
            )
            db.add(db_inst)
            await db.commit()
            await db.refresh(db_inst)
            print(
                f"Stored installation {inst_id} for user {user.email} (sender={sender_login})"
            )
        else:
            db_inst.user_id = user.id
            db_inst.account_id = account_id
            db_inst.account_login = account_login
            db_inst.account_type = account_type
            db_inst.repository_selection = repository_selection
            db_inst.permissions = permissions
            db_inst.events = events
            if payload_app_id is not None:
                db_inst.app_id = payload_app_id
            db_inst.suspended_at = None
            db_inst.permissions_ok = permissions_ok
            if permissions_ok:
                clear_auth_state(db_inst)
                record_auth_success(
                    db_inst,
                    app_id=db_inst.app_id or settings.GITHUB_APP_ID,
                )
            else:
                mark_reauthorization_required(db_inst)
            db.add(db_inst)
            await db.commit()
            await db.refresh(db_inst)
            print(f"Updated existing installation {inst_id} for user {user.email}")

        initial_sync_repos: list[Repository] = []
        for r in payload.get("repositories", []):
            repo_gid = r.get("id")
            res = await db.execute(
                select(Repository).where(Repository.github_id == repo_gid)
            )
            db_repo = res.scalars().first()
            if not db_repo:
                db_repo = Repository(
                    github_id=repo_gid,
                    name=r.get("name"),
                    full_name=r.get("full_name"),
                    is_private=bool(r.get("private", False)),
                    visibility=_github_visibility(r),
                    installation_id=db_inst.id,
                    reviews_enabled=True,
                )
                db.add(db_repo)
                print(
                    f"Created repository {r.get('full_name')} from installation payload."
                )
            else:
                db_repo.installation_id = db_inst.id
                db_repo.name = r.get("name")
                db_repo.full_name = r.get("full_name")
                db_repo.is_private = bool(r.get("private", False))
                db_repo.visibility = _github_visibility(r)
                db_repo.reviews_enabled = True
                if db_repo.removed_at is not None:
                    db_repo.removed_at = None
                    print(
                        f"Re-activated previously removed repository {r.get('full_name')}."
                    )
                db.add(db_repo)
                print(
                    f"Re-linked repository {r.get('full_name')} to installation {db_inst.id}."
                )
            initial_sync_repos.append(db_repo)
        await db.commit()
        await _schedule_initial_repo_syncs(
            initial_sync_repos, db_inst.user_id, "installation.created"
        )


async def handle_installation_deleted(payload: dict[str, Any], delivery_id: str):
    print(f"[{delivery_id}] Handling installation.deleted event...")
    if not _app_id_allowed(payload):
        print(f"[{delivery_id}] Ignoring installation.deleted for a different GitHub App.")
        return
    installation_payload = payload.get("installation", {})
    inst_id = installation_payload.get("id")
    payload_app_id = _payload_app_id(payload)

    async with AsyncSessionLocal() as db:
        res = await db.execute(
            select(Installation).where(Installation.installation_id == inst_id)
        )
        db_inst = res.scalars().first()
        if db_inst:
            # Revocation is immediate: no cached token may outlive the
            # uninstallation event.
            github_app_auth.invalidate_installation_token(inst_id)
            if payload_app_id is not None:
                db_inst.app_id = payload_app_id
            repos_res = await db.execute(
                select(Repository).where(Repository.installation_id == db_inst.id)
            )
            repos = repos_res.scalars().all()
            for r in repos:
                r.reviews_enabled = False
                if r.removed_at is None:
                    r.removed_at = datetime.now(UTC)
                db.add(r)
                print(
                    f"Marked repository {r.full_name} as removed due to app uninstallation."
                )

            db_inst.suspended_at = None
            db_inst.permissions_ok = False
            db_inst.lifecycle_status = "inaccessible"
            db_inst.last_auth_error_category = "uninstalled"
            db_inst.auth_failure_count = (db_inst.auth_failure_count or 0) + 1
            db_inst.retry_after = datetime.now(UTC) + timedelta(hours=24)
            db_inst.last_auth_checked_at = datetime.now(UTC)
            db.add(db_inst)
            await db.commit()
            print(
                f"Marked installation {inst_id} as inaccessible while preserving "
                f"repositories and historical reviews."
            )


async def handle_installation_repositories(payload: dict[str, Any], delivery_id: str):
    print(f"[{delivery_id}] Handling installation_repositories event...")
    if not _app_id_allowed(payload):
        print(f"[{delivery_id}] Ignoring installation_repositories for a different GitHub App.")
        return
    installation_payload = payload.get("installation", {})
    inst_id = installation_payload.get("id")
    payload_app_id = _payload_app_id(payload)
    permissions = installation_payload.get("permissions", {})

    async with AsyncSessionLocal() as db:
        res = await db.execute(
            select(Installation).where(Installation.installation_id == inst_id)
        )
        db_inst = res.scalars().first()
        if not db_inst:
            print(f"Installation {inst_id} not found in DB.")
            return
        if payload_app_id is not None:
            db_inst.app_id = payload_app_id
        if permissions:
            github_app_auth.invalidate_installation_token(inst_id)
            db_inst.permissions = permissions
            db_inst.permissions_ok = _has_required_permissions(
                db_inst.permissions, db_inst.suspended_at
            )
        if db_inst.permissions_ok and db_inst.suspended_at is None:
            clear_auth_state(db_inst)
            record_auth_success(
                db_inst, app_id=db_inst.app_id or settings.GITHUB_APP_ID
            )
        db.add(db_inst)

        added_sync_repos: list[Repository] = []
        for r in payload.get("repositories_added", []):
            repo_gid = r.get("id")
            res = await db.execute(
                select(Repository).where(Repository.github_id == repo_gid)
            )
            db_repo = res.scalars().first()
            if not db_repo:
                db_repo = Repository(
                    github_id=repo_gid,
                    name=r.get("name"),
                    full_name=r.get("full_name"),
                    is_private=bool(r.get("private", False)),
                    visibility=_github_visibility(r),
                    installation_id=db_inst.id,
                    reviews_enabled=True,
                )
                db.add(db_repo)
                print(
                    f"Added repository {r.get('full_name')} from repositories_added webhook event."
                )
            else:
                db_repo.installation_id = db_inst.id
                db_repo.name = r.get("name")
                db_repo.full_name = r.get("full_name")
                db_repo.is_private = bool(r.get("private", False))
                db_repo.visibility = _github_visibility(r)
                db_repo.reviews_enabled = True
                if db_repo.removed_at is not None:
                    db_repo.removed_at = None
                    print(
                        f"Re-activated previously removed repository {r.get('full_name')}."
                    )
                db.add(db_repo)
                print(f"Updated repository {r.get('full_name')} installation mapping.")
            added_sync_repos.append(db_repo)

        for r in payload.get("repositories_removed", []):
            repo_gid = r.get("id")
            res = await db.execute(
                select(Repository).where(Repository.github_id == repo_gid)
            )
            db_repo = res.scalars().first()
            if db_repo:
                db_repo.reviews_enabled = False
                if db_repo.removed_at is None:
                    db_repo.removed_at = datetime.now(UTC)
                db.add(db_repo)
                print(f"Marked repository {r.get('full_name')} as removed via webhook.")

        await db.commit()
        await _schedule_initial_repo_syncs(
            added_sync_repos, db_inst.user_id, "installation_repositories.added"
        )


async def handle_installation_permissions(payload: dict[str, Any], delivery_id: str):
    print(f"[{delivery_id}] Handling installation.new_permissions_accepted event...")
    if not _app_id_allowed(payload):
        print(f"[{delivery_id}] Ignoring permission event for a different GitHub App.")
        return
    installation_payload = payload.get("installation", {})
    inst_id = installation_payload.get("id")
    permissions = installation_payload.get("permissions", {})
    payload_app_id = _payload_app_id(payload)

    async with AsyncSessionLocal() as db:
        res = await db.execute(
            select(Installation).where(Installation.installation_id == inst_id)
        )
        db_inst = res.scalars().first()
        if not db_inst:
            print(f"Installation {inst_id} not found in DB.")
            return
        if payload_app_id is not None:
            db_inst.app_id = payload_app_id
        if permissions:
            # Permission scope changed: the cached token may not reflect it.
            github_app_auth.invalidate_installation_token(inst_id)
            db_inst.permissions = permissions
        db_inst.permissions_ok = _has_required_permissions(
            db_inst.permissions, db_inst.suspended_at
        )
        if db_inst.permissions_ok and db_inst.suspended_at is None:
            clear_auth_state(db_inst)
            record_auth_success(
                db_inst, app_id=db_inst.app_id or settings.GITHUB_APP_ID
            )
        else:
            mark_reauthorization_required(db_inst)
        db.add(db_inst)
        await db.commit()
        print(
            f"Installation {inst_id} permissions updated; permissions_ok={db_inst.permissions_ok}"
        )


async def handle_installation_suspend(
    payload: dict[str, Any], delivery_id: str, suspended: bool
):
    print(
        f"[{delivery_id}] Handling installation.{'suspend' if suspended else 'unsuspend'} event..."
    )
    if not _app_id_allowed(payload):
        print(f"[{delivery_id}] Ignoring suspend event for a different GitHub App.")
        return
    installation_payload = payload.get("installation", {})
    inst_id = installation_payload.get("id")
    payload_app_id = _payload_app_id(payload)
    permissions = installation_payload.get("permissions", {})

    async with AsyncSessionLocal() as db:
        res = await db.execute(
            select(Installation).where(Installation.installation_id == inst_id)
        )
        db_inst = res.scalars().first()
        if not db_inst:
            print(f"Installation {inst_id} not found in DB.")
            return
        if payload_app_id is not None:
            db_inst.app_id = payload_app_id
        if permissions:
            db_inst.permissions = permissions
        if suspended:
            # Suspension revokes the installation's access immediately.
            github_app_auth.invalidate_installation_token(inst_id)
            db_inst.suspended_at = datetime.now(UTC)
            db_inst.permissions_ok = False
            mark_suspended(db_inst)
        else:
            github_app_auth.invalidate_installation_token(inst_id)
            db_inst.suspended_at = None
            db_inst.permissions_ok = _has_required_permissions(
                db_inst.permissions, None
            )
            if db_inst.permissions_ok:
                clear_auth_state(db_inst)
                record_auth_success(
                    db_inst, app_id=db_inst.app_id or settings.GITHUB_APP_ID
                )
            else:
                mark_reauthorization_required(db_inst)
        db.add(db_inst)
        await db.commit()
        print(f"Installation {inst_id} suspended_at={db_inst.suspended_at}")


class PRSnapshotMismatchError(RuntimeError):
    """Raised when the live PR head no longer matches the queued snapshot."""


_SHA_PATTERN = re.compile(r"^[0-9a-fA-F]{7,40}$")


def _validate_sha(value: str | None, label: str) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    if not _SHA_PATTERN.match(text):
        raise ValueError(f"Invalid {label}: expected a 7-40 character hex SHA")
    return text


async def get_pr_diff(
    owner: str,
    repo: str,
    pr_number: int,
    token: str,
    expected_head_sha: str | None = None,
    base_sha: str | None = None,
) -> str:
    """Fetch the PR diff, pinned to the queued head commit when possible.

    The webhook payload carries the head SHA that was queued. If the PR has
    moved, reviewing the live diff would mix commit A's code with commit B's
    changes, so we first try a SHA-pinned compare (base...expected_head) and
    otherwise fail closed with PRSnapshotMismatchError.
    """
    expected_head_sha = _validate_sha(expected_head_sha, "expected_head_sha")
    base_sha = _validate_sha(base_sha, "base_sha")
    json_headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
    }
    diff_headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github.v3.diff",
    }
    base_url = f"https://api.github.com/repos/{owner}/{repo}"
    async with httpx.AsyncClient() as client:
        if expected_head_sha:
            meta = await client.get(
                f"{base_url}/pulls/{pr_number}", headers=json_headers
            )
            meta.raise_for_status()
            try:
                meta_json = meta.json()
            except Exception:
                meta_json = {}
            actual_head = ((meta_json or {}).get("head") or {}).get("sha")
            if not actual_head:
                # The queued SHA is known but the live head could not be read:
                # reviewing the live diff would be unpinned, so fail closed.
                raise PRSnapshotMismatchError(
                    f"PR #{pr_number} head could not be read; refusing to review "
                    "an unpinned diff."
                )
            if actual_head != expected_head_sha:
                logger.warning(
                    "PR #%s head moved from %s to %s while queued; "
                    "attempting SHA-pinned compare",
                    pr_number,
                    str(expected_head_sha)[:12],
                    str(actual_head)[:12],
                )
                if not base_sha:
                    raise PRSnapshotMismatchError(
                        f"PR #{pr_number} head moved from {expected_head_sha[:12]} "
                        f"to {actual_head[:12]} and no base SHA is available for a pinned diff."
                    )
                try:
                    compare = await client.get(
                        f"{base_url}/compare/{base_sha}...{expected_head_sha}",
                        headers=diff_headers,
                    )
                    compare.raise_for_status()
                    return compare.text
                except Exception as exc:
                    raise PRSnapshotMismatchError(
                        f"PR #{pr_number} head moved from {expected_head_sha[:12]} "
                        f"to {actual_head[:12]} and the pinned diff could not be "
                        f"fetched ({type(exc).__name__})."
                    ) from exc
        res = await client.get(
            f"{base_url}/pulls/{pr_number}", headers=diff_headers
        )
        res.raise_for_status()
        return res.text


async def handle_pr_opened(
    payload: dict[str, Any], delivery_id: str, action: str = "opened"
):
    from app.queue.dispatcher import enqueue_review_job

    if not _app_id_allowed(payload):
        logger.warning(
            f"[{delivery_id}] Ignoring pull_request.{action}: delivery does not "
            "target the configured GitHub App"
        )
        return

    async with AsyncSessionLocal() as db:
        repository = payload.get("repository", {})
        pull_request = payload.get("pull_request", {})
        pr_number = pull_request.get("number", 0)
        repo_github_id = repository.get("id")
        repo_full_name = repository.get("full_name", "")

        # Skip events for removed (uninstalled) repositories — belt & braces;
        # GitHub stops delivering once the repo leaves the installation.
        if repo_github_id:
            res = await db.execute(
                select(Repository).where(Repository.github_id == repo_github_id)
            )
            db_repo = res.scalars().first()
            if db_repo is not None and db_repo.removed_at is not None:
                print(
                    f"[{delivery_id}] Ignoring PR #{pr_number} event for removed repository {db_repo.full_name}"
                )
                return

        await enqueue_review_job(db, payload, delivery_id, webhook_action=action)

        # Keep the DB PR state in sync and drop the stale GitHub cache entry
        # so badges reflect the new state immediately.
        if repo_github_id:
            res = await db.execute(
                select(Repository).where(Repository.github_id == repo_github_id)
            )
            db_repo = res.scalars().first()
            if db_repo:
                pr_res = await db.execute(
                    select(PullRequest).where(
                        PullRequest.repo_id == db_repo.id,
                        PullRequest.pr_number == pr_number,
                    )
                )
                db_pr = pr_res.scalars().first()
                if db_pr:
                    if action == "reopened" and db_pr.status != "open":
                        db_pr.status = "open"
                        db.add(db_pr)
                        await db.commit()
                        print(
                            f"[{delivery_id}] Marked PR #{pr_number} as open (reopened)"
                        )
                    elif action == "synchronize":
                        db_pr.head_sha = pull_request.get("head", {}).get(
                            "sha", db_pr.head_sha
                        )
                        db.add(db_pr)
                        await db.commit()
        await github_service.invalidate_pr_cache(repo_full_name, pr_number)


async def handle_pr_closed(payload: dict[str, Any], delivery_id: str):
    """Update DB PR state on close/merge and invalidate the GitHub cache."""
    if not _app_id_allowed(payload):
        logger.warning(
            f"[{delivery_id}] Ignoring pull_request.closed: delivery does not "
            "target the configured GitHub App"
        )
        return
    repository = payload.get("repository", {})
    pull_request = payload.get("pull_request", {})
    pr_number = pull_request.get("number", 0)
    merged = bool(pull_request.get("merged", False))
    new_status = "merged" if merged else "closed"

    async with AsyncSessionLocal() as db:
        res = await db.execute(
            select(Repository).where(Repository.github_id == repository.get("id"))
        )
        db_repo = res.scalars().first()
        if db_repo and db_repo.removed_at is not None:
            print(
                f"[{delivery_id}] Ignoring PR #{pr_number} close event for removed repository {db_repo.full_name}"
            )
            return
        if db_repo:
            pr_res = await db.execute(
                select(PullRequest).where(
                    PullRequest.repo_id == db_repo.id,
                    PullRequest.pr_number == pr_number,
                )
            )
            db_pr = pr_res.scalars().first()
            if db_pr and db_pr.status != new_status:
                db_pr.status = new_status
                db.add(db_pr)
                await db.commit()
                print(f"[{delivery_id}] Marked PR #{pr_number} as {new_status}")

        await github_service.invalidate_pr_cache(
            repository.get("full_name", ""), pr_number
        )


class GitHubWebhookService:
    @staticmethod
    def verify_signature(payload: bytes, signature: str, secret: str) -> bool:
        if not signature or not secret:
            return False
        expected = (
            "sha256="
            + hmac.new(
                secret.encode(),
                payload,
                hashlib.sha256,
            ).hexdigest()
        )
        return hmac.compare_digest(expected, signature)

    @staticmethod
    async def process_webhook(
        event: str, action: str, payload: dict[str, Any], delivery_id: str
    ):
        print(
            f"Received webhook: event={event}, action={action}, delivery_id={delivery_id}"
        )

        # Never dump full payloads: they carry installation tokens, repo
        # contents, and PII into stdout/log aggregators.

        handlers = {
            ("pull_request", "opened"): lambda p, d: handle_pr_opened(p, d, "opened"),
            ("pull_request", "reopened"): lambda p, d: handle_pr_opened(
                p, d, "reopened"
            ),
            ("pull_request", "synchronize"): lambda p, d: handle_pr_opened(
                p, d, "synchronize"
            ),
            ("pull_request", "closed"): handle_pr_closed,
            ("installation", "created"): handle_installation_created,
            ("installation", "deleted"): handle_installation_deleted,
            (
                "installation",
                "new_permissions_accepted",
            ): handle_installation_permissions,
            ("installation", "suspend"): lambda p, d: handle_installation_suspend(
                p, d, True
            ),
            ("installation", "unsuspend"): lambda p, d: handle_installation_suspend(
                p, d, False
            ),
            ("installation_repositories", "added"): handle_installation_repositories,
            ("installation_repositories", "removed"): handle_installation_repositories,
        }
        handler = handlers.get((event, action))
        if handler:
            await handler(payload, delivery_id)


github_webhook_service = GitHubWebhookService()
