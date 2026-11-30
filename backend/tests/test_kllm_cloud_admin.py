"""Admin and user-surface tests for kLLM Cloud (all network calls mocked).

The admin namespace is exercised with real admin-session auth. Discovery and
warm-probe are patched so no request ever leaves the process; approval state is
verified in the database, and every response is checked for URL/key leakage.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from sqlalchemy import select

from app.core import config as config_module
from app.middleware.rate_limit import limiter
from app.models.audit import AuditLog
from app.services import kllm_cloud_service as service
from app.services.model_overrides import model_overrides_service
from app.services.platform_settings import platform_settings_service

CHAT_ID = "qwen3.8-27b"
KEY = service.cloud_key(CHAT_ID)


@pytest.fixture(autouse=True)
def _reset(monkeypatch):
    limiter.reset()
    service.invalidate_cache()
    monkeypatch.setattr(config_module.settings, "KLLM_CLOUD_ENABLED", True, raising=False)
    monkeypatch.setattr(config_module.settings, "KLLM_CLOUD_BASE_URL", "http://127.0.0.1:8080", raising=False)
    monkeypatch.setattr(config_module.settings, "KLLM_CLOUD_API_KEY", "sk-kllm-test-only", raising=False)
    monkeypatch.setattr(config_module.settings, "KLLM_CLOUD_ALLOW_HTTP", True, raising=False)
    monkeypatch.setattr(config_module.settings, "APP_ENV", "testing", raising=False)
    yield
    limiter.reset()
    service.invalidate_cache()


def _model(**overrides) -> service.CloudModel:
    base = {
        "model_id": CHAT_ID,
        "display_name": "Qwen3.8 27B",
        "kind": "chat",
        "family": "Qwen3.8",
        "context_window": 131072,
        "approved": True,
        "available": True,
        "ready": True,
        "reason_code": "ready",
    }
    base.update(overrides)
    return service.CloudModel(**base)


def _snapshot(models=None, *, enabled=True) -> service.CloudSnapshot:
    return service.CloudSnapshot(
        enabled=enabled,
        configured=True,
        reachable=enabled,
        models=models if models is not None else [_model()],
        counts={"advertised": 101, "canonical_chat": 26, "swarm": 9, "media": 11, "aliases": 54, "approved": 1},
        cache_ttl_s=60.0,
        fetched_at=1.0,
    )


@pytest.fixture
def fake_relay(monkeypatch):
    async def fake_snapshot(db, *, force=False, surface="chat"):
        return _snapshot()

    async def fake_warm(*, force=False):
        return {"state": "no_backend", "checked_at": datetime.now(UTC).isoformat()}

    monkeypatch.setattr(service, "get_snapshot", fake_snapshot)
    monkeypatch.setattr(service, "probe_backend_warm", fake_warm)


async def test_admin_cloud_routes_require_an_admin_session(anon_client, client):
    # No session at all is unauthenticated...
    assert anon_client.get("/api/v1/admin/kllm-cloud").status_code == 401
    # ...and a user session never authenticates the admin namespace either.
    for response in (
        client.get("/api/v1/admin/kllm-cloud"),
        client.post("/api/v1/admin/kllm-cloud/refresh"),
        client.post("/api/v1/admin/kllm-cloud/warm-probe"),
        client.put(
            "/api/v1/admin/kllm-cloud/models/" + CHAT_ID, json={"approved": True}
        ),
        client.delete("/api/v1/admin/kllm-cloud/models/" + CHAT_ID),
    ):
        assert response.status_code == 401, response.text


async def test_diagnostics_never_expose_the_relay_or_its_credentials(
    admin_client, fake_relay
):
    response = admin_client.get("/api/v1/admin/kllm-cloud")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["provider"] == "kllm-cloud"
    assert body["name"] == "kLLM Cloud"
    assert body["credential_configured"] is True
    assert body["overlay"] == {"canonical_chat": 26, "swarm": 9, "media": 11, "aliases": 54}
    assert body["backend_warm"]["state"] == "no_backend"
    assert body["models"][0]["model_id"] == CHAT_ID
    text = response.text
    assert "sk-kllm-test-only" not in text
    assert "127.0.0.1" not in text
    assert "8080" not in text
    assert "KLLM_CLOUD_API_KEY" not in text


async def test_approval_persists_and_is_audited(admin_client, fake_relay, test_db):
    response = admin_client.put(
        "/api/v1/admin/kllm-cloud/models/" + KEY,
        json={"approved": True, "chat_enabled": True, "review_enabled": True},
    )
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "updated"
    row = await model_overrides_service.get_row(test_db, "kllm-cloud", CHAT_ID)
    assert row is not None
    assert row.status == "available"
    assert row.chat_enabled is True and row.review_enabled is True
    audit = (
        await test_db.execute(
            select(AuditLog).where(
                AuditLog.action == "admin.kllm_cloud_model_approved"
            )
        )
    ).scalars().all()
    assert audit and audit[0].entity_id == "kllm-cloud:" + CHAT_ID


async def test_surface_toggles_are_independent(admin_client, fake_relay, test_db):
    admin_client.put(
        "/api/v1/admin/kllm-cloud/models/" + CHAT_ID, json={"approved": True}
    )
    response = admin_client.put(
        "/api/v1/admin/kllm-cloud/models/" + CHAT_ID,
        json={"chat_enabled": False, "review_enabled": True},
    )
    assert response.status_code == 200, response.text
    row = await model_overrides_service.get_row(test_db, "kllm-cloud", CHAT_ID)
    assert row.chat_enabled is False
    assert row.review_enabled is True


async def test_revoke_deletes_the_approval_row(admin_client, fake_relay, test_db):
    admin_client.put(
        "/api/v1/admin/kllm-cloud/models/" + CHAT_ID, json={"approved": True}
    )
    response = admin_client.delete("/api/v1/admin/kllm-cloud/models/" + CHAT_ID)
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "revoked"
    assert await model_overrides_service.get_row(test_db, "kllm-cloud", CHAT_ID) is None


async def test_media_models_cannot_be_approved(admin_client, fake_relay):
    response = admin_client.put(
        "/api/v1/admin/kllm-cloud/models/sdxl-turbo", json={"approved": True}
    )
    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "model_not_selectable"


async def test_empty_update_is_rejected(admin_client, fake_relay):
    response = admin_client.put(
        "/api/v1/admin/kllm-cloud/models/" + CHAT_ID, json={}
    )
    assert response.status_code == 400


async def test_user_status_is_feature_gated(client, test_db, fake_relay):
    await platform_settings_service.set_flag(
        test_db, "kllm_cloud_page", status="disabled", message=None
    )
    await test_db.commit()
    blocked = client.get("/api/v1/kllm-cloud/status")
    assert blocked.status_code == 503
    assert blocked.json()["code"] == "feature_disabled"

    await platform_settings_service.set_flag(test_db, "kllm_cloud_page", status="enabled")
    await test_db.commit()
    response = client.get("/api/v1/kllm-cloud/status")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["provider"] == "kllm-cloud"
    assert body["attribution"] == "Managed by Revora"
    assert [m["key"] for m in body["models"]] == [KEY]
    assert "127.0.0.1" not in response.text


# --- F-05: invalid model keys are typed client errors ----------------------


async def _audit_count(db, action: str):
    from sqlalchemy import func

    return await db.scalar(
        select(func.count()).select_from(AuditLog).where(AuditLog.action == action)
    )


@pytest.mark.parametrize(
    "suffix", [" ", "kllm-cloud:", "not-a-real-model", "sdxl-turbo"]
)
async def test_invalid_model_keys_never_500(admin_client, fake_relay, test_db, suffix):
    from urllib.parse import quote

    response = admin_client.put(
        "/api/v1/admin/kllm-cloud/models/" + quote(suffix, safe=""),
        json={"approved": True},
    )
    assert response.status_code == 400, response.text
    detail = response.json()["detail"]
    assert isinstance(detail, dict) and detail["code"]
    assert "sk-kllm-test-only" not in response.text
    assert "127.0.0.1" not in response.text
    assert await _audit_count(test_db, "admin.kllm_cloud_model_approved") == 0


async def test_alias_keys_are_typed_errors_for_put_and_delete(admin_client, fake_relay, test_db):
    from app.services import kllm_cloud_catalog as catalog

    alias = next(iter(catalog.ALIASES))
    put_response = admin_client.put(
        "/api/v1/admin/kllm-cloud/models/" + alias, json={"approved": True}
    )
    assert put_response.status_code == 400, put_response.text
    assert put_response.json()["detail"]["code"] == "model_not_selectable"

    delete_response = admin_client.delete("/api/v1/admin/kllm-cloud/models/" + alias)
    assert delete_response.status_code == 400, delete_response.text
    assert delete_response.json()["detail"]["code"] == "model_not_selectable"
    assert await _audit_count(test_db, "admin.kllm_cloud_model_approved") == 0
    assert await _audit_count(test_db, "admin.kllm_cloud_model_revoked") == 0


async def test_media_keys_are_typed_errors_for_delete(admin_client, fake_relay, test_db):
    response = admin_client.delete("/api/v1/admin/kllm-cloud/models/sdxl-turbo")
    assert response.status_code == 400, response.text
    assert response.json()["detail"]["code"] == "model_not_selectable"
    assert await _audit_count(test_db, "admin.kllm_cloud_model_revoked") == 0


async def test_unknown_canonical_key_is_a_typed_error(admin_client, fake_relay, test_db):
    response = admin_client.put(
        "/api/v1/admin/kllm-cloud/models/kllm-cloud:definitely-not-real",
        json={"approved": True},
    )
    assert response.status_code == 400, response.text
    assert response.json()["detail"]["code"] == "model_not_selectable"
    assert await _audit_count(test_db, "admin.kllm_cloud_model_approved") == 0


# --- F-14: no-op updates never emit mutation audit events ------------------


async def test_repeated_approval_is_a_noop_without_an_audit_row(admin_client, fake_relay, test_db):
    first = admin_client.put(
        "/api/v1/admin/kllm-cloud/models/" + CHAT_ID, json={"approved": True}
    )
    assert first.status_code == 200 and first.json()["status"] == "updated"
    before = await _audit_count(test_db, "admin.kllm_cloud_model_approved")
    assert before == 1

    repeated = admin_client.put(
        "/api/v1/admin/kllm-cloud/models/" + CHAT_ID, json={"approved": True}
    )
    assert repeated.status_code == 200, repeated.text
    assert repeated.json()["status"] == "noop"
    assert repeated.json()["model"]["approved"] is True
    assert await _audit_count(test_db, "admin.kllm_cloud_model_approved") == before


async def test_message_only_update_is_a_noop_without_an_audit_row(admin_client, fake_relay, test_db):
    admin_client.put(
        "/api/v1/admin/kllm-cloud/models/" + CHAT_ID, json={"approved": True}
    )
    before = await _audit_count(test_db, "admin.kllm_cloud_model_approved")

    response = admin_client.put(
        "/api/v1/admin/kllm-cloud/models/" + CHAT_ID,
        json={
            "approved": True,
            "chat_enabled": True,
            "review_enabled": True,
            "message": "note only",
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "noop"
    assert await _audit_count(test_db, "admin.kllm_cloud_model_approved") == before


async def test_unchanged_surfaces_are_a_noop_without_an_audit_row(admin_client, fake_relay, test_db):
    admin_client.put(
        "/api/v1/admin/kllm-cloud/models/" + CHAT_ID, json={"approved": True}
    )
    changed = admin_client.put(
        "/api/v1/admin/kllm-cloud/models/" + CHAT_ID,
        json={"chat_enabled": False, "review_enabled": True},
    )
    assert changed.status_code == 200 and changed.json()["status"] == "updated"
    before = await _audit_count(test_db, "admin.kllm_cloud_model_surfaces_changed")
    assert before == 1

    repeated = admin_client.put(
        "/api/v1/admin/kllm-cloud/models/" + CHAT_ID,
        json={"chat_enabled": False, "review_enabled": True},
    )
    assert repeated.status_code == 200, repeated.text
    assert repeated.json()["status"] == "noop"
    assert await _audit_count(test_db, "admin.kllm_cloud_model_surfaces_changed") == before


async def test_revoke_without_an_approval_is_a_noop_without_an_audit_row(admin_client, fake_relay, test_db):
    response = admin_client.delete("/api/v1/admin/kllm-cloud/models/" + CHAT_ID)
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "noop"
    assert await _audit_count(test_db, "admin.kllm_cloud_model_revoked") == 0


async def test_repeated_disable_is_a_noop_without_an_audit_row(admin_client, fake_relay, test_db):
    first = admin_client.put(
        "/api/v1/admin/kllm-cloud/models/" + CHAT_ID, json={"disabled": True}
    )
    assert first.status_code == 200 and first.json()["status"] == "updated"
    before = await _audit_count(test_db, "admin.kllm_cloud_model_disabled")
    assert before == 1

    repeated = admin_client.put(
        "/api/v1/admin/kllm-cloud/models/" + CHAT_ID, json={"disabled": True}
    )
    assert repeated.status_code == 200, repeated.text
    assert repeated.json()["status"] == "noop"
    assert await _audit_count(test_db, "admin.kllm_cloud_model_disabled") == before



async def test_empty_model_path_is_a_client_error_not_a_server_error(admin_client, fake_relay):
    put_response = admin_client.put(
        "/api/v1/admin/kllm-cloud/models/", json={"approved": True}
    )
    assert put_response.status_code < 500, put_response.text
    delete_response = admin_client.delete("/api/v1/admin/kllm-cloud/models/")
    assert delete_response.status_code < 500, delete_response.text
