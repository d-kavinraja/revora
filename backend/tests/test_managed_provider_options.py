"""Managed-provider model sources and routing-preference validation.

Covers F-02 (Cloud preferences use the Cloud gate, local kLLM uses its own)
and F-03 (Cloud option lists come from the Cloud catalogue/readiness gate, never
from the local kLLM catalogue). No relay call is ever made.
"""

from __future__ import annotations

from app.core import config as config_module
from app.core.auth import SESSION_COOKIE_NAME
from app.models.provider import ProviderRegistry
from app.services import kllm_cloud_catalog as catalog
from app.services import kllm_cloud_service as cloud
from app.services import kllm_service

CLOUD_MODEL = next(iter(catalog.CHAT_MODELS))
CLOUD_MEDIA_MODEL = next(iter(catalog.MEDIA_MODELS))
CLOUD_KEY = f"kllm-cloud:{CLOUD_MODEL}"


def _as_user(anon_client, token):
    anon_client.cookies.set(SESSION_COOKIE_NAME, token)
    return anon_client


async def _seed_provider(db, name: str, *, slug: str | None = None, managed: bool = False, status: str = "available", enabled: bool = True, priority: int = 100):
    row = ProviderRegistry(
        name=name,
        display_name=name,
        slug=slug or name,
        litellm_provider=slug or name,
        default_model="",
        is_managed=managed,
        status=status,
        is_enabled=enabled,
        priority=priority,
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return row


def _snapshot(*, enabled: bool = True, approved: bool = True, review_enabled: bool = True):
    ready = cloud.CloudModel(
        model_id=CLOUD_MODEL,
        display_name="Cloud Chat Model",
        kind="chat",
        context_window=131_072,
        approved=approved,
        review_enabled=review_enabled,
        ready=True,
        reason_code="ready",
    )
    pending = cloud.CloudModel(
        model_id="unapproved-chat-model",
        display_name="Unapproved",
        kind="chat",
        ready=True,
        reason_code="ready",
    )
    media = cloud.CloudModel(
        model_id=CLOUD_MEDIA_MODEL,
        display_name="Cloud Media",
        kind="media",
        approved=True,
        ready=True,
        reason_code="ready",
    )
    return cloud.CloudSnapshot(
        enabled=enabled, configured=True, reachable=enabled,
        catalog_ids=(CLOUD_MODEL,), models=[ready, pending, media],
    )


def _patch_cloud(monkeypatch, *, enabled: bool = True, approved: bool = True, review_enabled: bool = True):
    snapshot = _snapshot(enabled=enabled, approved=approved, review_enabled=review_enabled)

    async def fake_enabled(_db):
        return enabled

    async def fake_snapshot(_db, **_kwargs):
        return snapshot

    monkeypatch.setattr(config_module.settings, "KLLM_CLOUD_ENABLED", enabled, raising=False)
    monkeypatch.setattr(
        config_module.settings, "KLLM_CLOUD_BASE_URL", "https://relay.example.com", raising=False
    )
    monkeypatch.setattr(cloud, "is_configured", lambda: True)
    monkeypatch.setattr(cloud, "is_enabled", fake_enabled)
    monkeypatch.setattr(cloud, "get_snapshot", fake_snapshot)
    return snapshot


def _preference(provider: str, model: str) -> dict:
    return {"routing": {"code_review": {"provider": provider, "model": model}}}


# --- F-02: routing-preference validation ------------------------------------


async def test_cloud_preference_accepts_an_approved_cloud_model(test_db, anon_client, user_auth_token, monkeypatch):
    await _seed_provider(test_db, "kllm-cloud", managed=True)
    _patch_cloud(monkeypatch)
    client = _as_user(anon_client, user_auth_token)

    response = client.put("/api/v1/routing/preferences", json=_preference("kllm-cloud", CLOUD_KEY))
    assert response.status_code == 200, response.text
    stored = client.get("/api/v1/routing/preferences").json()["routing"]
    assert stored["code_review"] == {"provider": "kllm-cloud", "model": CLOUD_KEY}


async def test_cloud_preference_never_uses_the_local_kllm_gate(test_db, anon_client, user_auth_token, monkeypatch):
    await _seed_provider(test_db, "kllm-cloud", managed=True)
    _patch_cloud(monkeypatch)

    async def local_gate_must_not_run(*_args, **_kwargs):
        raise AssertionError("a Cloud preference was validated with the local kLLM gate")

    monkeypatch.setattr(kllm_service, "ensure_model_selectable", local_gate_must_not_run)
    client = _as_user(anon_client, user_auth_token)
    response = client.put("/api/v1/routing/preferences", json=_preference("kllm-cloud", CLOUD_KEY))
    assert response.status_code == 200, response.text


async def test_local_kllm_preference_rejects_a_cloud_only_model(test_db, anon_client, user_auth_token, monkeypatch):
    await _seed_provider(test_db, "kllm", managed=True, priority=1)
    _patch_cloud(monkeypatch)
    client = _as_user(anon_client, user_auth_token)

    # The local provider exists and even has a same-named local model; that must
    # never validate the namespaced Cloud key.
    response = client.put("/api/v1/routing/preferences", json=_preference("kllm", CLOUD_KEY))
    assert response.status_code == 400, response.text
    stored = client.get("/api/v1/routing/preferences").json()["routing"]
    assert "code_review" not in stored


async def test_cloud_preference_rejects_an_unapproved_model(test_db, anon_client, user_auth_token, monkeypatch):
    await _seed_provider(test_db, "kllm-cloud", managed=True)
    _patch_cloud(monkeypatch, approved=False)
    client = _as_user(anon_client, user_auth_token)

    response = client.put("/api/v1/routing/preferences", json=_preference("kllm-cloud", CLOUD_KEY))
    assert response.status_code == 400, response.text
    assert "not available for Reviews" in response.json()["detail"]


async def test_cloud_preference_rejects_a_review_disabled_model(test_db, anon_client, user_auth_token, monkeypatch):
    await _seed_provider(test_db, "kllm-cloud", managed=True)
    _patch_cloud(monkeypatch, review_enabled=False)
    client = _as_user(anon_client, user_auth_token)

    response = client.put("/api/v1/routing/preferences", json=_preference("kllm-cloud", CLOUD_KEY))
    assert response.status_code == 400, response.text
    assert "not available for Reviews" in response.json()["detail"]


# --- F-03: managed model-source dispatch -----------------------------------


async def test_models_per_provider_lists_namespaced_cloud_options(test_db, anon_client, user_auth_token, monkeypatch):
    await _seed_provider(test_db, "kllm-cloud", managed=True)
    _patch_cloud(monkeypatch)
    client = _as_user(anon_client, user_auth_token)

    response = client.get("/api/v1/routing/models-per-provider")
    assert response.status_code == 200, response.text
    options = response.json()["kllm-cloud"]
    assert options == [
        {"model": CLOUD_KEY, "litellm_model": f"kllm-cloud/{CLOUD_MODEL}"}
    ]
    assert all(option["model"] != CLOUD_MEDIA_MODEL for option in options)


async def test_models_per_provider_cloud_options_do_not_need_local_kllm(test_db, anon_client, user_auth_token, monkeypatch):
    # No local kLLM provider row exists at all: Cloud must still work.
    await _seed_provider(test_db, "kllm-cloud", managed=True)
    _patch_cloud(monkeypatch)

    async def local_options_must_not_run(*_args, **_kwargs):
        raise AssertionError("Cloud options were read from the local kLLM catalogue")

    monkeypatch.setattr(kllm_service, "get_model_options", local_options_must_not_run)
    client = _as_user(anon_client, user_auth_token)
    response = client.get("/api/v1/routing/models-per-provider")
    assert response.status_code == 200, response.text
    assert [option["model"] for option in response.json()["kllm-cloud"]] == [CLOUD_KEY]


async def test_models_per_provider_never_fabricates_cloud_options_when_disabled(test_db, anon_client, user_auth_token, monkeypatch):
    await _seed_provider(test_db, "kllm-cloud", managed=True)
    _patch_cloud(monkeypatch, enabled=False)
    client = _as_user(anon_client, user_auth_token)

    response = client.get("/api/v1/routing/models-per-provider")
    assert response.status_code == 200, response.text
    assert response.json()["kllm-cloud"] == []


async def test_available_models_uses_cloud_catalogue_not_local_kllm(test_db, anon_client, user_auth_token, monkeypatch):
    await _seed_provider(test_db, "kllm-cloud", managed=True)
    _patch_cloud(monkeypatch)

    async def local_options_must_not_run(*_args, **_kwargs):
        raise AssertionError("Cloud options were read from the local kLLM catalogue")

    monkeypatch.setattr(kllm_service, "get_model_options", local_options_must_not_run)
    client = _as_user(anon_client, user_auth_token)

    response = client.get("/api/v1/repositories/available-models")
    assert response.status_code == 200, response.text
    options = response.json()["kllm-cloud"]
    assert [option["canonical_model_name"] for option in options] == [CLOUD_KEY]
    assert options[0]["model_name"] == CLOUD_KEY
    assert options[0]["provider"] == "kllm-cloud"
    assert options[0]["provider_name"] == "kLLM Cloud"
    assert options[0]["litellm_model_name"] == f"kllm-cloud/{CLOUD_MODEL}"


async def test_available_models_keeps_local_kllm_on_its_own_source(test_db, anon_client, user_auth_token, monkeypatch):
    await _seed_provider(test_db, "kllm", managed=True, priority=1)
    await _seed_provider(test_db, "kllm-cloud", managed=True, priority=2)
    _patch_cloud(monkeypatch)
    # The endpoint only serves the local kLLM catalogue when the operator has
    # enabled that provider; do not depend on the developer's .env for it.
    monkeypatch.setattr(config_module.settings, "KLLM_ENABLED", True, raising=False)

    local_option = {
        "model_name": "local-chat",
        "canonical_model_name": "local-chat",
        "model_id": "local-chat",
        "provider": "kllm",
        "litellm_model_name": "openai/local-chat",
    }

    async def fake_local_options(_db):
        return [local_option]

    monkeypatch.setattr(kllm_service, "get_model_options", fake_local_options)
    client = _as_user(anon_client, user_auth_token)
    response = client.get("/api/v1/repositories/available-models")
    assert response.status_code == 200, response.text
    body = response.json()
    # The endpoint annotates each option; the local catalogue entry is kept as-is.
    assert body["kllm"] == [{**local_option, "admin_disabled": False}]
    assert [option["canonical_model_name"] for option in body["kllm-cloud"]] == [CLOUD_KEY]


async def test_cloud_model_options_only_expose_ready_approved_chat_models(test_db, monkeypatch):
    _patch_cloud(monkeypatch)
    options = await cloud.model_options(test_db, surface="chat")
    assert [option["canonical_model_name"] for option in options] == [CLOUD_KEY]
    assert options[0]["model_id"] == CLOUD_MODEL
    assert options[0]["provider"] == "kllm-cloud"
    assert options[0]["readiness"] == "ready"
    assert options[0]["loads_on_demand"] is False

    review_options = await cloud.model_options(test_db, surface="review")
    assert [option["canonical_model_name"] for option in review_options] == [CLOUD_KEY]


async def test_cloud_model_options_include_unverified_approved_models(test_db, monkeypatch):
    """Approved Cloud models appear in the dropdown even before runtime verification.

    The Review submission modal must let the operator select a Cloud model and
    let the actual review attempt verify it; hiding it until a 12s probe wins
    against a >100s cold start made Cloud unusable. Readiness is reported
    honestly (``unverified``), and execution still re-validates via
    ``ensure_model_ready``.
    """
    from app.core import config as config_module
    from app.services import kllm_cloud_service as cloud

    config_module.settings.KLLM_CLOUD_ENABLED = True
    config_module.settings.KLLM_CLOUD_BASE_URL = "https://relay.example.com"

    async def fake_enabled(_db):
        return True

    # A snapshot whose approved model has NOT been runtime-verified.
    unverified_model = cloud.CloudModel(
        model_id=CLOUD_MODEL,
        display_name="Cloud Chat Model",
        kind="chat",
        context_window=131_072,
        approved=True,
        review_enabled=True,
        ready=False,
        reason_code="model_unverified",
        runtime_state="unknown",
        available=True,
    )
    snapshot = cloud.CloudSnapshot(
        enabled=True, configured=True, reachable=True,
        catalog_ids=(CLOUD_MODEL,), models=[unverified_model],
    )

    async def fake_snapshot(_db, **_kwargs):
        return snapshot

    monkeypatch.setattr(config_module.settings, "KLLM_CLOUD_ENABLED", True, raising=False)
    monkeypatch.setattr(config_module.settings, "KLLM_CLOUD_BASE_URL", "https://relay.example.com", raising=False)
    monkeypatch.setattr(cloud, "is_configured", lambda: True)
    monkeypatch.setattr(cloud, "is_enabled", fake_enabled)
    monkeypatch.setattr(cloud, "get_snapshot", fake_snapshot)

    options = await cloud.model_options(test_db, surface="review")
    assert [o["canonical_model_name"] for o in options] == [CLOUD_KEY]
    assert options[0]["readiness"] == "unverified"
    assert options[0]["accessible"] is True

