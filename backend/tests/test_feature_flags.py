"""Phase 6 suite: feature flags, API-key policy and the admin flag/override
surfaces (§11, B27, §18).

Covers:
- default tolerance (missing rows ⇒ enabled — zero-state parity, B23);
- `require_feature` blocking matrix per §11.1 (chat, api_keys_add,
  routing_mapping, review_initiation) with exact
  `503 {"code": "feature_disabled", "message": ...}` payloads;
- admin-role user bypass; independence (B27: one flip leaves every other
  endpoint's status code unchanged);
- `usage`/`analytics` flag honoring with the env as master;
- admin `GET/PUT /admin/features` (+ audit, 404/400) and
  `GET/PUT /admin/models/overrides` (+ audit, clear-on-available, 404/400);
- per-model override enforcement in model discovery and routing (per-model
  only — the provider stays usable).
"""

import uuid

import pytest
from sqlalchemy import delete, select

from app.core.config import settings
from app.core.security import encryption_service
from app.middleware.rate_limit import limiter
from app.models.api_key import ApiKey
from app.models.audit import AuditLog
from app.models.platform import FEATURE_FLAG_KEYS, FeatureFlag
from app.models.provider import ProviderRegistry
from app.services.model_discovery import model_discovery_engine
from app.services.model_overrides import model_overrides_service
from app.services.model_router import model_router
from app.services.platform_settings import platform_settings_service

RAW_KEY = "sk-flag-openai-123456"


@pytest.fixture(autouse=True)
def _reset_limiter():
    """Keep the per-IP limiter from bleeding across tests (as elsewhere)."""
    limiter.reset()
    yield
    limiter.reset()


async def _set_flag(db, key: str, status: str, message: str | None = None):
    new_state, _prior = await platform_settings_service.set_flag(
        db, key, status=status, message=message
    )
    await db.commit()
    return new_state


async def _seed_provider(
    db,
    *,
    name: str = "openai",
    default_model: str = "gpt-4o-mini",
    status: str = "available",
    is_enabled: bool = True,
) -> ProviderRegistry:
    provider = ProviderRegistry(
        name=name,
        display_name=name.title(),
        slug=name,
        litellm_provider=name,
        default_model=default_model,
        priority=1,
        status=status,
        is_enabled=is_enabled,
    )
    db.add(provider)
    await db.commit()
    await db.refresh(provider)
    return provider


async def _seed_key(db, user, *, provider: str = "openai") -> ApiKey:
    key = ApiKey(
        user_id=user.id,
        provider=provider,
        label="Primary",
        encrypted_key=encryption_service.encrypt(RAW_KEY),
        is_valid=True,
        is_enabled=True,
    )
    db.add(key)
    await db.commit()
    await db.refresh(key)
    return key


# ---------------------------------------------------------------------------
# Default tolerance + chat gating (B27)
# ---------------------------------------------------------------------------


def test_missing_flag_rows_mean_enabled(client):
    """Zero-state parity: no `feature_flags` rows ⇒ gated routes stay open."""
    assert client.get("/api/v1/chat/models").status_code == 200
    assert client.get("/api/v1/api-keys").status_code == 200
    assert client.get("/api/v1/routing/preferences").status_code == 200


async def test_seeded_enabled_flags_preserve_behavior(client, test_db):
    """Migration-seeded `enabled` rows behave exactly like missing rows."""
    for key in FEATURE_FLAG_KEYS:
        test_db.add(FeatureFlag(key=key, status="enabled"))
    await test_db.commit()
    assert client.get("/api/v1/chat/models").status_code == 200
    assert client.get("/api/v1/api-keys").status_code == 200
    assert client.get("/api/v1/routing/preferences").status_code == 200


async def test_chat_flag_blocks_catalog_and_completions(client, test_db):
    await _set_flag(test_db, "chat", "disabled", "Chat paused")

    catalog = client.get("/api/v1/chat/models")
    assert catalog.status_code == 503
    assert catalog.json() == {
        "code": "feature_disabled",
        "message": "Chat paused",
    }

    completion = client.post(
        "/api/v1/chat/completions",
        json={"messages": [{"role": "user", "content": "hello"}]},
    )
    assert completion.status_code == 503
    assert completion.json()["code"] == "feature_disabled"


async def test_flag_message_falls_back_when_unset(client, test_db):
    await _set_flag(test_db, "chat", "disabled", None)
    body = client.get("/api/v1/chat/models").json()
    assert body["code"] == "feature_disabled"
    assert "Chat" in body["message"]


async def test_admin_role_user_bypasses_flags(client, test_db, mock_user):
    await _set_flag(test_db, "chat", "disabled", "Chat paused")
    mock_user.role = "admin"
    try:
        assert client.get("/api/v1/chat/models").status_code == 200
    finally:
        mock_user.role = "user"
    assert client.get("/api/v1/chat/models").status_code == 503


async def test_b27_one_flip_leaves_other_endpoints_unchanged(client, test_db):
    """Independence: only chat-gated routes change status code."""
    baseline = {
        "/api/v1/api-keys": client.get("/api/v1/api-keys").status_code,
        "/api/v1/routing/preferences": client.get(
            "/api/v1/routing/preferences"
        ).status_code,
        "/api/v1/providers": client.get("/api/v1/providers").status_code,
    }
    await _set_flag(test_db, "chat", "disabled", "Chat paused")
    assert client.get("/api/v1/chat/models").status_code == 503
    for path, code in baseline.items():
        assert client.get(path).status_code == code, path


# ---------------------------------------------------------------------------
# api_keys_add (reads stay, per §11.1)
# ---------------------------------------------------------------------------

KEY_ID = uuid.uuid4()


async def test_api_keys_add_flag_blocks_mutations_keeps_reads(client, test_db):
    await _set_flag(test_db, "api_keys_add", "disabled", "Adding keys is paused")

    create = client.post(
        "/api/v1/api-keys",
        json={"provider": "openai", "label": "x", "api_key": RAW_KEY},
    )
    assert create.status_code == 503
    assert create.json()["code"] == "feature_disabled"

    update = client.put(f"/api/v1/api-keys/{KEY_ID}", json={"label": "y"})
    assert update.status_code == 503

    rotate = client.post(
        f"/api/v1/api-keys/{KEY_ID}/rotate", json={"api_key": RAW_KEY}
    )
    assert rotate.status_code == 503

    assert client.get("/api/v1/api-keys").status_code == 200
    # Test stays available (§10: existing keys stay testable).
    test_call = client.post(f"/api/v1/api-keys/{KEY_ID}/test")
    assert test_call.status_code != 503


# ---------------------------------------------------------------------------
# routing_mapping
# ---------------------------------------------------------------------------


async def test_routing_mapping_flag_blocks_writes_keeps_reads(client, test_db):
    await _set_flag(test_db, "routing_mapping", "disabled", "Mapping is frozen")

    put = client.put(
        "/api/v1/routing/preferences",
        json={"routing": {"code_review": {"provider": "openai"}}},
    )
    assert put.status_code == 503
    assert put.json()["code"] == "feature_disabled"

    patch = client.patch(
        f"/api/v1/repositories/{uuid.uuid4()}/config",
        json={"assigned_provider": "openai"},
    )
    assert patch.status_code == 503

    assert client.get("/api/v1/routing/preferences").status_code == 200
    assert client.get("/api/v1/routing/routes").status_code == 200


# ---------------------------------------------------------------------------
# review_initiation
# ---------------------------------------------------------------------------

LIFECYCLE_ROUTES = [
    "rerun",
    "retry",
    "restart",
]


@pytest.mark.parametrize("action", LIFECYCLE_ROUTES)
async def test_review_initiation_flag_blocks_lifecycle(client, test_db, action):
    await _set_flag(
        test_db, "review_initiation", "disabled", "New reviews are paused"
    )
    response = client.post(f"/api/v1/reviews/{uuid.uuid4()}/{action}")
    assert response.status_code == 503, action
    assert response.json()["code"] == "feature_disabled"


async def test_cancel_stays_available_when_review_initiation_disabled(
    client, test_db
):
    """Cancel is explicitly not gated by `review_initiation` (§11.1)."""
    await _set_flag(test_db, "review_initiation", "disabled", "Paused")
    response = client.post(f"/api/v1/reviews/{uuid.uuid4()}/cancel")
    assert response.status_code != 503
    assert response.status_code == 404


# ---------------------------------------------------------------------------
# usage / analytics (env remains master)
# ---------------------------------------------------------------------------


async def test_usage_flag_honored_while_env_enabled(
    client, test_db, monkeypatch
):
    monkeypatch.setattr(settings, "USAGE_ANALYTICS_ENABLED", True)
    await _set_flag(test_db, "usage", "disabled", "Usage is paused")

    blocked = client.get("/api/v1/platform-usage/summary")
    assert blocked.status_code == 503
    assert blocked.json() == {
        "code": "feature_disabled",
        "message": "Usage is paused",
    }

    await _set_flag(test_db, "usage", "enabled", None)
    assert client.get("/api/v1/platform-usage/summary").status_code == 200


async def test_usage_env_gate_contract_unchanged(client, test_db, monkeypatch):
    """Master off no longer blocks page access; only the usage flag does."""
    monkeypatch.setattr(settings, "USAGE_ANALYTICS_ENABLED", False)
    response = client.get("/api/v1/platform-usage/summary")
    assert response.status_code == 200


async def test_analytics_flag_honored_while_env_enabled(
    client, test_db, monkeypatch
):
    monkeypatch.setattr(settings, "USAGE_ANALYTICS_ENABLED", True)
    await _set_flag(test_db, "analytics", "disabled", "Analytics is paused")

    blocked = client.get("/api/v1/platform-analytics/requests")
    assert blocked.status_code == 503
    assert blocked.json()["code"] == "feature_disabled"

    await _set_flag(test_db, "analytics", "enabled", None)
    assert client.get("/api/v1/platform-analytics/requests").status_code == 200


async def test_usage_env_disabled_is_master_over_enabled_flag(
    client, test_db, monkeypatch
):
    monkeypatch.setattr(settings, "USAGE_ANALYTICS_ENABLED", False)
    await _set_flag(test_db, "usage", "enabled", None)
    response = client.get("/api/v1/platform-usage/summary")
    assert response.status_code == 200


# ---------------------------------------------------------------------------
# Public features surface
# ---------------------------------------------------------------------------


def test_public_features_default_shape(anon_client):
    response = anon_client.get("/api/v1/platform/features")
    assert response.status_code == 200
    body = response.json()
    capability_keys = {"local_repositories", "openai_compatible", "local_workspace"}
    assert set(body.keys()) == set(FEATURE_FLAG_KEYS) | capability_keys
    for key in capability_keys:
        assert body[key]["status"] in {"enabled", "disabled"}
        if body[key]["status"] == "disabled":
            assert body[key]["message"]
        else:
            assert body[key]["message"] is None
    for key in FEATURE_FLAG_KEYS:
        if key in ("usage", "analytics"):
            assert body[key]["status"] == "enabled"
            assert body[key]["message"] is None
        else:
            assert body[key]["status"] == "enabled"
            assert body[key]["message"] is None


async def test_kllm_page_flag_exposed_publicly_and_in_admin(anon_client, admin_client):
    """`kllm_page` (kLLM dashboard UI-access gate) is visible to both surfaces."""
    public = anon_client.get("/api/v1/platform/features").json()
    assert public["kllm_page"] == {"status": "enabled", "message": None}

    rows = {
        row["key"]: row
        for row in admin_client.get("/api/v1/admin/features").json()
    }
    assert rows["kllm_page"] == {
        "key": "kllm_page",
        "status": "enabled",
        "message": None,
    }


def test_public_features_reflect_admin_changes(admin_client, anon_client):
    update = admin_client.put(
        "/api/v1/admin/features/chat",
        json={"status": "coming_soon", "message": "Almost there"},
    )
    assert update.status_code == 200, update.text

    body = anon_client.get("/api/v1/platform/features").json()
    assert body["chat"] == {"status": "coming_soon", "message": "Almost there"}

    public_status = anon_client.get("/api/v1/platform/status").json()
    assert public_status["features"]["chat"] == "coming_soon"


# ---------------------------------------------------------------------------
# Admin feature flags
# ---------------------------------------------------------------------------


async def test_admin_features_list_covers_canonical_keys(admin_client):
    response = admin_client.get("/api/v1/admin/features")
    assert response.status_code == 200
    rows = response.json()
    assert [row["key"] for row in rows] == list(FEATURE_FLAG_KEYS)
    assert all(row["status"] == "enabled" for row in rows)
    assert all(row["message"] is None for row in rows)


async def test_admin_feature_flip_end_to_end(
    admin_client, client, test_db, anon_client
):
    update = admin_client.put(
        "/api/v1/admin/features/chat",
        json={"status": "disabled", "message": "Chat paused"},
    )
    assert update.status_code == 200, update.text
    assert update.json()["status"] == "disabled"

    # Persisted row + actor.
    row = (
        await test_db.execute(
            select(FeatureFlag).where(FeatureFlag.key == "chat")
        )
    ).scalars().first()
    assert row is not None and row.status == "disabled"
    assert row.updated_by is not None

    # Audit row (§16) with admin actor.
    audit = (
        await test_db.execute(
            select(AuditLog).where(
                AuditLog.action == "admin.feature_flag_changed"
            )
        )
    ).scalars().first()
    assert audit is not None
    assert audit.actor_type == "admin"
    assert audit.entity_id == "chat"

    # Live flip with no redeploy (write path invalidates the TTL cache).
    blocked = client.get("/api/v1/chat/models")
    assert blocked.status_code == 503
    assert blocked.json()["message"] == "Chat paused"

    # Re-enable restores behavior immediately; stored data untouched.
    restore = admin_client.put(
        "/api/v1/admin/features/chat",
        json={"status": "enabled", "message": None},
    )
    assert restore.status_code == 200
    assert client.get("/api/v1/chat/models").status_code == 200


async def test_admin_feature_update_validation(admin_client):
    unknown = admin_client.put(
        "/api/v1/admin/features/not_a_flag", json={"status": "disabled"}
    )
    assert unknown.status_code == 404

    invalid = admin_client.put(
        "/api/v1/admin/features/chat", json={"status": "banana"}
    )
    assert invalid.status_code == 400


# ---------------------------------------------------------------------------
# Admin model overrides
# ---------------------------------------------------------------------------


async def test_admin_model_overrides_crud_and_audit(admin_client, test_db):
    await _seed_provider(test_db)

    set_response = admin_client.put(
        "/api/v1/admin/models/overrides",
        json={
            "provider_slug": "openai",
            "model_id": "gpt-4o-mini",
            "status": "disabled",
            "message": "Deprecated for now",
        },
    )
    assert set_response.status_code == 200, set_response.text
    assert set_response.json()["status"] == "disabled"

    listed = admin_client.get("/api/v1/admin/models/overrides")
    assert listed.status_code == 200
    assert listed.json() == [
        {
            "provider_slug": "openai",
            "model_id": "gpt-4o-mini",
            "status": "disabled",
            "message": "Deprecated for now",
        }
    ]

    audit = (
        await test_db.execute(
            select(AuditLog).where(
                AuditLog.action == "admin.model_override_set"
            )
        )
    ).scalars().first()
    assert audit is not None and audit.actor_type == "admin"

    # `available` clears the override (restores with no user action).
    cleared = admin_client.put(
        "/api/v1/admin/models/overrides",
        json={
            "provider_slug": "openai",
            "model_id": "gpt-4o-mini",
            "status": "available",
        },
    )
    assert cleared.status_code == 200
    assert admin_client.get("/api/v1/admin/models/overrides").json() == []
    clear_audit = (
        await test_db.execute(
            select(AuditLog).where(
                AuditLog.action == "admin.model_override_cleared"
            )
        )
    ).scalars().first()
    assert clear_audit is not None


async def test_admin_model_override_validation(admin_client, test_db):
    unknown = admin_client.put(
        "/api/v1/admin/models/overrides",
        json={
            "provider_slug": "ghost",
            "model_id": "m1",
            "status": "disabled",
        },
    )
    assert unknown.status_code == 404

    await _seed_provider(test_db)
    invalid = admin_client.put(
        "/api/v1/admin/models/overrides",
        json={
            "provider_slug": "openai",
            "model_id": "gpt-4o-mini",
            "status": "banana",
        },
    )
    assert invalid.status_code == 400


# ---------------------------------------------------------------------------
# Per-model override enforcement (per-model only)
# ---------------------------------------------------------------------------


async def test_model_override_filters_discovery_and_routing(
    client, test_db, mock_user, monkeypatch
):
    """A disabled model disappears from discovery and routing, nothing else."""
    await _seed_provider(test_db)
    await _seed_key(test_db, mock_user)

    async def fake_models(provider_name, raw_key):
        return [
            {
                "canonical_model_name": "gpt-4o-mini",
                "litellm_model_name": "openai/gpt-4o-mini",
                "accessible": True,
            },
            {
                "canonical_model_name": "gpt-4o",
                "litellm_model_name": "openai/gpt-4o",
                "accessible": True,
            },
        ]

    monkeypatch.setattr(model_discovery_engine, "get_available_models", fake_models)

    # Baseline (no overrides): both models discovered, routing works.
    baseline = client.get("/api/v1/routing/models-per-provider")
    assert baseline.status_code == 200
    assert [row["model"] for row in baseline.json()["openai"]] == [
        "gpt-4o-mini",
        "gpt-4o",
    ]
    assert len(await model_router.route(test_db, mock_user.id, "code_review")) == 1

    _row, action = await model_overrides_service.apply(
        test_db,
        provider_slug="openai",
        model_id="gpt-4o-mini",
        status="disabled",
        message="Off",
    )
    assert action == "set"
    await test_db.commit()

    # Discovery excludes only the disabled model.
    filtered = client.get("/api/v1/routing/models-per-provider")
    assert [row["model"] for row in filtered.json()["openai"]] == ["gpt-4o"]

    # Routing skips the disabled default model (provider stays configured —
    # no substitution is invented: the route simply disappears).
    assert await model_router.route(test_db, mock_user.id, "code_review") == []

    # Clearing restores everything with no user action.
    _row, action = await model_overrides_service.apply(
        test_db,
        provider_slug="openai",
        model_id="gpt-4o-mini",
        status="available",
    )
    assert action == "cleared"
    await test_db.commit()
    assert [
        row["model"]
        for row in client.get("/api/v1/routing/models-per-provider").json()["openai"]
    ] == ["gpt-4o-mini", "gpt-4o"]
    assert len(await model_router.route(test_db, mock_user.id, "code_review")) == 1

# ---------------------------------------------------------------------------
# `reviews` flag initialization / persistence (zero-state parity)
# ---------------------------------------------------------------------------


async def test_reviews_flag_defaults_enabled_without_row(admin_client, test_db):
    """A missing `reviews` row must behave exactly like an enabled seed row."""
    await test_db.execute(delete(FeatureFlag).where(FeatureFlag.key == "reviews"))
    await test_db.commit()
    platform_settings_service.clear_cache()

    rows = admin_client.get("/api/v1/admin/features").json()
    reviews = next(row for row in rows if row["key"] == "reviews")
    assert reviews == {"key": "reviews", "status": "enabled", "message": None}


async def test_reviews_flag_admin_change_persists_across_cache_restart(
    admin_client, test_db
):
    """Admin changes persist in the DB and survive an in-process cache reset."""
    update = admin_client.put(
        "/api/v1/admin/features/reviews",
        json={"status": "disabled", "message": "Reviews hidden"},
    )
    assert update.status_code == 200, update.text
    assert update.json() == {
        "key": "reviews",
        "status": "disabled",
        "message": "Reviews hidden",
    }

    persisted = (
        await test_db.execute(
            select(FeatureFlag).where(FeatureFlag.key == "reviews")
        )
    ).scalars().first()
    assert persisted is not None
    assert persisted.status == "disabled"
    assert persisted.message == "Reviews hidden"

    # Simulate a backend restart: the TTL cache is empty, the DB row remains.
    platform_settings_service.clear_cache()
    rows = admin_client.get("/api/v1/admin/features").json()
    reviews = next(row for row in rows if row["key"] == "reviews")
    assert reviews == {
        "key": "reviews",
        "status": "disabled",
        "message": "Reviews hidden",
    }
