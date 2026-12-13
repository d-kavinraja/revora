"""Local-operator admin password recovery via a short-lived single-use code.

The flow is deliberately terminal-first: an operator with shell access to the
machine that runs Revora mints a code with ``scripts/admin_cli.py
recovery-token``. Only the SHA-256 hash of the code is stored (in the existing
``platform_settings`` table, under one key), so a database leak does not hand
out a usable reset link and there is no permanent public reset URL. The raw
code is shown exactly once, in the local terminal.

Submitting the code on the browser recovery page verifies and consumes it in
one transaction: the password is replaced, the code row is deleted, every
existing admin session is revoked, and the reset is audited. A second
submission of the same code always fails.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import get_password_hash
from app.core.deps_admin import _as_utc
from app.models.admin import AdminUser
from app.models.platform import PlatformSetting
from app.services.admin_audit import admin_audit
from app.services.admin_auth import revoke_admin_sessions
from app.services.setup import validate_new_password

RECOVERY_SETTING_KEY = "admin.recovery"
RECOVERY_TOKEN_MINUTES = 15

_INVALID_MESSAGE = "The recovery code is invalid or has expired."


class RecoveryError(Exception):
    """A recovery attempt that must fail closed with a generic message."""

    status_code = 400

    def __init__(self, message: str = _INVALID_MESSAGE) -> None:
        super().__init__(message)
        self.message = message


def _hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.strip().encode("utf-8")).hexdigest()


async def _setting_row(db: AsyncSession, *, for_update: bool = False) -> PlatformSetting | None:
    stmt = select(PlatformSetting).where(PlatformSetting.key == RECOVERY_SETTING_KEY)
    if for_update:
        # Serializes concurrent submissions of the same code: the loser
        # re-reads the row after the winner commits and finds it gone.
        stmt = stmt.with_for_update()
    result = await db.execute(stmt)
    return result.scalars().first()


async def issue_recovery_token(
    db: AsyncSession, admin: AdminUser
) -> tuple[str, datetime]:
    """Mint a code for ``admin`` and persist only its hash.

    Any previously issued code is replaced. Returns the raw code exactly once
    (for the local terminal) plus its expiry. The caller must not persist or
    log the raw code.
    """
    raw_token = secrets.token_urlsafe(32)
    now = datetime.now(UTC)
    expires_at = now + timedelta(minutes=RECOVERY_TOKEN_MINUTES)
    value = {
        "token_hash": _hash_token(raw_token),
        "admin_id": str(admin.id),
        "username": admin.username,
        "expires_at": expires_at.isoformat(),
        "created_at": now.isoformat(),
    }
    row = await _setting_row(db, for_update=True)
    if row is None:
        db.add(
            PlatformSetting(
                key=RECOVERY_SETTING_KEY,
                value=value,
                updated_by=admin.id,
                version=1,
            )
        )
    else:
        row.value = value
        row.updated_by = admin.id
        row.version = int(row.version or 1) + 1
    await admin_audit(
        db,
        action="admin.recovery_issued",
        entity_type="admin_user",
        entity_id=str(admin.id),
        actor_id="cli",
        actor_type="system",
        details={"source": "cli", "expires_minutes": RECOVERY_TOKEN_MINUTES},
        commit=False,
    )
    await db.commit()
    return raw_token, expires_at


def _parse_expiry(raw: object) -> datetime | None:
    if not isinstance(raw, str) or not raw:
        return None
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        return None
    return _as_utc(parsed)


async def reset_password_with_token(
    db: AsyncSession,
    *,
    token: str,
    new_password: str,
    confirmation: str,
) -> str:
    """Verify + consume a recovery code and set a new password atomically.

    Returns the recovered username. Raises :class:`RecoveryError` with one
    generic message for a missing, expired, mismatched or already-used code,
    and :class:`SetupValidationError` for a password-rule failure (checked
    only after the code is proven, so the form can be corrected and retried
    without burning the code on a typo... except the code is single-use, so a
    validation failure deliberately leaves it unconsumed for one correction).
    """
    row = await _setting_row(db, for_update=True)
    if row is None or not isinstance(row.value, dict):
        raise RecoveryError()
    stored = row.value
    expires_at = _parse_expiry(stored.get("expires_at"))
    if expires_at is None or expires_at <= datetime.now(UTC):
        await db.delete(row)
        await db.commit()
        raise RecoveryError()
    presented = _hash_token(token or "")
    expected = str(stored.get("token_hash") or "")
    if not expected or not hmac.compare_digest(presented, expected):
        raise RecoveryError()

    admin_id_raw = str(stored.get("admin_id") or "")
    try:
        admin_id = uuid.UUID(admin_id_raw)
    except ValueError:
        raise RecoveryError() from None
    admin = await db.get(AdminUser, admin_id)
    if admin is None:
        # The account is gone; the code must not survive it.
        await db.delete(row)
        await db.commit()
        raise RecoveryError()

    validate_new_password(new_password, confirmation)

    admin.password_hash = get_password_hash(new_password)
    admin.failed_login_count = 0
    admin.locked_until = None
    await revoke_admin_sessions(db, admin=admin)
    await db.delete(row)
    await admin_audit(
        db,
        action="admin.password_reset_recovery",
        entity_type="admin_user",
        entity_id=str(admin.id),
        actor_id=admin.username,
        actor_type="system",
        details={"source": "recovery_token"},
        commit=False,
    )
    await db.commit()
    return admin.username


__all__ = [
    "RECOVERY_SETTING_KEY",
    "RECOVERY_TOKEN_MINUTES",
    "RecoveryError",
    "issue_recovery_token",
    "reset_password_with_token",
]
