"""Regression tests for model-aware review output limits (2048-token truncation)."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.ai.model_registry import ModelCapabilities
from app.orchestrator.models import LLMResponse
from app.pipeline import orchestrator
from app.pipeline.orchestrator import review_pipeline


class _FakeSession:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False


@pytest.mark.asyncio
async def test_review_output_limit_uses_model_capability(monkeypatch):
    caps = ModelCapabilities(
        provider="groq",
        model="openai/gpt-oss-20b",
        input_window=131072,
        input_source="metadata",
        max_output_tokens=32768,
        output_source="metadata",
    )
    monkeypatch.setattr(
        "app.pipeline.orchestrator.AsyncSessionLocal",
        lambda: _FakeSession(),
    )
    monkeypatch.setattr(
        "app.ai.model_registry.resolve_model_capabilities",
        AsyncMock(return_value=caps),
    )
    limit = await review_pipeline._resolve_review_output_limit(
        "groq", "openai/gpt-oss-20b", SimpleNamespace(total_tokens=4096)
    )
    assert limit == 32768


@pytest.mark.asyncio
async def test_review_output_limit_bounds_by_remaining_context(monkeypatch):
    caps = ModelCapabilities(
        provider="groq",
        model="openai/gpt-oss-20b",
        input_window=4096,
        input_source="metadata",
        max_output_tokens=32768,
        output_source="metadata",
    )
    monkeypatch.setattr("app.pipeline.orchestrator.AsyncSessionLocal", lambda: _FakeSession())
    monkeypatch.setattr(
        "app.ai.model_registry.resolve_model_capabilities",
        AsyncMock(return_value=caps),
    )
    limit = await review_pipeline._resolve_review_output_limit(
        "groq", "openai/gpt-oss-20b", SimpleNamespace(total_tokens=3000)
    )
    assert limit == 584


@pytest.mark.asyncio
async def test_stage_llm_passes_model_output_limit_to_orchestrator(monkeypatch):
    monkeypatch.setattr(
        review_pipeline,
        "_resolve_review_output_limit",
        AsyncMock(return_value=32768),
    )
    response = LLMResponse(
        content="{}",
        provider="groq",
        model="openai/gpt-oss-20b",
        input_tokens=100,
        output_tokens=12,
        latency_ms=10,
        finish_reason="stop",
    )
    complete = AsyncMock(return_value=response)
    monkeypatch.setattr(orchestrator.llm_orchestrator, "complete", complete)

    class _Emitter:
        async def emit(self, *args, **kwargs):
            return None

    result = await review_pipeline._stage_llm(
        _Emitter(),
        SimpleNamespace(total_tokens=1000),
        "user-id",
        "groq",
        "openai/gpt-oss-20b",
    )
    assert result is response
    assert complete.await_args.kwargs["max_output_tokens"] == 32768


@pytest.mark.asyncio
async def test_output_limit_bootstraps_empty_worker_registry(monkeypatch):
    from app.ai import model_registry as registry_module
    from app.ai.model_registry import CanonicalModel, ModelCapabilities

    class FakeRegistry:
        def __init__(self):
            self.models = {}

        def resolve(self, provider, model):
            return self.models.get((provider, model))

        def discover_models(self):
            self.models[("groq", "openai/gpt-oss-20b")] = CanonicalModel(
                provider="groq",
                provider_model_name="openai/gpt-oss-20b",
                canonical_model_name="openai/gpt-oss-20b",
                litellm_model_name="groq/openai/gpt-oss-20b",
                model_name="openai/gpt-oss-20b",
                context_window=131072,
                max_output_tokens=32768,
            )

    caps = ModelCapabilities(
        provider="groq",
        model="openai/gpt-oss-20b",
        input_window=None,
        input_source="unknown",
        max_output_tokens=None,
        output_source="unknown",
    )
    monkeypatch.setattr(registry_module, "canonical_registry", FakeRegistry())
    monkeypatch.setattr(
        registry_module,
        "resolve_model_capabilities",
        AsyncMock(return_value=caps),
    )
    monkeypatch.setattr(
        "app.pipeline.orchestrator.AsyncSessionLocal",
        lambda: _FakeSession(),
    )
    limit = await review_pipeline._resolve_review_output_limit(
        "groq", "openai/gpt-oss-20b", SimpleNamespace(total_tokens=1000)
    )
    assert limit == 32768


def test_discover_models_populates_output_capability(monkeypatch):
    import sys
    from types import SimpleNamespace

    from app.ai.model_registry import CanonicalModelRegistry

    fake_litellm = SimpleNamespace(
        model_cost={
            "groq/openai/gpt-oss-20b": {
                "litellm_provider": "groq",
                "max_input_tokens": 131072,
                "max_output_tokens": 32768,
                "max_tokens": 32768,
            }
        }
    )
    monkeypatch.setitem(sys.modules, "litellm", fake_litellm)
    registry = CanonicalModelRegistry()
    registry.discover_models()
    model = registry.resolve("groq", "openai/gpt-oss-20b")
    assert model is not None
    assert model.context_window == 131072
    assert model.max_output_tokens == 32768
