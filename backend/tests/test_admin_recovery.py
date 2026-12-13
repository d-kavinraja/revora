"""Administrator password recovery: CLI-issued codes, session invalidation,
and the deleted-account/stale-cookie behaviour the browser depends on.

All rows live in the suite's in-memory SQLite database; the real workspace
and databases are never touched.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import delete, select

from app.core.auth import verify_password
from app.core.deps_admin import ADMIN_SESSION_COOKIE
from app.models.admin import AdminSession, AdminUser
from app.models.platform import PlatformSetting
from app.services import admin_recovery
from app.services.admin_auth import create_admin_session, provision_admin
from app.services.setup import SETUP_MARKER_KEY, SetupValidationError

OLD_PASSWORD = "old-password-for-tests"
NEW_PASSWORD = "new-password-for-tests"
LOGIN_URL = "/api/v1/admin/auth/login"
RECOVER_URL = "/api/v1/setup/recover"


@pytest.fixture(autouse=True)
def _reset_rate_limits():
    from app.middleware.rate_limit import limiter

    limiter.reset()
    yield
    limiter.reset()


async def _admin(db, username="owner"):
    admin = await provision_admin(db, username=username, password=OLD_PASSWORD)
    db.add(
        PlatformSetting(
            key=SETUP_MARKER_KEY,
            value={"username": username},
            updated_by=admin.id,
        )
    )
    await db.commit()
    return admin


async def _session(db, admin) -> str:
    raw, _expires = await create_admin_session(
        db, admin=admin, ip_address="127.0.0.1", user_agent="pytest"
    )
    await db.commit()
    return raw


async def test_issue_stores_only_the_hash_and_reset_consumes_it(test_db):
    admin = await _admin(test_db)
    raw_token, expires_at = await admin_recovery.issue_recovery_token(test_db, admin)
    assert expires_at > datetime.now(UTC)

    row = (
        await test_db.execute(
            select(PlatformSetting).where(
                PlatformSetting.key == admin_recovery.RECOVERY_SETTING_KEY
            )
        )
    ).scalars().one()
    assert row.value["token_hash"] != raw_token
    assert len(row.value["token_hash"]) == 64
    assert raw_token not in str(row.value)

    username = await admin_recovery.reset_password_with_token(
        test_db,
        token=raw_token,
        new_password=NEW_PASSWORD,
        confirmation=NEW_PASSWORD,
    )
    assert username == "owner"
    assert verify_password(NEW_PASSWORD, admin.password_hash)
    assert not verify_password(OLD_PASSWORD, admin.password_hash)

    # Single use: the row is gone and a replay fails closed.
    remaining = (
        await test_db.execute(
            select(PlatformSetting).where(
                PlatformSetting.key == admin_recovery.RECOVERY_SETTING_KEY
            )
        )
    ).scalars().all()
    assert remaining == []
    with pytest.raises(admin_recovery.RecoveryError):
        await admin_recovery.reset_password_with_token(
            test_db,
            token=raw_token,
            new_password=NEW_PASSWORD,
            confirmation=NEW_PASSWORD,
        )


async def test_reset_revokes_existing_sessions(test_db):
    admin = await _admin(test_db)
    await _session(test_db, admin)
    raw_token, _ = await admin_recovery.issue_recovery_token(test_db, admin)

    await admin_recovery.reset_password_with_token(
        test_db,
        token=raw_token,
        new_password=NEW_PASSWORD,
        confirmation=NEW_PASSWORD,
    )
    sessions = (await test_db.execute(select(AdminSession))).scalars().all()
    assert sessions
    assert all(session.revoked_at is not None for session in sessions)


async def test_wrong_token_fails_without_burning_the_real_one(test_db):
    admin = await _admin(test_db)
    raw_token, _ = await admin_recovery.issue_recovery_token(test_db, admin)

    with pytest.raises(admin_recovery.RecoveryError):
        await admin_recovery.reset_password_with_token(
            test_db,
            token="not-the-issued-code",
            new_password=NEW_PASSWORD,
            confirmation=NEW_PASSWORD,
        )
    # A password typo after presenting the right code also leaves it usable.
    with pytest.raises(SetupValidationError):
        await admin_recovery.reset_password_with_token(
            test_db,
            token=raw_token,
            new_password="short",
            confirmation="short",
        )
    await admin_recovery.reset_password_with_token(
        test_db,
        token=raw_token,
        new_password=NEW_PASSWORD,
        confirmation=NEW_PASSWORD,
    )
    assert verify_password(NEW_PASSWORD, admin.password_hash)


async def test_expired_token_is_rejected_and_removed(test_db):
    admin = await _admin(test_db)
    raw_token, _ = await admin_recovery.issue_recovery_token(test_db, admin)
    row = (
        await test_db.execute(
            select(PlatformSetting).where(
                PlatformSetting.key == admin_recovery.RECOVERY_SETTING_KEY
            )
        )
    ).scalars().one()
    row.value = {
        **row.value,
        "expires_at": (datetime.now(UTC) - timedelta(minutes=1)).isoformat(),
    }
    await test_db.commit()

    with pytest.raises(admin_recovery.RecoveryError):
        await admin_recovery.reset_password_with_token(
            test_db,
            token=raw_token,
            new_password=NEW_PASSWORD,
            confirmation=NEW_PASSWORD,
        )
    remaining = (
        await test_db.execute(
            select(PlatformSetting).where(
                PlatformSetting.key == admin_recovery.RECOVERY_SETTING_KEY
            )
        )
    ).scalars().all()
    assert remaining == []


async def test_recovery_endpoint_then_login_with_new_password(test_db, anon_client):
    admin = await _admin(test_db)
    raw_token, _ = await admin_recovery.issue_recovery_token(test_db, admin)

    response = anon_client.post(
        RECOVER_URL,
        json={
            "token": raw_token,
            "password": NEW_PASSWORD,
            "confirmation": NEW_PASSWORD,
        },
    )
    assert response.status_code == 200, response.text
    assert response.json() == {"username": "owner"}
    assert raw_token not in response.text
    # No session is minted by a reset; the operator signs in normally.
    assert not response.cookies.get(ADMIN_SESSION_COOKIE)

    old_login = anon_client.post(
        LOGIN_URL, json={"username": "owner", "password": OLD_PASSWORD}
    )
    assert old_login.status_code == 401

    new_login = anon_client.post(
        LOGIN_URL, json={"username": "owner", "password": NEW_PASSWORD}
    )
    assert new_login.status_code == 200, new_login.text
    assert anon_client.cookies.get(ADMIN_SESSION_COOKIE)


async def test_recovery_endpoint_rejects_unknown_code_without_echoing_it(
    test_db, anon_client
):
    await _admin(test_db)
    response = anon_client.post(
        RECOVER_URL,
        json={
            "token": "attacker-guess-value",
            "password": NEW_PASSWORD,
            "confirmation": NEW_PASSWORD,
        },
    )
    assert response.status_code == 400
    assert "attacker-guess-value" not in response.text


async def test_deleted_admin_session_is_rejected_and_cookie_cleared(
    test_db, admin_client, admin_user
):
    ok = admin_client.get("/api/v1/admin/auth/session")
    assert ok.status_code == 200

    # Simulate the account disappearing from the database (orphan session).
    await test_db.execute(delete(AdminUser).where(AdminUser.id == admin_user.id))
    await test_db.commit()

    rejected = admin_client.get("/api/v1/admin/auth/session")
    assert rejected.status_code == 401
    set_cookie = "; ".join(rejected.headers.get_list("set-cookie"))
    assert ADMIN_SESSION_COOKIE in set_cookie
    assert "Max-Age=0" in set_cookie or "Expires=" in set_cookie


async def test_reset_via_endpoint_invalidates_the_old_cookie(
    test_db, admin_client, admin_user
):
    raw_token, _ = await admin_recovery.issue_recovery_token(test_db, admin_user)
    reset = admin_client.post(
        RECOVER_URL,
        json={
            "token": raw_token,
            "password": NEW_PASSWORD,
            "confirmation": NEW_PASSWORD,
        },
    )
    assert reset.status_code == 200, reset.text

    rejected = admin_client.get("/api/v1/admin/auth/session")
    assert rejected.status_code == 401


async def test_setup_status_allows_recovery_after_last_admin_deleted(
    test_db, anon_client
):
    admin = await _admin(test_db)
    assert anon_client.get("/api/v1/setup/status").json()["state"] == "complete"

    await test_db.execute(delete(AdminUser).where(AdminUser.id == admin.id))
    await test_db.commit()

    body = anon_client.get("/api/v1/setup/status").json()
    assert body["state"] == "required"
    assert body["setup_required"] is True
