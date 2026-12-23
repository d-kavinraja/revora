"""Stop-reason propagation across deployment modes (Phase 2D).

Revora runs three ways: Cloud (managed kLLM Cloud), Self-Hosted (managed kLLM
gateway) and Local (Ollama / a local runtime). Each path must report why a
completion ended, because that is the only fact that distinguishes a finished
answer from one an output limit cut short.
"""

import asyncio
import uuid
from types import SimpleNamespace

from app.ai import llm as llm_mod


def _run(coro):
    return asyncio.run(coro)


def test_cloud_completion_returns_the_stop_reason(monkeypatch):
    async def _complete(model_id, messages, **kwargs):
        assert kwargs["max_tokens"] == 512
        return SimpleNamespace(
            content="hi", prompt_tokens=7, completion_tokens=3, finish_reason="LENGTH"
        )

    async def _ready(db, model_id, surface="review"):
        return None

    import app.ai.kllm_cloud_client as cloud_client
    from app.services import kllm_cloud_service

    monkeypatch.setattr(kllm_cloud_service, "ensure_model_ready", _ready)
    monkeypatch.setattr(kllm_cloud_service, "model_id_from_key", lambda m: "m")
    monkeypatch.setattr(
        cloud_client.kllm_cloud_client, "complete", _complete, raising=True
    )

    result = _run(
        llm_mod.llm_service._cloud_completion(
            "m", [{"role": "user", "content": "x"}], max_tokens=512
        )
    )
    assert result == ("hi", 7, 3, "length")


def test_get_completion_reports_the_reason_for_a_generic_provider(monkeypatch):
    async def _acompletion(**kwargs):
        return SimpleNamespace(
            choices=[
                SimpleNamespace(
                    finish_reason="length",
                    message=SimpleNamespace(content="partial"),
                )
            ],
            usage=SimpleNamespace(prompt_tokens=10, completion_tokens=4),
        )

    async def _no_key(self, user_id, provider, api_key_id=None):
        return "test-key"

    monkeypatch.setattr(llm_mod, "acompletion", _acompletion)
    monkeypatch.setattr(type(llm_mod.llm_service), "_is_cloud", lambda _self, p: _cb(False))
    monkeypatch.setattr(type(llm_mod.llm_service), "_is_managed", lambda _self, p: _cb(False))
    monkeypatch.setattr(type(llm_mod.llm_service), "_resolve_api_key", _no_key)
    text, tin, tout, reason = _run(
        llm_mod.llm_service.get_completion(
            user_id=uuid.uuid4(),
            provider="ollama",
            messages=[{"role": "user", "content": "x"}],
            model="llama",
            max_tokens=32,
        )
    )
    assert text == "partial"
    assert (tin, tout) == (10, 4)
    assert reason == "length"


def _cb(value):
    async def _inner(*args, **kwargs):
        return value

    return _inner()