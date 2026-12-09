"""Mocked Chat API integration for kLLM Cloud.

No test performs inference: the cloud transport is replaced, so these tests
prove routing, gating and error mapping only. No relay request leaves the
process and no quota is consumed outside the normal (mocked) chat path.
"""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from app.ai.llm import llm_service
from app.core import config as config_module
from app.services import kllm_cloud_service as service
from app.services import kllm_service
from app.services.chat_service import reset_chat_runtime_state
from app.services.kllm_cloud_errors import KllmCloudNotApprovedError

CHAT_ID = "qwen3.8-27b"
KEY = service.cloud_key(CHAT_ID)
BASE = "http://127.0.0.1:8080"


@pytest.fixture(autouse=True)
def _reset():
    reset_chat_runtime_state()
    service.invalidate_cache()
    yield
    reset_chat_runtime_state()
    service.invalidate_cache()


@pytest.fixture(autouse=True)
def _patch_chat_db(test_db, monkeypatch):
    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def _cm():
        yield test_db

    monkeypatch.setattr("app.api.v1.endpoints.chat.AsyncSessionLocal", _cm)


@pytest.fixture(autouse=True)
def _configure(monkeypatch):
    monkeypatch.setattr(config_module.settings, "KLLM_CLOUD_ENABLED", True, raising=False)
    monkeypatch.setattr(config_module.settings, "KLLM_CLOUD_BASE_URL", BASE, raising=False)
    monkeypatch.setattr(config_module.settings, "KLLM_CLOUD_API_KEY", "sk-kllm-test-only", raising=False)
    monkeypatch.setattr(config_module.settings, "KLLM_CLOUD_ALLOW_HTTP", True, raising=False)
    monkeypatch.setattr(config_module.settings, "APP_ENV", "testing", raising=False)
    monkeypatch.setattr(config_module.settings, "REDIS_URL", None, raising=False)


def _payload(**overrides):
    payload = {"model": KEY, "messages": [{"role": "user", "content": "Hello"}], "stream": False}
    payload.update(overrides)
    return payload


def _ready() -> service.CloudModel:
    return service.CloudModel(
        model_id=CHAT_ID,
        display_name="Qwen3.8 27B",
        kind="chat",
        context_window=131072,
        approved=True,
        chat_enabled=True,
        review_enabled=True,
        ready=True,
        reason_code="ready",
    )


def _parse_sse(body: str) -> list[dict]:
    events = []
    for frame in body.split("\n\n"):
        frame = frame.strip()
        if frame.startswith("data:"):
            events.append(json.loads(frame[len("data:"):].strip()))
    return events


async def _never(*_a, **_k):
    raise AssertionError("a different provider must never be used")


async def test_cloud_chat_uses_the_cloud_client_with_the_bare_id(client, monkeypatch):
    captured = {}

    async def fake_ready(db, model, *, surface="chat"):
        captured["gate"] = (model, surface)
        return _ready()

    async def fake_complete(model, messages, **_kwargs):
        captured["model"] = model
        return ("cloud reply", 7, 5, "stop")

    monkeypatch.setattr(service, "ensure_model_ready", fake_ready)
    monkeypatch.setattr(llm_service, "complete_cloud", fake_complete)
    monkeypatch.setattr(llm_service, "complete_managed", _never)

    response = client.post("/api/v1/chat/completions", json=_payload())
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["content"] == "cloud reply"
    assert body["model"] == KEY
    assert captured["model"] == CHAT_ID
    assert captured["gate"] == (KEY, "chat")


async def test_cloud_chat_streams_the_same_sse_contract(client, monkeypatch):
    async def fake_ready(db, model, *, surface="chat"):
        return _ready()

    async def fake_stream(model, messages, **_kwargs):
        assert model == CHAT_ID
        yield "Hel"
        yield "lo"

    monkeypatch.setattr(service, "ensure_model_ready", fake_ready)
    monkeypatch.setattr(llm_service, "stream_cloud_completion", fake_stream)
    monkeypatch.setattr(llm_service, "stream_managed_completion", _never)

    with client.stream(
        "POST", "/api/v1/chat/completions", json=_payload(stream=True)
    ) as response:
        assert response.status_code == 200, response.read()
        assert "text/event-stream" in response.headers["content-type"]
        body = "".join(response.iter_text())

    events = _parse_sse(body)
    assert {"type": "delta", "content": "Hel"} in events
    assert {"type": "delta", "content": "lo"} in events


async def test_unapproved_cloud_model_is_refused_with_a_safe_code(client, monkeypatch):
    async def fake_ready(db, model, *, surface="chat"):
        raise KllmCloudNotApprovedError(
            "This model is not available for Chat in kLLM Cloud.",
            reason_code="not_approved",
            definitive=True,
        )

    monkeypatch.setattr(service, "ensure_model_ready", fake_ready)
    monkeypatch.setattr(llm_service, "complete_cloud", _never)

    response = client.post("/api/v1/chat/completions", json=_payload())
    assert response.status_code == 404, response.text
    detail = response.json()["detail"]
    code = detail.get("code") if isinstance(detail, dict) else detail
    assert code == "not_approved"
    assert "127.0.0.1" not in response.text


async def test_cloud_key_with_a_mismatched_provider_assertion_is_rejected(client):
    response = client.post(
        "/api/v1/chat/completions", json=_payload(provider="kllm")
    )
    assert response.status_code == 400

def _kllm_snapshot() -> SimpleNamespace:
    return SimpleNamespace(
        enabled=False,
        configured=False,
        reachable=False,
        stale=False,
        error=None,
        models=[],
        generated_at=datetime.now(UTC),
    )


async def test_catalog_lists_only_approved_cloud_chat_models(client, monkeypatch):
    approved = _ready()
    pending = replace(
        approved, approved=False, ready=False, reason_code="not_approved"
    )
    media = service.CloudModel(
        model_id="sdxl-turbo",
        display_name="SDXL Turbo",
        kind="media",
        approved=True,
    )
    snapshot = service.CloudSnapshot(
        enabled=True,
        configured=True,
        reachable=True,
        models=[approved, pending, media],
        counts={"advertised": 3},
    )

    async def fake_cloud(db, **_kwargs):
        return snapshot

    async def fake_kllm(db, **_kwargs):
        return _kllm_snapshot()

    monkeypatch.setattr(service, "get_snapshot", fake_cloud)
    monkeypatch.setattr(kllm_service, "get_snapshot", fake_kllm)

    response = client.get("/api/v1/chat/models")
    assert response.status_code == 200, response.text
    body = response.json()
    keys = {m["key"]: m for m in body["models"]}
    assert KEY in keys
    assert keys[KEY]["provider"] == "kllm-cloud"
    assert keys[KEY]["category"] == "kllm-cloud"
    assert keys[KEY]["ready"] is True
    # Pending and media entries never reach the user catalogue.
    assert service.cloud_key("sdxl-turbo") not in keys
    assert len([k for k in keys if k.startswith("kllm-cloud:")]) == 1
    providers = {p["provider"]: p for p in body["providers"]}
    assert providers["kllm-cloud"]["enabled"] is True
    assert providers["kllm-cloud"]["state"] == "ready"
    assert "127.0.0.1" not in response.text


def test_a_retired_provider_key_is_rejected_instead_of_routed(client, monkeypatch):
    """A key from a removed provider must fail honestly, never reach kLLM."""

    async def _never(*_a, **_k):
        raise AssertionError("a retired key must not reach any provider client")

    monkeypatch.setattr(llm_service, "complete_managed", _never)
    monkeypatch.setattr(llm_service, "complete_cloud", _never)

    for retired in ("hosted-ollama:llama3", "hosted_ollama:llama3"):
        response = client.post(
            "/api/v1/chat/completions",
            json={"model": retired, "messages": [{"role": "user", "content": "hi"}]},
        )
        assert response.status_code == 400, response.text
        detail = response.json()["detail"]
        assert detail["code"] == "model_unavailable"
        assert "no longer available" in detail["message"]
