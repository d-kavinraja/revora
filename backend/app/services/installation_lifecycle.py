"""Installation authentication lifecycle helpers."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.time_utils import as_utc, is_future
from app.github.errors import bounded_backoff
from app.models.github import Installation

ACTIVE = "active"
SUSPENDED = "suspended"
INACCESSIBLE = "inaccessible"
REAUTHORIZATION_REQUIRED = "reauthorization_required"
CONFIGURATION_ERROR = "configuration_error"


def _now(now: datetime | None = None) -> datetime:
    return as_utc(now) or datetime.now(UTC)


def _retry_after_in_future(installation: Installation, now: datetime) -> bool:
    """Whether the installation is still inside its backoff window.

    PostgreSQL returns ``retry_after`` offset-aware; SQLite returns it naive.
    Comparing the two directly raised ``TypeError`` only on a local-first
    install, so both sides are normalized first.
    """
    return is_future(getattr(installation, "retry_after", None), now)


def _configured_app_id() -> str | None:
    return settings.GITHUB_APP_ID


def app_id_matches(installation: Installation) -> bool:
    configured = _configured_app_id()
    if configured is None:
        # No expected app id to compare against (unconfigured deployment).
        return True
    if installation.app_id is None:
        # Legacy rows written before app_id was tracked: fail closed until a
        # subsequent installation event records the app id. This is
        # intentional — an unverifiable installation must not mint tokens.
        return False
    return str(installation.app_id) == str(configured)


def can_attempt_token(installation: Installation, now: datetime | None = None) -> bool:
    now = _now(now)
    if installation.suspended_at is not None:
        return False
    if not installation.permissions_ok:
        return False
    if installation.lifecycle_status != ACTIVE:
        return False
    if _retry_after_in_future(installation, now):
        return False
    return app_id_matches(installation)


def needs_app_id_backfill(installation: Installation) -> bool:
    """True for legacy rows whose owning App was never recorded.

    Installations written before ``app_id`` was tracked carry NULL. Fail-closed
    gating is right for token minting, but the row is recoverable: one
    metadata probe against the configured App learns the real ``app_id`` and
    either backfills it (same App) or proves a genuine mismatch (other App).
    """
    return _configured_app_id() is not None and installation.app_id is None


def is_app_mismatch(installation: Installation) -> bool:
    """True when the row provably belongs to a different GitHub App."""
    configured = _configured_app_id()
    return (
        configured is not None
        and installation.app_id is not None
        and str(installation.app_id) != str(configured)
    )


def block_reason(installation: Installation, now: datetime | None = None) -> str | None:
    """Why token attempts are blocked, as a stable reason code (None = allowed).

    ``configuration_error`` as a lifecycle status collapses several distinct
    causes (missing App ID, missing/invalid private key, App mismatch, JWT
    rejected). Callers that must explain a block to a user switch on this
    reason — refined by ``last_auth_error_category`` where recorded — instead
    of echoing the raw status.
    """
    now = _now(now)
    if can_attempt_token(installation, now):
        return None
    if installation.suspended_at is not None or installation.lifecycle_status == SUSPENDED:
        return SUSPENDED
    if is_app_mismatch(installation):
        return "app_mismatch"
    if installation.lifecycle_status == CONFIGURATION_ERROR and (
        installation.last_auth_error_category not in (None, "app_mismatch")
    ):
        # A probe already ran and GitHub rejected the configured credentials;
        # that concrete cause outranks the generic legacy-row reason below.
        return CONFIGURATION_ERROR
    if installation.lifecycle_status == INACCESSIBLE:
        return INACCESSIBLE
    if installation.lifecycle_status == REAUTHORIZATION_REQUIRED or not installation.permissions_ok:
        return REAUTHORIZATION_REQUIRED
    if installation.lifecycle_status == CONFIGURATION_ERROR:
        return CONFIGURATION_ERROR
    if needs_app_id_backfill(installation):
        # Generic legacy-row reason: only when no concrete failure status
        # above explains the block (e.g. ACTIVE but app_id never recorded).
        return "legacy_app_id_unverified"
    if _retry_after_in_future(installation, now):
        return "backoff"
    return installation.lifecycle_status or "inaccessible"


def metadata_recheck_due(installation: Installation, now: datetime | None = None) -> bool:
    now = _now(now)
    if is_app_mismatch(installation):
        # A probe minted with the configured App's JWT cannot prove anything
        # about another App's installation; only a config change (pointing
        # GITHUB_APP_ID at the owning App) or a reinstall makes it usable.
        return False
    if needs_app_id_backfill(installation):
        # Legacy row: probing is exactly how the owning app_id gets learned.
        # Refusing here made the old app-mismatch branch in the sync engine
        # mark these rows configuration_error permanently.
        return True
    return not _retry_after_in_future(installation, now)


class InstallationNotAttemptableError(RuntimeError):
    """Raised when work targets a missing or revoked installation."""


async def require_attemptable_installation(
    db: AsyncSession, installation_id: int
) -> Installation:
    """Fail-closed gate for execution paths.

    Unknown installations (no local row) are rejected instead of being allowed
    to proceed, and suspended/revoked/reauth-required installations are
    refused before any token is requested.
    """
    result = await db.execute(
        select(Installation).where(
            Installation.installation_id == installation_id
        )
    )
    installation = result.scalars().first()
    if installation is None:
        raise InstallationNotAttemptableError(
            f"GitHub installation {installation_id} is unknown; refusing execution"
        )
    if not can_attempt_token(installation):
        raise InstallationNotAttemptableError(
            f"GitHub installation {installation_id} is {installation.lifecycle_status}; "
            "token requests are paused"
        )
    return installation


def record_auth_success(
    installation: Installation,
    *,
    app_id: int | str | None = None,
    now: datetime | None = None,
) -> None:
    now = _now(now)
    if app_id is not None:
        installation.app_id = int(app_id)
    installation.lifecycle_status = ACTIVE
    installation.suspended_at = None
    installation.last_auth_checked_at = now
    installation.last_auth_success_at = now
    installation.last_auth_error_category = None
    installation.auth_failure_count = 0
    installation.retry_after = None


def _backoff_for(category: str, failure_count: int, explicit_retry_after: datetime | None, now: datetime) -> datetime:
    if explicit_retry_after is not None and explicit_retry_after > now:
        return explicit_retry_after

    if category == "suspended":
        return now + timedelta(hours=24)
    if category == "inaccessible":
        return now + timedelta(hours=24)
    if category == "reauthorization_required":
        return bounded_backoff(failure_count, base_seconds=15 * 60, max_seconds=24 * 60 * 60, now=now)
    if category == "configuration_error":
        return bounded_backoff(failure_count, base_seconds=5 * 60, max_seconds=60 * 60, now=now)
    if category == "rate_limited":
        return bounded_backoff(failure_count, base_seconds=60, max_seconds=60 * 60, now=now)
    if category == "transient_not_found":
        return bounded_backoff(failure_count, base_seconds=60, max_seconds=60 * 60, now=now)
    return bounded_backoff(failure_count, base_seconds=60, max_seconds=60 * 60, now=now)


def record_auth_failure(
    installation: Installation,
    category: str,
    *,
    status_code: int | None = None,
    retry_after: datetime | None = None,
    now: datetime | None = None,
    suspended: bool = False,
) -> None:
    now = _now(now)
    installation.auth_failure_count = (installation.auth_failure_count or 0) + 1
    installation.last_auth_checked_at = now
    installation.last_auth_error_category = category

    if category == "suspended" or suspended:
        installation.lifecycle_status = SUSPENDED
        installation.suspended_at = installation.suspended_at or now
        installation.permissions_ok = False
    elif category == "inaccessible":
        installation.lifecycle_status = INACCESSIBLE
    elif category == "reauthorization_required":
        installation.lifecycle_status = REAUTHORIZATION_REQUIRED
    elif category == "configuration_error":
        installation.lifecycle_status = CONFIGURATION_ERROR
    else:
        installation.lifecycle_status = ACTIVE

    installation.retry_after = _backoff_for(category, installation.auth_failure_count, retry_after, now)


def mark_suspended(installation: Installation, *, now: datetime | None = None) -> None:
    record_auth_failure(installation, SUSPENDED, now=now, suspended=True)


def mark_inaccessible(installation: Installation, *, now: datetime | None = None) -> None:
    record_auth_failure(installation, INACCESSIBLE, now=now)


def mark_reauthorization_required(installation: Installation, *, now: datetime | None = None) -> None:
    record_auth_failure(installation, REAUTHORIZATION_REQUIRED, now=now)


def mark_configuration_error(installation: Installation, *, now: datetime | None = None) -> None:
    record_auth_failure(installation, CONFIGURATION_ERROR, now=now)


def missing_github_app_settings() -> list[str]:
    """GitHub App credential variable names absent from server settings.

    Names only — never values. An empty private key counts as missing: the
    Admin Environment Manager writes what the operator saved, and an empty
    assignment must read as "not configured", not "invalid key".
    """
    missing: list[str] = []
    if not settings.GITHUB_APP_ID:
        missing.append("GITHUB_APP_ID")
    if not (settings.GITHUB_APP_PRIVATE_KEY or "").strip():
        missing.append("GITHUB_APP_PRIVATE_KEY")
    return missing


def github_app_credentials_configured() -> bool:
    return not missing_github_app_settings()


async def refresh_installation_from_github(installation: Installation) -> tuple[bool, str | None]:
    """Re-probe one installation's metadata and update its lifecycle state.

    This is the recovery path for stale persisted state (a ``configuration_error``
    recorded while credentials were missing/invalid, a suspended installation
    that has since been unsuspended, or a legacy row whose ``app_id`` was never
    recorded). Returns ``(attemptable, safe_error_message)``; the caller owns
    the transaction and must commit. Never raises for GitHub auth outcomes —
    typed failures are recorded on the row and reported in the message.
    """
    from app.github.auth import github_app_auth
    from app.github.errors import GitHubAuthError

    # Imported lazily: sync_engine imports this module, so a top-level cycle
    # would otherwise form. The permission predicate is shared, not copied.
    from app.services.sync_engine import _has_required_permissions

    now = _now()
    try:
        gh_inst = await github_app_auth.get_installation(installation.installation_id)
    except GitHubAuthError as exc:
        record_auth_failure(
            installation,
            exc.category,
            status_code=exc.status_code,
            retry_after=exc.retry_after,
            now=now,
        )
        return False, exc.message
    if gh_inst is None:
        mark_inaccessible(installation, now=now)
        return False, "GitHub installation no longer exists (deleted or inaccessible)."

    payload_app_id = gh_inst.get("app_id")
    if payload_app_id is not None:
        installation.app_id = int(payload_app_id)
    if is_app_mismatch(installation):
        mark_configuration_error(installation, now=now)
        installation.last_auth_error_category = "app_mismatch"
        return False, "Installation belongs to a different GitHub App than the configured GITHUB_APP_ID."

    suspended = gh_inst.get("suspended_at")
    installation.suspended_at = (
        datetime.fromisoformat(str(suspended)) if suspended else None
    )
    gh_perms = gh_inst.get("permissions") or {}
    if gh_perms:
        installation.permissions = gh_perms
    installation.permissions_ok = _has_required_permissions(
        installation.permissions, installation.suspended_at
    )
    if installation.suspended_at is not None:
        mark_suspended(installation, now=now)
        return False, "GitHub installation is suspended."
    if not installation.permissions_ok:
        mark_reauthorization_required(installation, now=now)
        return False, "GitHub installation is missing required permissions."
    clear_auth_state(installation, now=now)
    record_auth_success(installation, app_id=installation.app_id or settings.GITHUB_APP_ID, now=now)
    return True, None


def clear_auth_state(installation: Installation, *, now: datetime | None = None) -> None:
    now = _now(now)
    installation.lifecycle_status = ACTIVE
    installation.last_auth_error_category = None
    installation.auth_failure_count = 0
    installation.retry_after = None
    installation.last_auth_checked_at = now
    installation.last_auth_success_at = now
