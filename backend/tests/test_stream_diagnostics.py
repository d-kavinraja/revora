"""Tests for the streaming diagnostics.

The diagnostics exist so a streaming failure can be classified after the fact.
These tests pin three properties:

* the eight outcomes are told apart from the stream's own behaviour;
* exactly one record is emitted per stream, correlated by request id;
* the record can never carry message content - only allow-listed metadata.

Nothing here contacts the relay or a model backend: the chat stream uses
in-process fake upstreams, and the upstream client uses httpx.MockTransport.
"""

from __future__ import annotations

import asyncio
import json
import logging

import httpx
import pytest

from app.ai import kllm_cloud_client as client_module
from app.ai.kllm_client import ContentDelta, StreamMeta
from app.ai.kllm_cloud_client import KllmCloudClient
from app.core import config as config_module
from app.core import stream_diagnostics as diag
from app.services.kllm_cloud_errors import KllmCloudUnavailableError

REQUEST_ID = "0123456789abcdef0123456789abcdef"
SECRET = "sk-must-never-appear-in-a-diagnostic"


class _Capture(logging.Handler):
    """Collects the structured diagnostic records the emitter writes."""

    def __init__(self) -> None:
        super().__init__(level=logging.INFO)
        self.records: list[dict] = []

    def emit(self, record: logging.LogRecord) -> None:
        message = record.getMessage()
        marker = "stream_diag "
        index = message.find(marker)
        if index < 0:
            return
        self.records.append(json.loads(message[index + len(marker) :]))


@pytest.fixture
def diagnostics():
    """Capture stream diagnostics without changing how they are emitted."""
    logger = logging.getLogger(diag.LOGGER_NAME)
    capture = _Capture()
    logger.addHandler(capture)
    try:
        yield capture
    finally:
        logger.removeHandler(capture)


class _Request:
    """Minimal Request stand-in: the generator consults only the probe."""

    def __init__(self, disconnected: bool = False) -> None:
        self._disconnected = disconnected

    async def is_disconnected(self) -> bool:
        return self._disconnected


async def _drain(upstream, *, request=None, **kwargs) -> list[dict]:
    """Run one chat stream and return its parsed SSE frames."""
    from app.services.chat_service import stream_chat_sse

    frames = []
    async for event in stream_chat_sse(
        request or _Request(),
        user_id="diagnostics-test",
        model="kllm-cloud:qwen3.8-27b",
        messages=[{"role": "user", "content": "hi"}],
        max_tokens=8,
        temperature=None,
        stream_factory=lambda: upstream(),
        **kwargs,
    ):
        frames.append(json.loads(event.removeprefix("data: ").strip()))
    return frames


def _only(diagnostics) -> dict:
    assert len(diagnostics.records) == 1, diagnostics.records
    return diagnostics.records[0]


# --- outcome classification ---------------------------------------------------


async def test_completed_stream_is_classified(diagnostics):
    async def upstream():
        yield ContentDelta("hi")
        yield StreamMeta("done", {"finish_reason": "stop"})

    frames = await _drain(upstream, request_id=REQUEST_ID)

    assert frames == [
        {"type": "delta", "content": "hi"},
        {"type": "done", "finish_reason": "stop"},
    ]
    record = _only(diagnostics)
    assert record["event"] == diag.EVENT_CHAT_STREAM_END
    assert record["outcome"] == diag.OUTCOME_COMPLETED
    assert record["terminal_seen"] is True
    assert record["chars_emitted"] == 2
    assert record["frames_seen"] == 2
    assert record["request_id"] == REQUEST_ID
    assert record["first_token_ms"] is not None
    assert record["first_token_ms"] <= record["last_content_ms"]
    assert record["total_ms"] >= record["last_content_ms"]


async def test_the_sse_wire_format_is_unchanged(diagnostics):
    """The diagnostics add no frame and change no frame."""
    from app.services.chat_service import stream_chat_sse

    events = []

    async def upstream():
        yield ContentDelta("hi")
        yield StreamMeta("done", {"finish_reason": "stop"})

    async for event in stream_chat_sse(
        _Request(),
        user_id="diagnostics-test",
        model="kllm-cloud:qwen3.8-27b",
        messages=[{"role": "user", "content": "hi"}],
        max_tokens=8,
        temperature=None,
        stream_factory=upstream,
        request_id=REQUEST_ID,
    ):
        events.append(event)

    assert events == [
        'data: {"type":"delta","content":"hi"}\n\n',
        'data: {"type":"done","finish_reason":"stop"}\n\n',
    ]
    assert len(diagnostics.records) == 1


async def test_upstream_eof_without_terminal_is_classified(diagnostics):
    async def upstream():
        yield ContentDelta("partial")

    frames = await _drain(upstream, request_id=REQUEST_ID)

    # The SSE contract is unchanged: the backend still announces its own
    # terminal frame with the incomplete reason.
    assert frames == [
        {"type": "delta", "content": "partial"},
        {"type": "done", "finish_reason": "incomplete"},
    ]
    record = _only(diagnostics)
    assert record["outcome"] == diag.OUTCOME_UPSTREAM_EOF_NO_TERMINAL
    assert record["terminal_seen"] is False


async def test_prefill_timeout_is_classified(diagnostics):
    async def upstream():
        await asyncio.sleep(3600)
        yield  # pragma: no cover - never reached

    frames = await _drain(
        upstream, first_token_timeout=0.05, idle_timeout=60, total_timeout=60
    )

    assert frames[-1]["type"] == "error"
    assert _only(diagnostics)["outcome"] == diag.OUTCOME_TIMEOUT_PREFILL


async def test_idle_timeout_is_classified(diagnostics):
    async def upstream():
        yield ContentDelta("x")
        await asyncio.sleep(3600)

    frames = await _drain(
        upstream, first_token_timeout=60, idle_timeout=0.05, total_timeout=60
    )

    assert frames[-1]["type"] == "error"
    record = _only(diagnostics)
    assert record["outcome"] == diag.OUTCOME_TIMEOUT_IDLE
    assert record["chars_emitted"] == 1


async def test_total_timeout_is_classified(diagnostics):
    async def upstream():
        await asyncio.sleep(3600)
        yield  # pragma: no cover - never reached

    frames = await _drain(
        upstream, first_token_timeout=60, idle_timeout=60, total_timeout=0.05
    )

    assert frames[-1]["type"] == "error"
    assert _only(diagnostics)["outcome"] == diag.OUTCOME_TIMEOUT_TOTAL


# --- a waiting tick must never end the stream --------------------------------
#
# Regression: the next upstream item used to be awaited with
# ``asyncio.wait_for``. Timing that wait out cancelled ``__anext__``, which
# throws into the upstream generator and closes it, so the following read
# raised StopAsyncIteration straight away. An upstream that was merely slower
# than one status interval was therefore reported as an upstream EOF without a
# terminal frame, and the client was told the answer had ended prematurely.
# A status tick only announces waiting; the upstream read has to survive it.


async def test_a_slow_prefill_survives_the_waiting_status(diagnostics):
    async def upstream():
        # Silent for several status intervals: the relay-prefill shape that
        # produced "The response ended before completion." in the live log.
        await asyncio.sleep(0.25)
        yield ContentDelta("hello")
        yield StreamMeta("done", {"finish_reason": "stop"})

    frames = await _drain(
        upstream,
        first_token_timeout=5,
        idle_timeout=5,
        total_timeout=10,
        status_interval=0.05,
    )

    assert [f["type"] for f in frames].count("status") >= 1
    assert [f for f in frames if f["type"] == "delta"] == [
        {"type": "delta", "content": "hello"}
    ]
    assert frames[-1] == {"type": "done", "finish_reason": "stop"}
    record = _only(diagnostics)
    assert record["outcome"] == diag.OUTCOME_COMPLETED
    assert record["terminal_seen"] is True


async def test_a_gap_after_content_survives_the_waiting_status(diagnostics):
    async def upstream():
        yield ContentDelta("first ")
        await asyncio.sleep(0.25)
        yield ContentDelta("second")
        yield StreamMeta("done", {"finish_reason": "stop"})

    frames = await _drain(
        upstream,
        first_token_timeout=5,
        idle_timeout=5,
        total_timeout=10,
        status_interval=0.05,
    )

    assert "".join(
        f.get("content", "") for f in frames if f["type"] == "delta"
    ) == "first second"
    assert frames[-1] == {"type": "done", "finish_reason": "stop"}
    assert _only(diagnostics)["outcome"] == diag.OUTCOME_COMPLETED


async def test_the_upstream_read_is_stopped_when_the_turn_ends(diagnostics):
    """Surviving a tick must not leave the read running after the turn ends."""
    started = asyncio.Event()
    closed = asyncio.Event()

    async def upstream():
        try:
            started.set()
            await asyncio.sleep(3600)
            yield  # pragma: no cover - never reached
        finally:
            closed.set()

    frames = await _drain(
        upstream, first_token_timeout=0.1, idle_timeout=60, total_timeout=60
    )

    assert frames[-1]["type"] == "error"
    assert _only(diagnostics)["outcome"] == diag.OUTCOME_TIMEOUT_PREFILL
    assert started.is_set() is True
    assert closed.is_set() is True


# --- a reasoning phase must never be mistaken for a stalled prefill ---------
#
# Regression: the prefill deadline used to end only at the first *content*
# token. A reasoning model streams its reasoning as status events for as long
# as it thinks, so a long-context persistent turn was killed mid-prefill at the
# persistent path's 90 s default and reported as "timeout_prefill" even though
# the upstream had been serving frames for over a minute (the live record read
# frames_seen=1519, chars_emitted=0, outcome=timeout_prefill, total_ms=90215).
# Upstream output of any kind - and only that - ends the prefill phase; bare
# relay keepalives never do, and silence after it is still bounded.


async def test_a_reasoning_phase_outlasting_the_prefill_budget_is_not_killed(
    diagnostics,
):
    async def upstream():
        for _ in range(8):
            await asyncio.sleep(0.05)
            yield StreamMeta("status", {"status": "thinking"})
        yield ContentDelta("answer")
        yield StreamMeta("done", {"finish_reason": "stop"})

    frames = await _drain(
        upstream,
        # The reasoning phase alone is longer than the whole prefill budget.
        first_token_timeout=0.2,
        idle_timeout=0.3,
        total_timeout=10,
        status_interval=10,
    )

    assert [f for f in frames if f["type"] == "delta"] == [
        {"type": "delta", "content": "answer"}
    ]
    assert frames[-1] == {"type": "done", "finish_reason": "stop"}
    record = _only(diagnostics)
    assert record["outcome"] == diag.OUTCOME_COMPLETED
    assert record["chars_emitted"] == 6
    assert record["first_item_ms"] < record["first_token_ms"]


async def test_keepalives_alone_still_expire_the_prefill_deadline(diagnostics):
    async def upstream():
        while True:
            await asyncio.sleep(0.02)
            yield StreamMeta("keepalive", {})

    frames = await _drain(
        upstream,
        first_token_timeout=0.2,
        idle_timeout=5,
        total_timeout=5,
        status_interval=5,
    )

    assert frames[-1]["type"] == "error"
    assert frames[-1]["code"] == "timeout"
    record = _only(diagnostics)
    assert record["outcome"] == diag.OUTCOME_TIMEOUT_PREFILL
    assert "first_token_ms" not in record


async def test_silence_after_reasoning_is_still_bounded_by_the_idle_window(
    diagnostics,
):
    async def upstream():
        yield StreamMeta("status", {"status": "thinking"})
        await asyncio.sleep(10)  # then nothing at all

    frames = await _drain(
        upstream,
        first_token_timeout=5,
        idle_timeout=0.15,
        total_timeout=5,
        status_interval=5,
    )

    assert frames[-1]["type"] == "error"
    assert frames[-1]["code"] == "timeout"
    assert _only(diagnostics)["outcome"] == diag.OUTCOME_TIMEOUT_IDLE


async def test_upstream_exception_is_classified_without_its_message(diagnostics):
    async def upstream():
        yield ContentDelta("partial")
        raise RuntimeError(f"relay rejected {SECRET}")

    frames = await _drain(upstream, request_id=REQUEST_ID)

    assert frames[-1]["type"] == "error"
    record = _only(diagnostics)
    assert record["outcome"] == diag.OUTCOME_ERROR
    assert record["error_class"] == "RuntimeError"
    assert SECRET not in json.dumps(record)


async def test_client_disconnect_is_classified(diagnostics):
    async def upstream():
        yield ContentDelta("never")  # pragma: no cover - never reached

    frames = await _drain(upstream, request=_Request(disconnected=True))

    assert frames == []
    assert _only(diagnostics)["outcome"] == diag.OUTCOME_CLIENT_DISCONNECT


async def test_cancellation_is_classified(diagnostics):
    from app.services.chat_service import stream_chat_sse

    async def upstream():
        yield ContentDelta("x")
        await asyncio.sleep(3600)

    async def consume():
        async for _event in stream_chat_sse(
            _Request(),
            user_id="diagnostics-test",
            model="kllm-cloud:qwen3.8-27b",
            messages=[{"role": "user", "content": "hi"}],
            max_tokens=8,
            temperature=None,
            stream_factory=upstream,
            request_id=REQUEST_ID,
        ):
            pass

    task = asyncio.create_task(consume())
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    record = _only(diagnostics)
    assert record["outcome"] == diag.OUTCOME_CANCELLED
    assert record["request_id"] == REQUEST_ID


async def test_exactly_one_diagnostic_per_stream(diagnostics):
    async def upstream():
        yield ContentDelta("a")
        raise RuntimeError("boom")

    await _drain(upstream)

    assert len(diagnostics.records) == 1


async def test_closing_the_generator_early_emits_exactly_one_record(diagnostics):
    """A client that walks away must not produce a second record."""
    from app.services.chat_service import stream_chat_sse

    async def upstream():
        yield ContentDelta("x")
        await asyncio.sleep(3600)

    generator = stream_chat_sse(
        _Request(),
        user_id="diagnostics-test",
        model="kllm-cloud:qwen3.8-27b",
        messages=[{"role": "user", "content": "hi"}],
        max_tokens=8,
        temperature=None,
        stream_factory=upstream,
        request_id=REQUEST_ID,
    )

    assert await generator.__anext__() is not None
    await generator.aclose()

    assert len(diagnostics.records) == 1


async def test_usage_instrumentation_is_unaffected(diagnostics):
    """The usage snapshot still records the turn exactly as before."""
    from app.services.chat_service import stream_chat_sse
    from app.services.usage_recorder import StreamUsageSnapshot

    snapshot = StreamUsageSnapshot(
        request_id=REQUEST_ID,
        user_id="00000000-0000-0000-0000-000000000000",
        provider="kllm-cloud",
        model="kllm-cloud:qwen3.8-27b",
        feature="chat",
    )

    async def upstream():
        yield ContentDelta("hi")
        yield StreamMeta("done", {"finish_reason": "stop"})

    async for _event in stream_chat_sse(
        _Request(),
        user_id="diagnostics-test",
        model="kllm-cloud:qwen3.8-27b",
        messages=[{"role": "user", "content": "hi"}],
        max_tokens=8,
        temperature=None,
        stream_factory=upstream,
        usage=snapshot,
        request_id=REQUEST_ID,
    ):
        pass

    assert snapshot.completed is True
    assert snapshot.chars_emitted == 2
    assert snapshot.finish_reason == "stop"
    assert _only(diagnostics)["request_id"] == REQUEST_ID


# --- privacy ------------------------------------------------------------------


def test_record_keeps_only_allow_listed_metadata():
    record = diag.build_record(
        diag.EVENT_CHAT_STREAM_END,
        {
            "outcome": diag.OUTCOME_COMPLETED,
            "chars_emitted": 12,
            "prompt": "secret user text",
            "content": {"nested": "value"},
            "messages": ["secret"],
        },
    )

    assert record["outcome"] == diag.OUTCOME_COMPLETED
    assert record["chars_emitted"] == 12
    assert "prompt" not in record
    assert "content" not in record
    assert "messages" not in record
    assert set(record) <= diag.ALLOWED_FIELDS | {"event"}


def test_record_rejects_a_request_id_that_is_not_an_opaque_hex_id():
    record = diag.build_record(
        diag.EVENT_CHAT_STREAM_END,
        {"request_id": "user supplied text", "outcome": diag.OUTCOME_ERROR},
    )

    assert "request_id" not in record
    assert record["outcome"] == diag.OUTCOME_ERROR


def test_record_rejects_an_unknown_outcome():
    record = diag.build_record(
        diag.EVENT_CHAT_STREAM_END, {"outcome": "something-else"}
    )

    assert "outcome" not in record


def test_record_rejects_an_identifier_that_is_not_an_identifier():
    """A model key or error code cannot smuggle content through the filter."""
    record = diag.build_record(
        diag.EVENT_CHAT_STREAM_END,
        {
            "model": "some model with free text in it",
            "error_code": "timeout while serving",
        },
    )

    assert "model" not in record
    assert "error_code" not in record


def test_record_keeps_a_legitimate_model_key():
    record = diag.build_record(
        diag.EVENT_CHAT_STREAM_END, {"model": "kllm-cloud:qwen3.8-27b"}
    )

    assert record["model"] == "kllm-cloud:qwen3.8-27b"


def test_emit_never_raises_on_an_unserializable_payload(diagnostics):
    class _Unserializable:
        def __str__(self) -> str:
            return "unserializable"

    diag.emit(
        diag.EVENT_CHAT_STREAM_END,
        {"outcome": diag.OUTCOME_COMPLETED, "total_ms": _Unserializable()},
    )

    assert len(diagnostics.records) == 1
    assert diagnostics.records[0]["outcome"] == diag.OUTCOME_COMPLETED


def test_unknown_events_are_not_emitted(diagnostics):
    diag.emit("not_a_known_event", {"outcome": diag.OUTCOME_COMPLETED})

    assert diagnostics.records == []


def test_every_outcome_is_a_known_classification():
    assert diag.STREAM_OUTCOMES == {
        "completed",
        "upstream_eof_no_terminal",
        "timeout_prefill",
        "timeout_idle",
        "timeout_total",
        "error",
        "client_disconnect",
        "cancelled",
    }


# --- upstream (kLLM Cloud) diagnostics -----------------------------------------


@pytest.fixture
def cloud_env(monkeypatch):
    monkeypatch.setattr(
        config_module.settings, "KLLM_CLOUD_ENABLED", True, raising=False
    )
    monkeypatch.setattr(
        config_module.settings,
        "KLLM_CLOUD_BASE_URL",
        "https://relay.example.com",
        raising=False,
    )
    monkeypatch.setattr(
        config_module.settings, "KLLM_CLOUD_API_KEY", SECRET, raising=False
    )
    monkeypatch.setattr(
        config_module.settings, "KLLM_CLOUD_ALLOW_HTTP", False, raising=False
    )
    monkeypatch.setattr(
        config_module.settings, "KLLM_CLOUD_DIAGNOSTICS", True, raising=False
    )
    monkeypatch.setattr(
        config_module.settings, "KLLM_CLOUD_QUEUE_TIMEOUT_S", 5.0, raising=False
    )


def _install_transport(monkeypatch, handler) -> None:
    transport = httpx.MockTransport(handler)

    def factory(self, *, read_timeout: float) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=transport, follow_redirects=False)

    monkeypatch.setattr(KllmCloudClient, "_client", factory)


def _upstream_record(diagnostics) -> dict:
    upstream = [r for r in diagnostics.records if r["event"] == diag.EVENT_CHAT_UPSTREAM_END]
    assert len(upstream) == 1, diagnostics.records
    return upstream[0]


async def test_upstream_diagnostic_reports_a_clean_eof(
    cloud_env, monkeypatch, diagnostics
):
    frames = [
        json.dumps({"choices": [{"delta": {"content": "Hel"}}]}),
        json.dumps({"choices": [{"delta": {"content": "lo"}}]}),
    ]
    body = "".join("data: " + frame + "\n\n" for frame in frames).encode()

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, content=body, headers={"content-type": "text/event-stream"}
        )

    _install_transport(monkeypatch, handler)

    items = [
        item
        async for item in client_module.kllm_cloud_client.stream(
            "qwen3.8-27b",
            [{"role": "user", "content": "hi"}],
            request_id=REQUEST_ID,
        )
    ]

    assert [str(item) for item in items if isinstance(item, ContentDelta)] == [
        "Hel",
        "lo",
    ]
    record = _upstream_record(diagnostics)
    assert record["upstream_status"] == 200
    assert record["upstream_terminal"] is False
    assert record["upstream_clean_eof"] is True
    assert record["upstream_last_frame"] == "delta"
    assert record["upstream_frames"] == 2
    assert record["upstream_ms"] >= 0
    # No failure: the field carries no value at all rather than a message.
    assert "upstream_error_class" not in record
    assert record["request_id"] == REQUEST_ID
    assert SECRET not in json.dumps(record)


async def test_upstream_diagnostic_reports_a_terminal_stream(
    cloud_env, monkeypatch, diagnostics
):
    frames = [
        json.dumps({"choices": [{"delta": {"content": "Hi"}}]}),
        json.dumps({"choices": [{"delta": {}, "finish_reason": "stop"}]}),
        "[DONE]",
    ]
    body = "".join("data: " + frame + "\n\n" for frame in frames).encode()

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, content=body, headers={"content-type": "text/event-stream"}
        )

    _install_transport(monkeypatch, handler)

    async for _item in client_module.kllm_cloud_client.stream(
        "qwen3.8-27b", [{"role": "user", "content": "hi"}], request_id=REQUEST_ID
    ):
        pass

    record = _upstream_record(diagnostics)
    assert record["upstream_terminal"] is True
    assert record["upstream_clean_eof"] is False
    assert record["upstream_last_frame"] == "end"


async def test_upstream_diagnostic_reports_a_transport_failure(
    cloud_env, monkeypatch, diagnostics
):
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadError("connection reset", request=request)

    _install_transport(monkeypatch, handler)

    with pytest.raises(KllmCloudUnavailableError):
        async for _item in client_module.kllm_cloud_client.stream(
            "qwen3.8-27b",
            [{"role": "user", "content": "hi"}],
            request_id=REQUEST_ID,
        ):
            pass

    record = _upstream_record(diagnostics)
    assert record["upstream_error_class"] == "ReadError"
    assert record["upstream_terminal"] is False
    # Never the message: it can carry provider detail.
    assert "connection reset" not in json.dumps(record)
