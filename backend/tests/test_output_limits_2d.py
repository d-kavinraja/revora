"""The requested output ceiling must reach the provider, not be dropped."""

import uuid
from types import SimpleNamespace

import pytest

from app.ai.llm import llm_service


class _Recorder:
    def __init__(self, finish_reason="stop"):
        self.kwargs = None
        self.finish_reason = finish_reason

    async def __call__(self, **kwargs):
        self.kwargs = kwargs
        choice = SimpleNamespace(
            message=SimpleNamespace(content="done"), finish_reason=self.finish_reason
        )
        return SimpleNamespace(
            choices=[choice],
            usage=SimpleNamespace(prompt_tokens=7, completion_tokens=3),
        )


@pytest.fixture
def captured(monkeypatch):
    recorder = _Recorder()

    async def _fake(_self, user_id, provider, api_key_id):
        return "sk-test"

    async def _not_managed(_self, provider):
        return False

    def _resolve(_self, provider, model):
        return (model, None)

    monkeypatch.setattr(type(llm_service), "_resolve_api_key", _fake)
    monkeypatch.setattr(type(llm_service), "_is_managed", _not_managed)
    monkeypatch.setattr(type(llm_service), "_resolve_model", _resolve)
    monkeypatch.setattr("app.ai.llm.acompletion", recorder)
    return recorder


@pytest.mark.asyncio
async def test_max_tokens_reaches_provider(captured):
    text, _in, _out, reason = await llm_service.get_completion(
        user_id=uuid.uuid4(),
        provider="openai",
        messages=[{"role": "user", "content": "hi"}],
        model="gpt-test",
        api_key_id="k",
        max_tokens=4096,
    )
    assert text == "done"
    assert reason == "stop"
    assert captured.kwargs["max_tokens"] == 4096


@pytest.mark.asyncio
async def test_no_ceiling_does_not_invent_one(captured):
    await llm_service.get_completion(
        user_id=uuid.uuid4(),
        provider="openai",
        messages=[{"role": "user", "content": "hi"}],
        model="gpt-test",
        api_key_id="k",
    )
    assert "max_tokens" not in captured.kwargs


@pytest.mark.asyncio
async def test_length_reason_is_surfaced(monkeypatch, captured):
    captured.finish_reason = "length"
    _text, _in, _out, reason = await llm_service.get_completion(
        user_id=uuid.uuid4(),
        provider="openai",
        messages=[{"role": "user", "content": "hi"}],
        model="gpt-test",
        api_key_id="k",
        max_tokens=128,
    )
    assert reason == "length"
