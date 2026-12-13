"""First-run setup: state machine, admin bootstrap, races and recovery.

Setup is decided by the control-plane database (``admin_users`` + the
``setup.admin_bootstrap`` marker), never by the presence of an ``.env`` file.
These tests use ``anon_client`` (real auth dependencies) so they exercise the
actual cookie and rate-limit path.
"""

import pytest
from sqlalchemy import delete, func, select

from app.core.deps_admin import ADMIN_SESSION_COOKIE, hash_admin_token
from app.models.admin import AdminSession, AdminUser
from app.models.platform import PlatformSetting
from app.services.admin_auth import provision_admin
from app.services.setup import SETUP_MARKER_KEY, get_setup_status

VALID_PASSWORD = "correct-horse-battery-staple"


async def _clear_admins(db):
    await db.execute(delete(AdminSession))
    await db.execute(delete(AdminUser))
    await db.execute(
        delete(PlatformSetting).where(PlatformSetting.key == SETUP_MARKER_KEY)
    )
    await db.commit()


@pytest.fixture(autouse=True)
def _reset_setup_rate_limit():
    """Keep the 5/minute limiter from bleeding across tests."""
    from app.middleware.rate_limit import limiter

    limiter.reset()
    yield
    limiter.reset()


@pytest.fixture
async def fresh_install(test_db, anon_client):
    """A database with no administrator and no setup marker."""
    await _clear_admins(test_db)
    return anon_client


# ---------------------------------------------------------------------------
# State machine
# ---------------------------------------------------------------------------


async def test_fresh_install_requires_setup(fresh_install):
    response = fresh_install.get("/api/v1/setup/status")
    assert response.status_code == 200
    body = response.json()
    assert body["state"] == "required"
    assert body["setup_required"] is True
    assert response.headers["cache-control"] == "no-store"


async def test_existing_admin_completes_setup(admin_client, admin_user):
    body = admin_client.get("/api/v1/setup/status").json()
    assert body["state"] == "complete"
    assert body["setup_required"] is False


async def test_stale_marker_without_admin_requires_setup_and_recovers(
    test_db, fresh_install
):
    """A completion marker without an administrator must not lock the
    operator out: the database (no admin row) is the source of truth, so
    status is `required`, the proxy redirects to /setup, and a successful
    submit repairs the marker in the same transaction."""
    test_db.add(PlatformSetting(key=SETUP_MARKER_KEY, value={"username": "gone"}))
    await test_db.commit()

    body = fresh_install.get("/api/v1/setup/status").json()
    assert body["state"] == "required"
    assert body["setup_required"] is True
    assert "stale" in (body["detail"] or "").lower()

    response = fresh_install.post(
        "/api/v1/setup/initialize",
        json={
            "username": "recovered",
            "password": VALID_PASSWORD,
            "confirmation": VALID_PASSWORD,
        },
    )
    assert response.status_code == 201, response.text
    assert fresh_install.cookies.get(ADMIN_SESSION_COOKIE)

    # Exactly one administrator, with a bcrypt hash (never the plaintext).
    admins = (
        await test_db.execute(select(AdminUser))
    ).scalars().all()
    assert len(admins) == 1
    assert admins[0].username == "recovered"
    assert admins[0].password_hash.startswith("$2")
    assert admins[0].password_hash != VALID_PASSWORD

    # The stale marker was repaired in place (same row, version bumped).
    marker = (
        await test_db.execute(
            select(PlatformSetting).where(PlatformSetting.key == SETUP_MARKER_KEY)
        )
    ).scalars().first()
    assert marker is not None
    assert marker.value["username"] == "recovered"
    assert marker.version == 2

    # Setup is complete again and closed to further web bootstraps.
    assert fresh_install.get("/api/v1/setup/status").json()["state"] == "complete"
    again = fresh_install.post(
        "/api/v1/setup/initialize",
        json={
            "username": "intruder",
            "password": VALID_PASSWORD,
            "confirmation": VALID_PASSWORD,
        },
    )
    assert again.status_code == 409
    assert (
        await test_db.execute(select(func.count()).select_from(AdminUser))
    ).scalar_one() == 1

    # The recovered administrator can sign in through the normal path.
    assert fresh_install.get("/api/v1/admin/auth/session").status_code == 200


async def test_stale_marker_recovery_failure_rolls_back(test_db, fresh_install, monkeypatch):
    """A failed recovery creates no administrator and setup stays required.

    (The shared test session wraps everything in one outer transaction, so
    the service rollback also discards the marker row the test seeded;
    the production guarantee — committed rows survive a rollback of
    uncommitted work — is the same code path the fresh-install rollback
    test above exercises.)
    """
    from app.services import setup as setup_service

    test_db.add(PlatformSetting(key=SETUP_MARKER_KEY, value={"username": "gone"}))
    await test_db.commit()

    async def boom(*args, **kwargs):
        raise RuntimeError("session store unavailable")

    monkeypatch.setattr(setup_service, "_create_session", boom)
    with pytest.raises(RuntimeError):
        await setup_service.create_first_admin(
            test_db,
            username="recovered",
            password=VALID_PASSWORD,
            confirmation=VALID_PASSWORD,
        )
    assert (
        await test_db.execute(select(func.count()).select_from(AdminUser))
    ).scalar_one() == 0
    body = fresh_install.get("/api/v1/setup/status").json()
    assert body["state"] == "required"
    assert body["setup_required"] is True


async def test_deleted_admin_session_is_rejected_and_setup_reopens(
    test_db, fresh_install
):
    """Critical scenario: log in, delete the admin record directly, then
    keep using the same browser/cookie.

    The cookie alone must never authenticate again (the session is
    validated against the actual admin_users row), setup status must
    report `required` so the edge proxy redirects every page to /setup,
    and the setup form must be able to create a replacement admin.
    """
    created = fresh_install.post(
        "/api/v1/setup/initialize",
        json={
            "username": "owner",
            "password": VALID_PASSWORD,
            "confirmation": VALID_PASSWORD,
        },
    )
    assert created.status_code == 201, created.text
    assert fresh_install.cookies.get(ADMIN_SESSION_COOKIE)
    assert fresh_install.get("/api/v1/admin/auth/session").status_code == 200

    # Delete the administrator record directly, as an operator would.
    await test_db.execute(delete(AdminUser).where(AdminUser.username == "owner"))
    await test_db.commit()

    # The old cookie is still in the jar, but it authenticates nothing.
    assert fresh_install.cookies.get(ADMIN_SESSION_COOKIE)
    assert fresh_install.get("/api/v1/admin/auth/session").status_code == 401
    assert fresh_install.get("/api/v1/admin/environment").status_code == 401

    # Setup status reflects the database, not the cookie or the marker.
    body = fresh_install.get("/api/v1/setup/status").json()
    assert body["state"] == "required"
    assert body["setup_required"] is True

    # A replacement administrator can be created through setup…
    replacement = fresh_install.post(
        "/api/v1/setup/initialize",
        json={
            "username": "replacement",
            "password": VALID_PASSWORD,
            "confirmation": VALID_PASSWORD,
        },
    )
    assert replacement.status_code == 201, replacement.text

    # …exactly one account exists, and its session works immediately.
    admins = (await test_db.execute(select(AdminUser))).scalars().all()
    assert [admin.username for admin in admins] == ["replacement"]
    assert fresh_install.get("/api/v1/admin/auth/session").status_code == 200
    assert fresh_install.get("/api/v1/setup/status").json()["state"] == "complete"


async def test_admin_without_marker_is_complete(test_db, fresh_install):
    await provision_admin(
        test_db, username="nomarker", password="a-long-enough-password"
    )
    body = fresh_install.get("/api/v1/setup/status").json()
    assert body["state"] == "complete"
    assert body["setup_required"] is False


async def test_inactive_admin_still_means_setup_complete(test_db, fresh_install):
    admin = await provision_admin(
        test_db, username="dormant", password="a-long-enough-password"
    )
    admin.is_active = False
    await test_db.commit()

    body = fresh_install.get("/api/v1/setup/status").json()
    assert body["state"] == "complete"


async def test_unreadable_database_reports_unavailable(test_db, monkeypatch):
    async def _boom(*args, **kwargs):
        raise RuntimeError("database is down")

    monkeypatch.setattr("app.services.setup._admin_count", _boom)
    status = await get_setup_status(test_db)
    assert status.state == "unavailable"
    assert status.setup_required is False


# ---------------------------------------------------------------------------
# First administrator creation
# ---------------------------------------------------------------------------


async def test_initialize_creates_admin_and_signs_in(test_db, fresh_install):
    response = fresh_install.post(
        "/api/v1/setup/initialize",
        json={
            "username": "Owner",
            "password": VALID_PASSWORD,
            "confirmation": VALID_PASSWORD,
        },
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["username"] == "owner"
    assert set(body) == {"username", "expires_at"}
    # The session token must never appear in the response body.
    assert "token" not in response.text.lower()

    # The HttpOnly cookie is set and resolves to a persisted, hashed session.
    cookie = fresh_install.cookies.get(ADMIN_SESSION_COOKIE)
    assert cookie
    session = (
        await test_db.execute(
            select(AdminSession).where(AdminSession.token_hash == hash_admin_token(cookie))
        )
    ).scalars().first()
    assert session is not None

    # The same cookie authenticates the admin console immediately.
    session_response = fresh_install.get("/api/v1/admin/auth/session")
    assert session_response.status_code == 200
    assert session_response.json()["username"] == "owner"

    admin = (
        await test_db.execute(select(AdminUser).where(AdminUser.username == "owner"))
    ).scalars().first()
    assert admin is not None
    assert admin.password_hash != VALID_PASSWORD
    assert admin.password_hash.startswith("$2")

    marker = (
        await test_db.execute(
            select(PlatformSetting).where(PlatformSetting.key == SETUP_MARKER_KEY)
        )
    ).scalars().first()
    assert marker is not None

    # Setup is now permanently closed.
    assert fresh_install.get("/api/v1/setup/status").json()["state"] == "complete"
    again = fresh_install.post(
        "/api/v1/setup/initialize",
        json={
            "username": "intruder",
            "password": VALID_PASSWORD,
            "confirmation": VALID_PASSWORD,
        },
    )
    assert again.status_code == 409


async def test_initialize_is_audited_without_secrets(test_db, fresh_install):
    from app.models.audit import AuditLog

    response = fresh_install.post(
        "/api/v1/setup/initialize",
        json={
            "username": "audited",
            "password": VALID_PASSWORD,
            "confirmation": VALID_PASSWORD,
        },
    )
    assert response.status_code == 201
    rows = (
        await test_db.execute(
            select(AuditLog).where(AuditLog.action == "admin.setup_completed")
        )
    ).scalars().all()
    assert len(rows) == 1
    serialized = str(rows[0].details)
    assert VALID_PASSWORD not in serialized
    assert "password" not in serialized.lower()


@pytest.mark.parametrize(
    "payload,detail_fragment",
    [
        ({"username": "ab", "password": VALID_PASSWORD, "confirmation": VALID_PASSWORD}, "Username"),
        ({"username": "ok_name", "password": "short", "confirmation": "short"}, "at least"),
        ({"username": "ok_name", "password": VALID_PASSWORD, "confirmation": "different-password"}, "confirmation"),
        ({"username": "bad name", "password": VALID_PASSWORD, "confirmation": VALID_PASSWORD}, "Username"),
        ({"username": " padded", "password": VALID_PASSWORD, "confirmation": VALID_PASSWORD}, "Username"),
        (
            {"username": "ok_name", "password": VALID_PASSWORD + " ", "confirmation": VALID_PASSWORD + " "},
            "space",
        ),
    ],
)
async def test_initialize_rejects_invalid_credentials(
    test_db, fresh_install, payload, detail_fragment
):
    response = fresh_install.post("/api/v1/setup/initialize", json=payload)
    assert response.status_code in (400, 422)
    assert detail_fragment in response.text
    # Nothing was created and the form stays available.
    assert (
        await test_db.execute(select(func.count()).select_from(AdminUser))
    ).scalar_one() == 0
    assert fresh_install.get("/api/v1/setup/status").json()["state"] == "required"


async def test_initialize_rejects_overlong_bcrypt_password(fresh_install):
    long_password = "é" * 40  # 80 UTF-8 bytes, over bcrypt's 72-byte limit
    response = fresh_install.post(
        "/api/v1/setup/initialize",
        json={
            "username": "ok_name",
            "password": long_password,
            "confirmation": long_password,
        },
    )
    assert response.status_code == 400
    assert "72 bytes" in response.json()["detail"]


async def test_initialize_error_never_echoes_password(fresh_install):
    secret = "do-not-reflect-this-value"
    response = fresh_install.post(
        "/api/v1/setup/initialize",
        json={"username": "ok_name", "password": secret, "confirmation": "x" * 30},
    )
    assert response.status_code == 400
    assert secret not in response.text


async def test_initialize_refuses_unknown_fields(fresh_install):
    response = fresh_install.post(
        "/api/v1/setup/initialize",
        json={
            "username": "ok_name",
            "password": VALID_PASSWORD,
            "confirmation": VALID_PASSWORD,
            "is_active": False,
        },
    )
    assert response.status_code == 422


async def test_second_initialize_is_rejected_and_adds_no_admin(test_db, fresh_install):
    """Setup is one-shot: a second bootstrap cannot add another administrator."""
    from app.services import setup as setup_service

    first = await setup_service.create_first_admin(
        test_db,
        username="firstadmin",
        password=VALID_PASSWORD,
        confirmation=VALID_PASSWORD,
    )
    assert first.username == "firstadmin"

    with pytest.raises(setup_service.SetupAlreadyCompleted) as second:
        await setup_service.create_first_admin(
            test_db,
            username="secondadmin",
            password=VALID_PASSWORD,
            confirmation=VALID_PASSWORD,
        )
    assert second.value.status_code == 409

    assert (
        await test_db.execute(select(func.count()).select_from(AdminUser))
    ).scalar_one() == 1
    assert (
        await test_db.execute(
            select(func.count()).where(AdminUser.username == "secondadmin")
        )
    ).scalar_one() == 0


async def test_lost_race_integrity_error_maps_to_conflict(
    test_db, fresh_install, monkeypatch
):
    """The unique marker insert is the race barrier.

    Two requests can both pass the "required" read before either writes the
    marker. The loser's marker flush raises IntegrityError, which must become a
    409 and roll back the half-written administrator row.
    """
    from sqlalchemy.exc import IntegrityError
    from sqlalchemy.ext.asyncio import AsyncSession

    from app.services import setup as setup_service

    real_flush = AsyncSession.flush
    calls = {"count": 0}

    async def racing_flush(self, *args, **kwargs):
        calls["count"] += 1
        # 1st flush = administrator row, 2nd = the one-shot setup marker.
        if calls["count"] >= 2:
            raise IntegrityError(
                "INSERT INTO platform_settings", {}, Exception("UNIQUE constraint failed")
            )
        return await real_flush(self, *args, **kwargs)

    monkeypatch.setattr(AsyncSession, "flush", racing_flush)

    with pytest.raises(setup_service.SetupConflict) as lost_race:
        await setup_service.create_first_admin(
            test_db,
            username="secondadmin",
            password=VALID_PASSWORD,
            confirmation=VALID_PASSWORD,
        )
    assert lost_race.value.status_code == 409
    assert (
        await test_db.execute(select(func.count()).select_from(AdminUser))
    ).scalar_one() == 0


async def test_failed_session_insert_rolls_back_the_admin(test_db, fresh_install, monkeypatch):
    """An error after the admin row is flushed leaves no partial state."""
    from app.services import setup as setup_service

    async def boom(*args, **kwargs):
        raise RuntimeError("session store unavailable")

    monkeypatch.setattr(setup_service, "_create_session", boom)
    with pytest.raises(RuntimeError):
        await setup_service.create_first_admin(
            test_db,
            username="rollback",
            password=VALID_PASSWORD,
            confirmation=VALID_PASSWORD,
        )
    assert (
        await test_db.execute(select(func.count()).select_from(AdminUser))
    ).scalar_one() == 0
    assert (
        await test_db.execute(
            select(func.count()).where(PlatformSetting.key == SETUP_MARKER_KEY)
        )
    ).scalar_one() == 0


async def test_existing_admin_credentials_are_untouched(test_db, fresh_install):
    original = await provision_admin(
        test_db, username="original", password="the-original-password-1"
    )
    original_hash = original.password_hash
    original_id = original.id

    response = fresh_install.post(
        "/api/v1/setup/initialize",
        json={
            "username": "original",
            "password": "a-totally-different-password",
            "confirmation": "a-totally-different-password",
        },
    )
    assert response.status_code == 409
    await test_db.refresh(original)
    assert original.password_hash == original_hash
    assert original.id == original_id


# ---------------------------------------------------------------------------
# Routing / namespace contracts
# ---------------------------------------------------------------------------


async def test_setup_routes_are_not_in_admin_namespace(fresh_install):
    """The admin namespace stays strictly authenticated."""
    for path in ("/api/v1/admin/setup/status", "/api/v1/admin/setup/initialize"):
        assert fresh_install.get(path).status_code in (401, 404, 405)


async def test_setup_status_is_exempt_from_maintenance(test_db, fresh_install):
    from app.services.platform_settings import platform_settings_service

    _state, _prior, conflict = await platform_settings_service.set_maintenance(
        test_db, {"enabled": True}
    )
    assert conflict is None
    await test_db.commit()
    try:
        # A gated API route is blocked, while setup keeps answering so an
        # operator can still reach the first-run form.
        assert fresh_install.get("/api/v1/dashboard/stats").status_code == 503
        assert fresh_install.get("/api/v1/setup/status").status_code == 200
    finally:
        await platform_settings_service.set_maintenance(test_db, {"enabled": False})
        await test_db.commit()
