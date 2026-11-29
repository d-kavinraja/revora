"""Phase 2 instrumentation: attribution, surface, provenance, no duplicates."""

from __future__ import annotations

import hashlib
import uuid
from contextlib import asynccontextmanager

import pytest
from sqlalchemy import select

from app.ai.llm import llm_service
from app.core import config as config_module
from app.models.observability import LLMRequestLog
from app.services import hosted_ollama_service as hosted
from app.services import usage_recorder as recorder_module
from app.services.analytics_shared import (
    SURFACE_CHAT,
    SURFACE_REVIEW,
    USAGE_SOURCE_PROVIDER,
    USAGE_SOURCE_UNKNOWN,
)
from app.services.chat_service import reset_chat_runtime_state
from app.services.hosted_ollama_service import HostedModel, hosted_key
from app.services.platform_settings import platform_settings_service
from app.services.usage_recorder import UsageRecorder

MODEL = "qwen3:1.7b-q4_K_M"
KEY = hosted_key(MODEL)
BASE = "http://hosted.test:11434"


@pytest.fixture(autouse=True)
def _reset():
    reset_chat_runtime_state()
    hosted.reset_runtime_state()
    yield
    reset_chat_runtime_state()
    hosted.reset_runtime_state()


@pytest.fixture(autouse=True)
def _configure(monkeypatch):
    monkeypatch.setattr(
        config_module.settings, "REVORA_HOSTED_OLLAMA_ENABLED", True, raising=False
    )
    monkeypatch.setattr(
        config_module.settings, "REVORA_HOSTED_OLLAMA_BASE_URL", BASE, raising=False
    )
    monkeypatch.setattr(
        config_module.settings, "REVORA_HOSTED_OLLAMA_URL_TOKEN", None, raising=False
    )
    monkeypatch.setattr(
        config_module.settings, "REVORA_HOSTED_WAKE_ENABLED", False, raising=False
    )
    monkeypatch.setattr(config_module.settings, "REDIS_URL", None, raising=False)


@pytest.fixture
def analytics_enabled(monkeypatch):
    async def _enabled(*_a, **_k):
        return True

    monkeypatch.setattr(
        platform_settings_service, "is_usage_analytics_enabled", _enabled
    )


@pytest.fixture
def recorder_on_test_db(test_db, monkeypatch):
    @asynccontextmanager
    async def _cm():
        yield test_db

    recorder = UsageRecorder(session_factory=_cm)
    monkeypatch.setattr(recorder_module, "usage_recorder", recorder)
    monkeypatch.setattr("app.api.v1.endpoints.chat.AsyncSessionLocal", _cm)
    return recorder


@pytest.fixture
def ready_hosted(monkeypatch):
    async def fake_ensure(_db, _key):
        return HostedModel(key=KEY, model=MODEL, context_window=40960)

    monkeypatch.setattr(hosted, "ensure_model_ready", fake_ensure)


def _payload(**overrides):
    payload = {
        "model": KEY,
        "messages": [{"role": "user", "content": "Hello"}],
        "stream": False,
    }
    payload.update(overrides)
    return payload


async def _rows(test_db):
    result = await test_db.execute(select(LLMRequestLog))
    return list(result.scalars().all())


async def test_temporary_chat_non_streaming_records_usage_once(
    client, test_db, monkeypatch, analytics_enabled, recorder_on_test_db, ready_hosted
):
    async def fake_complete(model, messages, **kwargs):
        return "hosted reply", 10, 20

    monkeypatch.setattr(llm_service, "complete_hosted", fake_complete)

    response = client.post("/api/v1/chat/completions", json=_payload())
    assert response.status_code == 200, response.text

    rows = await _rows(test_db)
    assert len(rows) == 1
    row = rows[0]
    assert row.surface == SURFACE_CHAT
    assert row.feature == "chat"
    assert row.provider == hosted.HOSTED_PROVIDER_SLUG
    assert row.status == "success"
    assert (row.input_tokens, row.output_tokens) == (10, 20)
    # Provider figures came from the provider's own completion report.
    assert row.usage_source == USAGE_SOURCE_PROVIDER
    # Temporary chat stores no prompt or output text, not even a hash of it.
    assert row.response_hash is None
    assert row.messages_hash == hashlib.sha256(b"[]").hexdigest()


async def test_temporary_chat_streaming_records_once_on_close(
    client, test_db, monkeypatch, analytics_enabled, recorder_on_test_db, ready_hosted
):
    async def fake_stream(model, messages, **kwargs):
        yield "Hel"
        yield "lo"

    monkeypatch.setattr(llm_service, "stream_hosted_completion", fake_stream)

    with client.stream(
        "POST", "/api/v1/chat/completions", json=_payload(stream=True)
    ) as response:
        assert response.status_code == 200
        body = "".join(response.iter_text())
    assert '"type":"done"' in body

    rows = await _rows(test_db)
    assert len(rows) == 1
    row = rows[0]
    assert row.surface == SURFACE_CHAT
    assert row.status == "success"
    # No usage frame was emitted, so provenance is unknown rather than claimed.
    assert row.usage_source == USAGE_SOURCE_UNKNOWN
    assert (row.input_tokens, row.output_tokens) == (0, 0)


async def test_chat_records_nothing_when_analytics_is_disabled(
    client, test_db, monkeypatch, recorder_on_test_db, ready_hosted
):
    async def _disabled(*_a, **_k):
        return False

    monkeypatch.setattr(
        platform_settings_service, "is_usage_analytics_enabled", _disabled
    )

    async def fake_complete(model, messages, **kwargs):
        return "hosted reply", 10, 20

    monkeypatch.setattr(llm_service, "complete_hosted", fake_complete)

    response = client.post("/api/v1/chat/completions", json=_payload())
    assert response.status_code == 200
    assert await _rows(test_db) == []


async def test_review_usage_stats_carry_review_surface_and_provenance(
    monkeypatch, test_db, analytics_enabled
):
    from app.services.token_manager import token_manager

    @asynccontextmanager
    async def _cm():
        yield test_db

    async def legacy_noop(*_a, **_k):
        return None

    # Keep the legacy llm_token_usage write out of the real database.
    monkeypatch.setattr("app.github.shared.AsyncSessionLocal", _cm)
    monkeypatch.setattr(token_manager, "record_usage", legacy_noop)

    captured = []

    async def capture(record):
        captured.append(record)
        return True

    monkeypatch.setattr("app.github.shared.record_if_enabled", capture)

    from app.github.shared import record_usage_stats

    review_id = uuid.uuid4()
    user_id = uuid.uuid4()
    await record_usage_stats(
        review_id=review_id,
        user_id=str(user_id),
        provider="openai",
        model="gpt-4o",
        input_tokens=120,
        output_tokens=80,
        latency_ms=1500.0,
        usage_reported=True,
    )
    assert len(captured) == 1
    record = captured[0]
    assert record.surface == SURFACE_REVIEW
    assert record.review_id == review_id
    assert record.user_id == user_id
    assert record.evidence == "provider"

    captured.clear()
    await record_usage_stats(
        review_id=review_id,
        user_id=str(user_id),
        provider="openai",
        model="gpt-4o",
        input_tokens=120,
        output_tokens=80,
        latency_ms=1500.0,
        usage_reported=False,
    )
    assert captured[0].evidence == "estimated"


async def test_retry_failover_marks_provenance(monkeypatch):
    from app.orchestrator.models import LLMResponse
    from app.services.retry_failover import retry_failover

    async def reported(*_a, **_k):
        return "text", 10, 5

    async def estimated(*_a, **_k):
        return "some answer here", 0, 0

    messages = [{"role": "user", "content": "hi"}]
    monkeypatch.setattr(retry_failover.llm_service, "get_completion", reported)
    result = await retry_failover.execute(
        user_id=str(uuid.uuid4()),
        provider="openai",
        model="gpt-4o",
        messages=messages,
    )
    assert isinstance(result, LLMResponse)
    assert result.usage_reported is True
    assert (result.input_tokens, result.output_tokens) == (10, 5)

    monkeypatch.setattr(retry_failover.llm_service, "get_completion", estimated)
    result = await retry_failover.execute(
        user_id=str(uuid.uuid4()),
        provider="openai",
        model="gpt-4o",
        messages=messages,
    )
    assert result.usage_reported is False
    assert result.output_tokens > 0  # a local estimate, honestly labelled
