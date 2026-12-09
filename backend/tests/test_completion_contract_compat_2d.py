"""Backward compatibility of the completion contract (Phase 2D).

Phase 2D added a fourth element (the provider stop reason) to
``LLMService.get_completion`` and an optional ``max_tokens`` keyword. Neither
may become a hard break: callers and provider adapters written against the
3-element, keyword-free shape must keep working.
"""

import asyncio
import uuid

import pytest

from app.ai.llm import normalize_completion_result


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (("text", 10, 5), ("text", 10, 5, "")),
        (("text", 10, 5, "length"), ("text", 10, 5, "length")),
        (("text", 10, 5, None), ("text", 10, 5, "")),
        (("text", 10, 5, "STOP"), ("text", 10, 5, "stop")),
        ((None, 0, 0), (None, 0, 0, "")),
        ([], (None, 0, 0, "")),
        (("text",), ("text", 0, 0, "")),
    ],
)
def test_both_shapes_normalize(raw, expected):
    assert normalize_completion_result(raw) == expected


def test_orchestrator_survives_an_adapter_without_max_tokens(monkeypatch):
    """A provider adapter that predates the output cap still serves the call."""
    from app.orchestrator import orchestrator as orch_mod

    calls = []

    async def legacy_signature(*, user_id, provider, messages, model=None, api_key_id=None):
        calls.append(provider)
        return "answer", 3, 4  # the old 3-tuple

    monkeypatch.setattr(orch_mod.llm_service, "get_completion", legacy_signature)
    orchestrator = orch_mod.LLMOrchestrator()
    result = asyncio.run(
        orchestrator._completion(
            user_id=uuid.uuid4(),
            provider="p",
            messages=[{"role": "user", "content": "hi"}],
            model="m",
            max_output_tokens=64,
        )
    )
    assert calls == ["p"]
    assert normalize_completion_result(result) == ("answer", 3, 4, "")


def test_orchestrator_does_not_pass_a_cap_it_was_not_given(monkeypatch):
    from app.orchestrator import orchestrator as orch_mod

    seen = {}

    async def capture(**kwargs):
        seen.update(kwargs)
        return "answer", 1, 1, "stop"

    monkeypatch.setattr(orch_mod.llm_service, "get_completion", capture)
    orchestrator = orch_mod.LLMOrchestrator()
    asyncio.run(
        orchestrator._completion(
            user_id=uuid.uuid4(),
            provider="p",
            messages=[],
            model="m",
            max_output_tokens=None,
        )
    )
    assert "max_tokens" not in seen