"""Mocked tests for the kLLM Cloud provider.

Nothing here contacts the real relay, performs inference, loads or unloads a
model, warms a backend or consumes quota. Every HTTP interaction is served by
httpx.MockTransport, and the relay key must never appear in an error message.
"""

from __future__ import annotations

import asyncio
import json
import time
from datetime import UTC, datetime
from types import SimpleNamespace

import httpx
import pytest

from app.ai import kllm_cloud_client as client_module
from app.ai.kllm_client import ContentDelta, StreamMeta
from app.ai.kllm_cloud_client import KllmCloudClient, validate_relay_url
from app.core import config as config_module
from app.services import kllm_cloud_catalog as catalog
from app.services import kllm_cloud_service as service
from app.services.kllm_cloud_errors import (
    KllmCloudAuthError,
    KllmCloudBusyError,
    KllmCloudDisabledError,
    KllmCloudNotApprovedError,
    KllmCloudNotConfiguredError,
    KllmCloudProtocolError,
    KllmCloudRequestError,
    KllmCloudSurfaceDisabledError,
    KllmCloudTimeoutError,
    KllmCloudUnavailableError,
)

BASE = "https://relay.example.com"
SECRET = "sk-kllm-THIS-MUST-NOT-LEAK"
CHAT_ID = "qwen3.8-27b"
MEDIA_ID = "sdxl-turbo"
ALIAS_ID = "claude-3-5-sonnet"


@pytest.fixture(autouse=True)
def _cloud_env(monkeypatch):
    monkeypatch.setattr(config_module.settings, "KLLM_CLOUD_ENABLED", True, raising=False)
    monkeypatch.setattr(config_module.settings, "KLLM_CLOUD_BASE_URL", BASE, raising=False)
    monkeypatch.setattr(config_module.settings, "KLLM_CLOUD_API_KEY", SECRET, raising=False)
    monkeypatch.setattr(config_module.settings, "KLLM_CLOUD_ALLOW_HTTP", False, raising=False)
    monkeypatch.setattr(config_module.settings, "APP_ENV", "testing", raising=False)
    monkeypatch.setattr(config_module.settings, "KLLM_CLOUD_QUEUE_TIMEOUT_S", 5.0, raising=False)
    service.invalidate_cache()
    yield
    service.invalidate_cache()


def _install_transport(monkeypatch, handler) -> None:
    """Route every client instance through a MockTransport (no sockets)."""
    transport = httpx.MockTransport(handler)

    def factory(self, *, read_timeout: float) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=transport, follow_redirects=False)

    monkeypatch.setattr(KllmCloudClient, "_client", factory)


# --- catalogue overlay ------------------------------------------------------


def test_curated_counts_are_stable_and_reference_safe():
    counts = catalog.counts()
    assert counts == {"canonical_chat": 26, "swarm": 9, "media": 11, "aliases": 54}
    assert catalog.is_canonical_chat(CHAT_ID)
    assert not catalog.is_canonical_chat(MEDIA_ID)
    assert not catalog.is_canonical_chat(ALIAS_ID)
    assert catalog.classify(CHAT_ID) == "chat"
    assert catalog.classify(MEDIA_ID) == "media"
    assert catalog.classify(ALIAS_ID) == "alias"
    assert catalog.classify("something-new") == "unknown"
    meta = catalog.catalog_metadata()[CHAT_ID]
    assert meta.context_window == 131072


def test_every_alias_points_at_a_canonical_chat_model():
    for alias, target in catalog.ALIASES.items():
        assert catalog.is_valid_model_id(alias)
        assert catalog.is_canonical_chat(target), (alias, target)
    assert catalog.alias_target("sonnet") == "qwen3.8-27b"
    assert catalog.alias_target(CHAT_ID) is None


def test_cloud_keys_round_trip_and_reject_foreign_keys():
    key = catalog.cloud_key(CHAT_ID)
    assert key == "kllm-cloud:qwen3.8-27b"
    assert catalog.is_cloud_key(key)
    assert catalog.parse_cloud_key(key) == CHAT_ID
    assert catalog.parse_cloud_key(CHAT_ID) is None
    assert catalog.parse_cloud_key(None) is None
    assert not catalog.is_valid_model_id("../etc/passwd")
    assert not catalog.is_valid_model_id("bad id")

# --- relay URL policy -------------------------------------------------------


def test_relay_url_requires_https_and_a_public_host():
    assert validate_relay_url("https://relay.example.com/") == BASE
    with pytest.raises(KllmCloudNotConfiguredError) as exc:
        validate_relay_url("http://relay.example.com")
    assert exc.value.reason_code == "insecure_transport"
    with pytest.raises(KllmCloudNotConfiguredError) as exc:
        validate_relay_url("https://127.0.0.1:8080")
    assert exc.value.reason_code == "private_destination"
    for bad in (
        "https://relay.example.com/admin",
        "https://relay.example.com/?x=1",
        "https://user:pw@relay.example.com",
        "ftp://relay.example.com",
        "",
    ):
        with pytest.raises(KllmCloudNotConfiguredError):
            validate_relay_url(bad)


def test_local_http_exception_requires_development(monkeypatch):
    monkeypatch.setattr(config_module.settings, "KLLM_CLOUD_ALLOW_HTTP", True, raising=False)
    assert validate_relay_url("http://127.0.0.1:8080") == "http://127.0.0.1:8080"
    monkeypatch.setattr(config_module.settings, "APP_ENV", "production", raising=False)
    with pytest.raises(KllmCloudNotConfiguredError):
        validate_relay_url("http://127.0.0.1:8080")


def test_endpoint_allowlist_refuses_management_paths():
    client = KllmCloudClient()
    assert client.endpoint("/health") == BASE + "/health"
    for path in (
        "/v1/admin/models",
        "/__relay/warm",
        "/v1/models/x",
        "/admin",
    ):
        with pytest.raises(ValueError):
            client.endpoint(path)


# --- relay client -----------------------------------------------------------


def test_catalog_request_is_authenticated_and_parsed(monkeypatch):
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["request"] = request
        return httpx.Response(
            200,
            json={"object": "list", "data": [{"id": CHAT_ID}, {"id": MEDIA_ID}]},
        )

    _install_transport(monkeypatch, handler)
    payload = asyncio.run(client_module.kllm_cloud_client.fetch_catalog())
    assert [item["id"] for item in payload["data"]] == [CHAT_ID, MEDIA_ID]
    request = seen["request"]
    assert request.method == "GET"
    assert str(request.url) == BASE + "/v1/models"
    assert request.headers["authorization"] == "Bearer " + SECRET


def test_auth_failure_is_sanitized(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": "bad key " + SECRET})

    _install_transport(monkeypatch, handler)
    with pytest.raises(KllmCloudAuthError) as exc:
        asyncio.run(
            client_module.kllm_cloud_client.complete(
                CHAT_ID, [{"role": "user", "content": "hi"}]
            )
        )
    message = str(exc.value)
    assert SECRET not in message
    assert BASE not in message
    assert exc.value.status_code == 502
    assert exc.value.definitive is True


def test_transport_timeout_maps_to_timeout(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("boom")

    _install_transport(monkeypatch, handler)
    with pytest.raises(KllmCloudTimeoutError):
        asyncio.run(
            client_module.kllm_cloud_client.complete(
                CHAT_ID, [{"role": "user", "content": "hi"}]
            )
        )


def test_completion_parses_the_openai_shape(monkeypatch):
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": [
                                {"type": "text", "text": "he"},
                                {"type": "text", "text": "llo"},
                            ]
                        },
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 11, "completion_tokens": 3},
            },
        )

    _install_transport(monkeypatch, handler)
    result = asyncio.run(
        client_module.kllm_cloud_client.complete(
            CHAT_ID,
            [{"role": "user", "content": "hi"}],
            max_tokens=64,
            temperature=0.2,
        )
    )
    assert result.content == "hello"
    assert (result.prompt_tokens, result.completion_tokens) == (11, 3)
    assert result.finish_reason == "stop"
    body = captured["body"]
    assert body["model"] == CHAT_ID
    assert body["max_tokens"] == 64
    assert body["temperature"] == 0.2
    assert body["stream"] is False
    assert "stream_options" not in body


def test_empty_choices_is_a_protocol_error(monkeypatch):
    _install_transport(
        monkeypatch, lambda request: httpx.Response(200, json={"choices": []})
    )
    with pytest.raises(KllmCloudProtocolError):
        asyncio.run(
            client_module.kllm_cloud_client.complete(
                CHAT_ID, [{"role": "user", "content": "hi"}]
            )
        )

def test_stream_yields_deltas_meta_and_usage(monkeypatch):
    frames = [
        json.dumps({"choices": [{"delta": {"content": "Hel"}}]}),
        json.dumps({"choices": [{"delta": {"content": "lo"}, "finish_reason": "stop"}]}),
        json.dumps({"usage": {"prompt_tokens": 5, "completion_tokens": 2}}),
        "[DONE]",
    ]
    body = "".join("data: " + frame + "\n\n" for frame in frames).encode()
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["body"] = json.loads(request.content)
        return httpx.Response(
            200, content=body, headers={"content-type": "text/event-stream"}
        )

    _install_transport(monkeypatch, handler)

    async def collect():
        items = []
        async for item in client_module.kllm_cloud_client.stream(
            CHAT_ID, [{"role": "user", "content": "hi"}]
        ):
            items.append(item)
        return items

    items = asyncio.run(collect())
    assert [str(item) for item in items if isinstance(item, ContentDelta)] == [
        "Hel",
        "lo",
    ]
    metas = [(item.kind, item.data) for item in items if isinstance(item, StreamMeta)]
    assert ("done", {"finish_reason": "stop"}) in metas
    assert ("usage", {"prompt_tokens": 5, "completion_tokens": 2}) in metas
    assert metas[-1][0] == "end"
    assert seen["body"]["stream"] is True


def test_stream_error_frame_becomes_a_safe_error(monkeypatch):
    body = b"data: " + json.dumps({"error": {"message": SECRET}}).encode() + b"\n\n"

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, content=body, headers={"content-type": "text/event-stream"}
        )

    _install_transport(monkeypatch, handler)

    async def drain():
        async for _item in client_module.kllm_cloud_client.stream(
            CHAT_ID, [{"role": "user", "content": "hi"}]
        ):
            pass

    with pytest.raises(KllmCloudUnavailableError) as exc:
        asyncio.run(drain())
    assert SECRET not in str(exc.value)


# --- final gate -------------------------------------------------------------


def _model(**overrides) -> service.CloudModel:
    base = {
        "model_id": CHAT_ID,
        "display_name": "Qwen3.8 27B",
        "kind": "chat",
        "approved": True,
        "available": True,
        "ready": False,
        "reason_code": "pending",
    }
    base.update(overrides)
    return service.CloudModel(**base)


@pytest.fixture
def gate(monkeypatch):
    state = {
        "enabled": True,
        "configured": True,
        "reachable": True,
        "models": [_model()],
    }

    async def fake_enabled(db):
        return state["enabled"]

    def fake_configured() -> bool:
        return state["configured"]

    async def fake_snapshot(db, *, force=False, surface="chat"):
        return service.CloudSnapshot(
            enabled=state["enabled"],
            configured=state["configured"],
            reachable=state["reachable"],
            models=state["models"],
        )

    monkeypatch.setattr(service, "is_enabled", fake_enabled)
    monkeypatch.setattr(service, "is_configured", fake_configured)
    monkeypatch.setattr(service, "get_snapshot", fake_snapshot)
    return state


def test_gate_allows_an_approved_model_and_marks_it_ready(gate):
    entry = asyncio.run(
        service.ensure_model_ready(None, service.cloud_key(CHAT_ID), surface="chat")
    )
    assert entry.model_id == CHAT_ID
    assert entry.ready is True
    assert entry.reason_code == "ready"
    # The bare id is accepted as well; the prefix is a convenience, not a rule.
    assert asyncio.run(service.ensure_model_ready(None, CHAT_ID)).ready is True


def test_gate_rejects_aliases_media_and_unknown_ids(gate):
    with pytest.raises(KllmCloudRequestError) as exc:
        asyncio.run(service.ensure_model_ready(None, ALIAS_ID))
    assert exc.value.reason_code == "alias_not_selectable"
    with pytest.raises(KllmCloudRequestError) as exc:
        asyncio.run(service.ensure_model_ready(None, MEDIA_ID))
    assert exc.value.reason_code == "model_not_selectable"
    with pytest.raises(KllmCloudRequestError):
        asyncio.run(service.ensure_model_ready(None, "not-a-real-model"))


def test_gate_requires_the_provider_flag_and_configuration(gate):
    gate["enabled"] = False
    with pytest.raises(KllmCloudDisabledError) as exc:
        asyncio.run(service.ensure_model_ready(None, CHAT_ID))
    assert exc.value.reason_code == "kllm_cloud_disabled"
    gate["enabled"] = True
    gate["configured"] = False
    with pytest.raises(KllmCloudNotConfiguredError):
        asyncio.run(service.ensure_model_ready(None, CHAT_ID))
    gate["configured"] = True
    gate["reachable"] = False
    with pytest.raises(KllmCloudUnavailableError):
        asyncio.run(service.ensure_model_ready(None, CHAT_ID))


def test_gate_reports_removed_disabled_and_unapproved_models(gate):
    gate["models"] = []
    with pytest.raises(KllmCloudUnavailableError) as exc:
        asyncio.run(service.ensure_model_ready(None, CHAT_ID))
    assert exc.value.reason_code == "model_removed"
    gate["models"] = [_model(available=False)]
    with pytest.raises(KllmCloudUnavailableError) as exc:
        asyncio.run(service.ensure_model_ready(None, CHAT_ID))
    assert exc.value.reason_code == "model_removed"
    gate["models"] = [_model(disabled=True)]
    with pytest.raises(KllmCloudUnavailableError) as exc:
        asyncio.run(service.ensure_model_ready(None, CHAT_ID))
    assert exc.value.reason_code == "model_disabled"
    gate["models"] = [_model(approved=False)]
    with pytest.raises(KllmCloudNotApprovedError) as exc:
        asyncio.run(service.ensure_model_ready(None, CHAT_ID))
    assert exc.value.reason_code == "not_approved"


def test_surfaces_are_independent(gate):
    gate["models"] = [_model(review_enabled=False)]
    # Review is refused...
    with pytest.raises(KllmCloudSurfaceDisabledError) as exc:
        asyncio.run(service.ensure_model_ready(None, CHAT_ID, surface="review"))
    assert exc.value.reason_code == "review_not_enabled"
    # ...while Chat still works for the same model.
    assert asyncio.run(service.ensure_model_ready(None, CHAT_ID, surface="chat")).ready
    gate["models"] = [_model(chat_enabled=False)]
    with pytest.raises(KllmCloudSurfaceDisabledError) as exc:
        asyncio.run(service.ensure_model_ready(None, CHAT_ID, surface="chat"))
    assert exc.value.reason_code == "chat_not_enabled"
    assert asyncio.run(
        service.ensure_model_ready(None, CHAT_ID, surface="review")
    ).ready

# --- catalogue reconciliation -----------------------------------------------


def test_snapshot_reconciles_the_verified_relay_catalogue(monkeypatch):
    ids = (
        tuple(catalog.CHAT_MODELS)
        + tuple(catalog.SWARM_MODELS)
        + tuple(catalog.MEDIA_MODELS)
        + tuple(catalog.ALIASES)
        + ("kllm",)
    )
    assert len(ids) == 101
    now = datetime.now(UTC)

    async def fake_read_raw(*, force=False):
        return service._RawCatalog(
            ok=True, ids=ids, fetched_at=time.monotonic(), fetched_at_dt=now
        )

    async def fake_provider(db):
        return SimpleNamespace(is_managed=True, is_enabled=True, status="available")

    async def fake_rows(db):
        return [], {}

    async def fake_sync(model_ids):
        return None

    monkeypatch.setattr(service, "_read_raw", fake_read_raw)
    monkeypatch.setattr(service, "_provider_row", fake_provider)
    monkeypatch.setattr(service, "_load_rows", fake_rows)
    monkeypatch.setattr(service, "_sync_catalog", fake_sync)

    snap = asyncio.run(service.get_snapshot(None))
    assert snap.enabled is True and snap.reachable is True and snap.stale is False
    assert snap.state == "ready"
    assert snap.counts["advertised"] == 101
    assert snap.counts["canonical_chat"] == 26
    assert snap.counts["swarm"] == 9
    assert snap.counts["media"] == 11
    assert snap.counts["aliases"] == 54
    assert snap.counts["unknown"] == 1
    # Nothing is approved without an explicit administrator action.
    assert snap.counts["approved"] == 0
    assert snap.counts["pending"] == 26
    assert all(model.ready is False for model in snap.models)
    assert not any(model.kind == "media" and model.approved for model in snap.models)


def test_snapshot_survives_a_relay_failure_without_inventing_models(monkeypatch):
    ids = (CHAT_ID, MEDIA_ID)
    now = datetime.now(UTC)

    async def fake_read_raw(*, force=False):
        return service._RawCatalog(
            ok=False, ids=ids, fetched_at=time.monotonic(), fetched_at_dt=now,
            error_reason="timeout", error_message="kLLM Cloud timed out.",
        )

    async def fake_provider(db):
        return SimpleNamespace(is_managed=True, is_enabled=True, status="available")

    async def fake_rows(db):
        return [], {}

    monkeypatch.setattr(service, "_read_raw", fake_read_raw)
    monkeypatch.setattr(service, "_provider_row", fake_provider)
    monkeypatch.setattr(service, "_load_rows", fake_rows)

    snap = asyncio.run(service.get_snapshot(None))
    assert snap.reachable is False
    assert snap.state == "unreachable"
    assert snap.reason == "timeout"
    assert [m.model_id for m in snap.models] == list(ids)
    assert all(m.ready is False for m in snap.models)
    assert all(m.approved is False for m in snap.models)


def test_queue_timeout_fails_fast_with_busy(monkeypatch):
    monkeypatch.setattr(config_module.settings, "KLLM_CLOUD_CONCURRENCY_LIMIT", 1, raising=False)
    monkeypatch.setattr(config_module.settings, "KLLM_CLOUD_QUEUE_TIMEOUT_S", 0.01, raising=False)
    service.invalidate_cache()

    async def run():
        client = client_module.kllm_cloud_client
        async with client.permit():
            with pytest.raises(KllmCloudBusyError) as exc:
                async with client.permit():
                    pass
        return exc.value

    error = asyncio.run(run())
    assert error.reason_code == "concurrency_limit"
    assert error.status_code == 429


def test_runtime_availability_state_transitions():
    from app.services import kllm_cloud_service as svc

    svc.invalidate_cache()
    assert svc.runtime_state_for("m1") == "unknown"

    svc.record_runtime_outcome("m1", succeeded=True)
    assert svc.runtime_state_for("m1") == "recently_responded"

    svc.record_runtime_outcome("m2", succeeded=False, model_specific_unavailable=True)
    assert svc.runtime_state_for("m2") == "temporarily_unavailable"

    # A timeout/generic failure does not change state.
    svc.record_runtime_outcome("m1", succeeded=False, model_specific_unavailable=False)
    assert svc.runtime_state_for("m1") == "recently_responded"


# --- available-models endpoint includes kLLM Cloud --------------------------

def test_available_models_includes_kllm_cloud(
    test_db, monkeypatch, anon_client, user_auth_token, mock_user
):
    """kLLM Cloud models appear in /repositories/available-models when enabled."""
    from app.core import config as config_module
    from app.services import api_key_service as aks
    from app.services import kllm_cloud_service as cloud_service
    from app.services.model_overrides import model_overrides_service as mos
    from app.services.provider_registry import provider_registry_service as prs

    monkeypatch.setattr(config_module.settings, "KLLM_CLOUD_ENABLED", True, raising=False)
    monkeypatch.setattr(config_module.settings, "APP_ENV", "testing", raising=False)

    async def fake_get_usable(db):
        from app.models.provider import ProviderRegistry

        return [
            ProviderRegistry(
                name="kllm-cloud",
                display_name="kLLM Cloud",
                slug="kllm-cloud",
                is_managed=True,
                is_enabled=True,
                status="available",
            )
        ]

    monkeypatch.setattr(prs, "get_usable", fake_get_usable)

    async def fake_model_options(db, *, surface="chat"):
        return [
            {
                "model_name": "kllm-cloud:qwen3.8-27b",
                "canonical_model_name": "kllm-cloud:qwen3.8-27b",
                "model_id": "qwen3.8-27b",
                "provider": "kllm-cloud",
                "accessible": True,
                "admin_disabled": False,
                "readiness": "ready",
                "reason_code": "ready",
            },
        ]

    monkeypatch.setattr(cloud_service, "model_options", fake_model_options)
    async def _empty_disabled_map(db, provider_slug=None):
        return {}
    monkeypatch.setattr(mos, "get_disabled_map", _empty_disabled_map)
    async def _empty_keys(db, user_id):
        return []
    monkeypatch.setattr(aks, "get_all_for_user", _empty_keys)

    response = anon_client.get(
        "/api/v1/repositories/available-models",
        headers={"Authorization": f"Bearer {user_auth_token}"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert "kllm-cloud" in body, f"kllm-cloud not in {list(body.keys())}"
    cloud_models = body["kllm-cloud"]
    assert len(cloud_models) == 1
    assert cloud_models[0]["model_name"] == "kllm-cloud:qwen3.8-27b"
    assert cloud_models[0]["accessible"] is True


def test_available_models_excludes_kllm_cloud_when_disabled(
    test_db, monkeypatch, anon_client, user_auth_token, mock_user
):
    """kLLM Cloud models are excluded when KLLM_CLOUD_ENABLED=false."""
    from app.core import config as config_module
    from app.services.provider_registry import provider_registry_service as prs

    monkeypatch.setattr(config_module.settings, "KLLM_CLOUD_ENABLED", False, raising=False)

    async def fake_get_usable(db):
        from app.models.provider import ProviderRegistry

        return [
            ProviderRegistry(
                name="kllm-cloud",
                display_name="kLLM Cloud",
                slug="kllm-cloud",
                is_managed=True,
                is_enabled=True,
                status="available",
            )
        ]

    monkeypatch.setattr(prs, "get_usable", fake_get_usable)

    response = anon_client.get(
        "/api/v1/repositories/available-models",
        headers={"Authorization": f"Bearer {user_auth_token}"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert "kllm-cloud" not in body
