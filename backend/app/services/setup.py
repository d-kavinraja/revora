"""First-run setup state and administrator bootstrap.

Setup is decided by the **control-plane database**, never by the presence of an
``.env`` file and never by the completion marker alone:

* ``required``  — no ``admin_users`` row exists: the first-run form is
  offered. A stale completion marker with no administrator account is
  treated the same way (the marker is repaired inside the successful
  setup transaction instead of locking the operator out forever).
* ``complete``  — at least one ``admin_users`` row exists (even inactive:
  the account exists, so setup must never offer a second one). Setup can
  never run again; an existing administrator is never recreated, reset
  or overwritten.
* ``unavailable`` — the database could not be inspected. The caller must
  render a retry state rather than guess.

The marker reuses the existing unique ``platform_settings.key`` row, so no
new table or migration is required. Its uniqueness is the race barrier
when no marker exists yet; when a stale marker row is present, locking
that row (``SELECT ... FOR UPDATE``) serializes competing recovery
attempts so exactly one administrator is created.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import get_password_hash
from app.core.deps_admin import _as_utc, hash_admin_token
from app.models.admin import AdminSession, AdminUser
from app.models.platform import PlatformSetting
from app.services.admin_audit import admin_audit
from app.services.admin_auth import normalize_username

SETUP_MARKER_KEY = "setup.admin_bootstrap"

SETUP_USERNAME_MIN = 3
SETUP_USERNAME_MAX = 64
SETUP_PASSWORD_MIN = 12
SETUP_PASSWORD_MAX_BYTES = 72  # bcrypt truncates beyond 72 bytes
SETUP_PASSWORD_MAX_CHARS = 128

# Deliberately narrow: letters, digits and a few separators. Stored lowercase.
_USERNAME_PATTERN = r"^[a-z0-9][a-z0-9._-]{2,63}$"

SetupState = str  # "required" | "complete" | "unavailable"


class SetupError(Exception):
    """Base class for setup failures that map to a specific HTTP status."""

    status_code = 400

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class SetupNotAvailable(SetupError):
    status_code = 409


class SetupAlreadyCompleted(SetupError):
    status_code = 409


class SetupValidationError(SetupError):
    status_code = 400


class SetupConflict(SetupError):
    """Another request completed setup first."""

    status_code = 409


@dataclass(frozen=True)
class SetupStatus:
    state: SetupState
    # True only while the first-run form may be shown and submitted.
    setup_required: bool
    detail: str | None = None


async def _admin_count(db: AsyncSession) -> int:
    return int(
        (
            await db.execute(select(func.count()).select_from(AdminUser))
        ).scalar_one()
    )


async def _marker(db: AsyncSession, *, for_update: bool = False) -> PlatformSetting | None:
    stmt = select(PlatformSetting).where(PlatformSetting.key == SETUP_MARKER_KEY)
    if for_update:
        # SQLite silently omits FOR UPDATE (single-writer transactions
        # serialize the race there); PostgreSQL locks the row so a
        # concurrent recovery re-checks for an administrator only after
        # the winner commits.
        stmt = stmt.with_for_update()
    result = await db.execute(stmt)
    return result.scalars().first()


async def get_setup_status(db: AsyncSession) -> SetupStatus:
    """Authoritative first-run state. Never raises for a missing table."""
    try:
        admins = await _admin_count(db)
        if admins > 0:
            return SetupStatus("complete", setup_required=False)
        marker = await _marker(db)
    except Exception:
        # A closed session or a database outage must not be reported as "no
        # administrators": that would offer a setup form for a live install.
        await _safe_rollback(db)
        return SetupStatus(
            "unavailable",
            setup_required=False,
            detail="The setup state could not be read from the database.",
        )
    if marker is not None:
        # Stale marker: setup was completed once, but the administrator
        # account it recorded no longer exists. The marker alone must
        # never be treated as proof that an administrator exists, so the
        # install recovers through the normal first-run form; the marker
        # is repaired inside that successful transaction.
        return SetupStatus(
            "required",
            setup_required=True,
            detail=(
                "Setup was previously completed but no administrator "
                "account exists in the database. Creating one now repairs "
                "the stale setup marker."
            ),
        )
    return SetupStatus("required", setup_required=True)


async def _safe_rollback(db: AsyncSession) -> None:
    try:
        await db.rollback()
    except Exception:
        pass


def validate_new_password(password: str, confirmation: str) -> None:
    """Shared password rules for setup, the recovery CLI and token reset."""
    if not password:
        raise SetupValidationError("Password is required.")
    if password != confirmation:
        raise SetupValidationError("The password confirmation does not match.")
    if len(password) < SETUP_PASSWORD_MIN:
        raise SetupValidationError(
            f"Password must be at least {SETUP_PASSWORD_MIN} characters."
        )
    if len(password) > SETUP_PASSWORD_MAX_CHARS:
        raise SetupValidationError("Password is too long.")
    if len(password.encode("utf-8")) > SETUP_PASSWORD_MAX_BYTES:
        raise SetupValidationError(
            "Password must be at most 72 bytes (bcrypt limit). Use fewer "
            "multi-byte characters."
        )
    if password.strip() != password:
        raise SetupValidationError("Password must not start or end with a space.")


def validate_credentials(username: str, password: str, confirmation: str) -> str:
    """Return the normalized username or raise :class:`SetupValidationError`."""
    import re

    if username != username.strip():
        raise SetupValidationError("Username must not start or end with a space.")
    normalized = normalize_username(username or "")
    if not re.match(_USERNAME_PATTERN, normalized):
        raise SetupValidationError(
            "Username must be 3-64 characters: letters, digits, dot, dash or "
            "underscore, starting with a letter or digit."
        )
    validate_new_password(password, confirmation)
    return normalized


@dataclass(frozen=True)
class CreatedAdmin:
    username: str
    admin_id: str
    raw_token: str
    expires_at: datetime


async def create_first_admin(
    db: AsyncSession,
    *,
    username: str,
    password: str,
    confirmation: str,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> CreatedAdmin:
    """Create the first administrator and an authenticated session atomically.

    One transaction writes the marker, the administrator, the opaque session
    and the audit row. Concurrency is serialized two ways:

    * no marker yet — the unique marker insert is the race barrier; a
      concurrent request that lost the race fails with an integrity error
      and rolls back before any administrator exists.
    * stale marker (no administrator row) — the marker row is locked
      (``SELECT ... FOR UPDATE``) and the administrator count re-checked
      after acquiring it, so only the lock winner repairs the marker and
      creates the account; the loser sees the winner's administrator and
      gets a conflict.
    """
    normalized = validate_credentials(username, password, confirmation)

    status = await get_setup_status(db)
    if status.state == "unavailable":
        raise SetupNotAvailable("Setup is temporarily unavailable. Retry shortly.")
    if status.state != "required":
        raise SetupAlreadyCompleted(
            "Setup has already been completed for this installation. Sign in "
            "with your administrator account."
        )

    # Hash before opening the transaction: bcrypt is slow by design and holding
    # a write transaction across it would block the database unnecessarily.
    password_hash = get_password_hash(password)

    now = datetime.now(UTC)
    # Lock a stale marker (if any) before writing anything, then re-check
    # for an administrator: a recovery request that waited on the lock now
    # observes the winner's committed account and must not create another.
    marker = await _marker(db, for_update=True)
    if marker is not None and await _admin_count(db) > 0:
        await _safe_rollback(db)
        raise SetupAlreadyCompleted(
            "Setup has already been completed for this installation. Sign in "
            "with your administrator account."
        )
    try:
        # The administrator row is flushed first only so its id is available
        # for the session, the audit row and the marker. Both land in the
        # same transaction.
        admin = AdminUser(
            username=normalized,
            password_hash=password_hash,
            is_active=True,
            last_login_at=now,
        )
        db.add(admin)
        await db.flush()

        marker_value = {
            "completed_at": now.isoformat(),
            "username": normalized,
        }
        if marker is None:
            marker = PlatformSetting(
                key=SETUP_MARKER_KEY,
                value=marker_value,
                updated_by=admin.id,
            )
            db.add(marker)
        else:
            # Repair the stale marker in place; unrelated platform
            # settings are untouched.
            marker.value = marker_value
            marker.updated_by = admin.id
            marker.version = int(marker.version or 1) + 1
        await db.flush()
    except IntegrityError as exc:
        await _safe_rollback(db)
        raise SetupConflict(
            "Setup was completed by another request. Sign in with the "
            "administrator account that was just created."
        ) from exc
    except Exception:
        await _safe_rollback(db)
        raise

    try:
        raw_token, expires_at = await _create_session(
            db, admin=admin, ip_address=ip_address, user_agent=user_agent, now=now
        )
        await admin_audit(
            db,
            action="admin.setup_completed",
            entity_type="admin_user",
            entity_id=str(admin.id),
            actor_id=normalized,
            actor_type="setup",
            details={"source": "first_run_setup"},
            commit=False,
        )
        await db.commit()
    except IntegrityError as exc:
        # Lost a race against another bootstrap between the flush and commit.
        await _safe_rollback(db)
        raise SetupConflict(
            "Setup was completed by another request. Sign in with the "
            "administrator account that was just created."
        ) from exc
    except Exception:
        await _safe_rollback(db)
        raise

    return CreatedAdmin(
        username=admin.username,
        admin_id=str(admin.id),
        raw_token=raw_token,
        expires_at=expires_at,
    )


async def _create_session(
    db: AsyncSession,
    *,
    admin: AdminUser,
    ip_address: str | None,
    user_agent: str | None,
    now: datetime,
) -> tuple[str, datetime]:
    """Mint the same opaque session the login endpoint issues (no commit)."""
    import secrets
    from datetime import timedelta

    from app.core.deps_admin import ADMIN_SESSION_ABSOLUTE_HOURS

    raw_token = secrets.token_urlsafe(32)
    expires_at = now + timedelta(hours=ADMIN_SESSION_ABSOLUTE_HOURS)
    db.add(
        AdminSession(
            admin_id=admin.id,
            token_hash=hash_admin_token(raw_token),
            expires_at=expires_at,
            last_seen_at=now,
            ip_address=ip_address,
            user_agent=(user_agent[:500] if user_agent else None),
        )
    )
    return raw_token, expires_at


__all__ = [
    "SETUP_MARKER_KEY",
    "CreatedAdmin",
    "SetupAlreadyCompleted",
    "SetupConflict",
    "SetupError",
    "SetupNotAvailable",
    "SetupStatus",
    "SetupValidationError",
    "_as_utc",
    "create_first_admin",
    "get_setup_status",
    "validate_credentials",
    "validate_new_password",
]
