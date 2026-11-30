"""Review-path integration for kLLM Cloud (no inference, no network).

Reviews are gated independently from Chat: the provider row must be usable,
the model must be approved *and* surfaced for Review, and the router must see
cloud readiness without borrowing local kLLM readiness. Every upstream call is
patched - nothing here can consume quota.
"""

from __future__ import annotations

import pytest
from sqlalchemy import delete

from app.core import config as config_module
from app.middleware.rate_limit import limiter
from app.models.provider import ProviderRegistry
from app.services import kllm_cloud_service as service
from app.services import review_selection
from app.services.model_router import model_router
from app.services.provider_registry import ProviderUnavailableError
from app.services.review_selection import ResolvedSelection

CHAT_ID = "qwen3.8-27b"
KEY = service.cloud_key(CHAT_ID)


@pytest.fixture(autouse=True)
def _reset(monkeypatch):
    limiter.reset()
    service.invalidate_cache()
    monkeypatch.setattr(config_module.settings, "KLLM_CLOUD_ENABLED", True, raising=False)
    monkeypatch.setattr(config_module.settings, "KLLM_ENABLED", False, raising=False)
    yield
    limiter.reset()
    service.invalidate_cache()


async def _seed_cloud_provider(db) -> ProviderRegistry:
    await db.execute(delete(ProviderRegistry).where(ProviderRegistry.slug == "kllm-cloud"))
    row = ProviderRegistry(
        name="kllm-cloud",
        display_name="kLLM Cloud",
        slug="kllm-cloud",
        litellm_provider="kllm-cloud",
        default_model=CHAT_ID,
        priority=1,
        status="available",
        is_enabled=True,
        is_managed=True,
        supports_streaming=True,
    )
    db.add(row)
    await db.commit()
    return row


def _selection(**overrides) -> ResolvedSelection:
    base = {
        "provider": "kllm-cloud",
        "provider_slug": "kllm-cloud",
        "provider_name": "kLLM Cloud",
        "model": KEY,
        "api_key_id": None,
        "source": "routing_fallback",
        "repository_mapping_status": "none",
        "repository_provider": None,
        "repository_model": None,
    }
    base.update(overrides)
    return ResolvedSelection(**base)


async def test_review_gate_is_independent_and_definitive(test_db, monkeypatch):
    await _seed_cloud_provider(test_db)
    calls: list[dict] = []

    async def fake_ready(db, model, *, surface="chat"):
        calls.append({"model": model, "surface": surface})
        return service.CloudModel(
            model_id=CHAT_ID,
            display_name="Qwen3.8 27B",
            kind="chat",
            approved=True,
            ready=True,
            reason_code="ready",
        )

    monkeypatch.setattr(service, "ensure_model_ready", fake_ready)
    await review_selection.validate_selection(test_db, _selection())
    assert calls == [{"model": KEY, "surface": "review"}]


async def test_review_rejection_is_a_safe_definitive_error(test_db, monkeypatch):
    await _seed_cloud_provider(test_db)

    async def fake_ready(db, model, *, surface="chat"):
        raise service.KllmCloudNotApprovedError(
            "This model is not available for Reviews in kLLM Cloud.",
            reason_code="review_not_enabled",
            definitive=True,
        )

    monkeypatch.setattr(service, "ensure_model_ready", fake_ready)
    with pytest.raises(ProviderUnavailableError) as exc:
        await review_selection.validate_selection(test_db, _selection())
    assert exc.value.definitive is True
    assert exc.value.provider == "kllm-cloud"
    assert "Revora" not in exc.value.message
    assert KEY in exc.value.message or "Cloud" in exc.value.message


async def test_review_surface_is_ready_while_chat_stays_disabled(
    test_db, monkeypatch
):
    await _seed_cloud_provider(test_db)
    row = service.CloudModel(
        model_id=CHAT_ID,
        display_name="Qwen3.8 27B",
        kind="chat",
        approved=True,
        chat_enabled=False,
        review_enabled=True,
        ready=True,
        reason_code="ready",
    )

    async def fake_snapshot(db, *, force=False, surface="chat"):
        return service.CloudSnapshot(
            enabled=True, configured=True, reachable=True, models=[row]
        )

    monkeypatch.setattr(service, "get_snapshot", fake_snapshot)
    ready = await service.ensure_model_ready(test_db, KEY, surface="review")
    assert ready.ready is True and ready.reason_code == "ready"
    assert ready.chat_enabled is False and ready.review_enabled is True
    with pytest.raises(service.KllmCloudSurfaceDisabledError) as exc:
        await service.ensure_model_ready(test_db, KEY, surface="chat")
    assert exc.value.reason_code == "chat_not_enabled"


def test_cloud_provider_label_never_collapses_into_local_kllm():
    assert review_selection._normalize_provider_name("kllm-cloud", "kllm-cloud") == "kLLM Cloud"
    assert review_selection._normalize_provider_name("kllm_cloud", None) == "kLLM Cloud"
    assert review_selection._normalize_provider_name(None, "kLLM Cloud") == "kLLM Cloud"
    assert review_selection._normalize_provider_name("kllm", "kLLM") == "kLLM"


async def test_router_sees_cloud_readiness_without_local_kllm(
    test_db, mock_user, monkeypatch
):
    await _seed_cloud_provider(test_db)

    async def fake_review_models(db):
        return [
            service.CloudModel(
                model_id=CHAT_ID,
                display_name="Qwen3.8 27B",
                kind="chat",
                approved=True,
                ready=True,
                review_enabled=True,
                reason_code="ready",
            )
        ]

    async def no_local_readiness(db):
        raise AssertionError("local kLLM readiness must not be consulted")

    monkeypatch.setattr(service, "get_review_models", fake_review_models)
    monkeypatch.setattr(
        "app.services.kllm_service.get_ready_models", no_local_readiness, raising=False
    )
    routes = await model_router.route(test_db, mock_user.id, "code_review")
    cloud = [r for r in routes if r.provider == "kllm-cloud"]
    assert len(cloud) == 1
    assert cloud[0].model == CHAT_ID
    assert cloud[0].api_key_id is None
    assert cloud[0].litellm_model == "kllm-cloud/" + CHAT_ID


async def test_router_skips_cloud_when_review_is_disabled(test_db, mock_user, monkeypatch):
    await _seed_cloud_provider(test_db)

    async def fake_review_models(db):
        return []

    monkeypatch.setattr(service, "get_review_models", fake_review_models)
    routes = await model_router.route(test_db, mock_user.id, "code_review")
    assert not [r for r in routes if r.provider == "kllm-cloud"]


async def test_explicit_cloud_model_must_be_review_ready(test_db, mock_user, monkeypatch):
    await _seed_cloud_provider(test_db)

    async def fake_review_models(db):
        return []

    monkeypatch.setattr(service, "get_review_models", fake_review_models)
    routes = await model_router.route(
        test_db, mock_user.id, "code_review", preferred_provider="kllm-cloud", preferred_model=KEY
    )
    assert not [r for r in routes if r.provider == "kllm-cloud"]
