"""Usage recorder: isolation, idempotency, classification, never-fail."""

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

import app.db.session  # noqa: F401 - registers the JSONB type before create_all
from app.ai.kllm_client import StreamMeta
from app.db.base import Base
from app.models.observability import LLMRequestLog
from app.services import usage_recorder as recorder_module
from app.services.analytics_shared import (
    SURFACE_CHAT,
    USAGE_SOURCE_ESTIMATED,
    USAGE_SOURCE_MISSING,
    USAGE_SOURCE_PROVIDER,
    USAGE_SOURCE_UNKNOWN,
)
from app.services.cost_estimator import cost_estimator
from app.services.usage_recorder import (
    EVIDENCE_ABSENT,
    EVIDENCE_ESTIMATED,
    EVIDENCE_PROVIDER,
    EVIDENCE_UNKNOWN,
    STATUS_ERROR,
    STATUS_SUCCESS,
    StreamUsageSnapshot,
    UsageRecord,
    UsageRecorder,
    classify_usage_source,
)


@pytest.fixture
async def sessionmaker():
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(
        engine, class_=AsyncSession, expire_on_commit=False, autoflush=False
    )
    try:
        yield factory
    finally:
        await engine.dispose()


@pytest.fixture
def recorder(sessionmaker):
    return UsageRecorder(session_factory=sessionmaker)


def make_record(**overrides) -> UsageRecord:
    values = {
        "request_id": uuid.uuid4().hex,
        "user_id": uuid.uuid4(),
        "provider": "openai",
        "model": "gpt-4o",
        "feature": "chat",
        "surface": SURFACE_CHAT,
        "evidence": EVIDENCE_PROVIDER,
        "input_tokens": 100,
        "output_tokens": 50,
        "latency_ms": 250.0,
    }
    values.update(overrides)
    return UsageRecord(**values)


async def fetch_all(factory) -> list[LLMRequestLog]:
    async with factory() as session:
        result = await session.execute(select(LLMRequestLog))
        return list(result.scalars().all())


class FakeRequest:
    def __init__(self, disconnected: bool = False) -> None:
        self._disconnected = disconnected

    async def is_disconnected(self) -> bool:
        return self._disconnected


async def drain(generator) -> list[str]:
    return [chunk async for chunk in generator]


# --- recorder: persistence and isolation ----------------------------------


async def test_records_row_through_its_own_session(recorder, sessionmaker):
    record = make_record()
    assert await recorder.record(record) is True
    rows = await fetch_all(sessionmaker)
    assert len(rows) == 1
    row = rows[0]
    assert row.request_id == record.request_id
    assert row.user_id == record.user_id
    assert row.provider == "openai"
    assert row.model == "gpt-4o"
    assert row.status == STATUS_SUCCESS
    assert row.surface == SURFACE_CHAT


async def test_session_failure_never_raises():
    class Exploding:
        def __call__(self):
            raise RuntimeError("database is down")

    recorder = UsageRecorder(session_factory=Exploding())
    assert await recorder.record(make_record()) is False


async def test_commit_failure_is_swallowed(sessionmaker):
    class FailingSession:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        def add(self, _row):
            pass

        async def commit(self):
            raise RuntimeError("commit exploded")

        async def rollback(self):
            pass

    recorder = UsageRecorder(session_factory=lambda: FailingSession())
    assert await recorder.record(make_record()) is False


async def test_duplicate_request_id_writes_one_row(recorder, sessionmaker):
    record = make_record()
    assert await recorder.record(record) is True
    assert await recorder.record(record) is False
    async with sessionmaker() as session:
        count = await session.scalar(select(func.count()).select_from(LLMRequestLog))
    assert count == 1


async def test_invalid_user_id_writes_nothing(recorder, sessionmaker):
    assert await recorder.record(make_record(user_id="not-a-uuid")) is False
    assert await fetch_all(sessionmaker) == []


# --- recorder: cost and timestamps ----------------------------------------


async def test_cost_is_computed_once_from_the_estimate(recorder, sessionmaker):
    recorder_row = make_record(
        provider="anthropic", input_tokens=1000, output_tokens=500
    )
    await recorder.record(recorder_row)
    row = (await fetch_all(sessionmaker))[0]
    expected = cost_estimator.estimate("anthropic", 1000, 500)
    assert row.cost_usd == expected
    # The same inputs from any path land on the same number.
    assert row.cost_usd == pytest.approx(
        cost_estimator.estimate("anthropic", 1000, 0)
        + cost_estimator.estimate("anthropic", 0, 500)
    )


async def test_started_at_defaults_to_server_utc(recorder, sessionmaker):
    before = datetime.now(UTC)
    await recorder.record(make_record(started_at=None))
    row = (await fetch_all(sessionmaker))[0]
    after = datetime.now(UTC)
    stored = row.started_at
    assert stored is not None
    if stored.tzinfo is None:  # SQLite drops the offset; Postgres keeps it.
        stored = stored.replace(tzinfo=UTC)
    assert before - timedelta(seconds=1) <= stored <= after + timedelta(seconds=1)


async def test_naive_started_at_is_treated_as_utc(recorder, sessionmaker):
    naive = datetime(2026, 1, 2, 3, 4, 5)
    await recorder.record(make_record(started_at=naive))
    row = (await fetch_all(sessionmaker))[0]
    assert row.started_at.replace(tzinfo=None) == naive


# --- recorder: classification ---------------------------------------------


@pytest.mark.parametrize(
    ("evidence", "tokens", "expected"),
    [
        (EVIDENCE_PROVIDER, (1, 0), USAGE_SOURCE_PROVIDER),
        (EVIDENCE_ESTIMATED, (0, 7), USAGE_SOURCE_ESTIMATED),
        (EVIDENCE_ABSENT, (0, 0), USAGE_SOURCE_MISSING),
        (EVIDENCE_UNKNOWN, (9, 9), USAGE_SOURCE_UNKNOWN),
        # A claim of measurement with no figures is an absence, not a
        # measurement.
        (EVIDENCE_PROVIDER, (0, 0), USAGE_SOURCE_MISSING),
        (None, (0, 0), USAGE_SOURCE_UNKNOWN),
    ],
)
def test_classification_table(evidence, tokens, expected):
    assert (
        classify_usage_source(
            evidence, input_tokens=tokens[0], output_tokens=tokens[1]
        )
        == expected
    )


@pytest.mark.parametrize(
    ("evidence", "tokens", "expected"),
    [
        (EVIDENCE_PROVIDER, (12, 34), USAGE_SOURCE_PROVIDER),
        (EVIDENCE_ESTIMATED, (12, 34), USAGE_SOURCE_ESTIMATED),
        (EVIDENCE_ABSENT, (0, 0), USAGE_SOURCE_MISSING),
        (EVIDENCE_UNKNOWN, (12, 34), USAGE_SOURCE_UNKNOWN),
    ],
)
async def test_usage_source_is_persisted(
    recorder, sessionmaker, evidence, tokens, expected
):
    await recorder.record(
        make_record(evidence=evidence, input_tokens=tokens[0], output_tokens=tokens[1])
    )
    row = (await fetch_all(sessionmaker))[0]
    assert row.usage_source == expected


async def test_surface_cannot_be_injected_by_a_client_value(recorder, sessionmaker):
    await recorder.record(make_record(surface="definitely-not-a-surface"))
    row = (await fetch_all(sessionmaker))[0]
    assert row.surface is None


# --- recorder: platform switch --------------------------------------------


async def test_record_if_enabled_respects_the_platform_switch(
    monkeypatch, recorder, sessionmaker
):
    monkeypatch.setattr(recorder_module, "usage_recorder", recorder)
    from app.services.platform_settings import platform_settings_service

    async def disabled(*args, **kwargs):
        return False

    async def enabled(*args, **kwargs):
        return True

    monkeypatch.setattr(
        platform_settings_service, "is_usage_analytics_enabled", disabled
    )
    assert await recorder_module.record_if_enabled(make_record()) is False
    assert await fetch_all(sessionmaker) == []

    monkeypatch.setattr(
        platform_settings_service, "is_usage_analytics_enabled", enabled
    )
    assert await recorder_module.record_if_enabled(make_record()) is True
    assert len(await fetch_all(sessionmaker)) == 1


async def test_record_if_enabled_survives_a_broken_switch(monkeypatch, recorder):
    monkeypatch.setattr(recorder_module, "usage_recorder", recorder)
    from app.services.platform_settings import platform_settings_service

    async def explode(*args, **kwargs):
        raise RuntimeError("settings unavailable")

    monkeypatch.setattr(
        platform_settings_service, "is_usage_analytics_enabled", explode
    )
    assert await recorder_module.record_if_enabled(make_record()) is False


# --- streaming snapshot ---------------------------------------------------


def make_snapshot(**overrides) -> StreamUsageSnapshot:
    values = {
        "request_id": uuid.uuid4().hex,
        "user_id": uuid.uuid4(),
        "provider": "kllm-cloud",
        "model": "kllm-cloud:test",
        "feature": "chat",
        "surface": SURFACE_CHAT,
    }
    values.update(overrides)
    return StreamUsageSnapshot(**values)


def test_snapshot_usage_frame_is_provider_reported():
    snap = make_snapshot()
    snap.note_usage({"prompt_tokens": 11, "completion_tokens": 22})
    snap.mark_completed("stop")
    record = snap.to_record(latency_ms=10)
    assert record.evidence == EVIDENCE_PROVIDER
    assert (record.input_tokens, record.output_tokens) == (11, 22)
    assert record.status == STATUS_SUCCESS


def test_snapshot_cancelled_is_not_a_success():
    snap = make_snapshot()
    snap.note_delta("partial")
    snap.mark_cancelled()
    record = snap.to_record(latency_ms=10)
    assert record.status == STATUS_ERROR
    assert record.error_type == "cancelled"
    assert record.evidence == EVIDENCE_UNKNOWN


def test_snapshot_missing_terminal_event_is_interrupted():
    snap = make_snapshot()
    snap.note_delta("some text")
    record = snap.to_record(latency_ms=10)
    assert record.status == STATUS_ERROR
    assert record.error_type == "interrupted"


def test_snapshot_completed_without_usage_is_unknown():
    snap = make_snapshot()
    snap.note_delta("hello")
    snap.mark_completed("stop")
    assert snap.to_record().evidence == EVIDENCE_UNKNOWN


def test_snapshot_completed_and_empty_is_missing():
    snap = make_snapshot()
    snap.mark_completed("stop")
    assert snap.to_record().evidence == EVIDENCE_ABSENT


def test_snapshot_failure_carries_the_error_type():
    snap = make_snapshot()
    snap.mark_failed("KllmError")
    record = snap.to_record()
    assert record.status == STATUS_ERROR
    assert record.error_type == "KllmError"


# --- stream_chat_sse integration ------------------------------------------


async def test_stream_populates_snapshot_on_completion():
    from app.services.chat_service import stream_chat_sse

    async def factory():
        yield "Hello"
        yield " world"
        yield StreamMeta("usage", {"prompt_tokens": 5, "completion_tokens": 2})
        yield StreamMeta("done", {"finish_reason": "stop"})

    snap = make_snapshot()
    frames = await drain(
        stream_chat_sse(
            FakeRequest(),
            user_id="u1",
            model="kllm-cloud:test",
            messages=[{"role": "user", "content": "hi"}],
            max_tokens=16,
            temperature=None,
            stream_factory=factory,
            usage=snap,
        )
    )
    assert snap.completed is True
    assert snap.usage_seen is True
    assert (snap.input_tokens, snap.output_tokens) == (5, 2)
    assert snap.chars_emitted == len("Hello world")
    assert any('"type":"done"' in frame for frame in frames)


async def test_stream_usage_frame_is_still_forwarded_unchanged():
    from app.services.chat_service import stream_chat_sse

    async def factory():
        yield StreamMeta("usage", {"prompt_tokens": 7, "completion_tokens": 3})
        yield StreamMeta("done", {"finish_reason": "stop"})

    frames = await drain(
        stream_chat_sse(
            FakeRequest(),
            user_id="u1",
            model="m",
            messages=[{"role": "user", "content": "hi"}],
            max_tokens=8,
            temperature=None,
            stream_factory=factory,
        )
    )
    assert any(
        '"type":"usage"' in frame and '"prompt_tokens":7' in frame
        for frame in frames
    )


async def test_stream_marks_failure_without_recording_success():
    from app.services.chat_service import stream_chat_sse

    async def factory():
        raise RuntimeError("upstream exploded")
        yield ""  # pragma: no cover

    snap = make_snapshot()
    await drain(
        stream_chat_sse(
            FakeRequest(),
            user_id="u1",
            model="m",
            messages=[{"role": "user", "content": "hi"}],
            max_tokens=8,
            temperature=None,
            stream_factory=factory,
            usage=snap,
        )
    )
    assert snap.failed is True
    assert snap.completed is False
    assert snap.to_record().status == STATUS_ERROR


async def test_stream_cancellation_marks_cancelled():
    from app.services.chat_service import stream_chat_sse

    started = asyncio.Event()

    async def factory():
        yield "one"
        started.set()
        await asyncio.sleep(30)
        yield "never"  # pragma: no cover

    snap = make_snapshot()
    generator = stream_chat_sse(
        FakeRequest(),
        user_id="u1",
        model="m",
        messages=[{"role": "user", "content": "hi"}],
        max_tokens=8,
        temperature=None,
        stream_factory=factory,
        usage=snap,
    )
    task = asyncio.create_task(drain(generator))
    await asyncio.wait_for(started.wait(), timeout=5)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert snap.cancelled is True
    assert snap.to_record().error_type == "cancelled"


async def test_client_disconnect_does_not_mark_success():
    from app.services.chat_service import stream_chat_sse

    async def factory():
        yield "one"
        yield "two"

    snap = make_snapshot()
    await drain(
        stream_chat_sse(
            FakeRequest(disconnected=True),
            user_id="u1",
            model="m",
            messages=[{"role": "user", "content": "hi"}],
            max_tokens=8,
            temperature=None,
            stream_factory=factory,
            usage=snap,
        )
    )
    assert snap.completed is False
    assert snap.to_record().status == STATUS_ERROR


# --- lease lifecycle ------------------------------------------------------


async def test_lease_close_hook_runs_exactly_once():
    from app.api.v1.endpoints.chat_stream_response import LeaseStreamingResponse

    calls = {"n": 0}

    async def on_close() -> None:
        calls["n"] += 1

    async def body():
        yield "data: x\n\n"

    response = LeaseStreamingResponse(body(), on_close=on_close)
    await response.aclose_and_release()
    await response.aclose_and_release()
    assert calls["n"] == 1


async def test_stream_recorded_once_even_if_closed_twice(recorder, sessionmaker):
    from app.api.v1.endpoints.chat_stream_response import LeaseStreamingResponse

    snap = make_snapshot()
    snap.mark_completed("stop")
    snap.note_usage({"prompt_tokens": 3, "completion_tokens": 4})

    async def on_close() -> None:
        await recorder.record(snap.to_record())

    async def body():
        yield "data: x\n\n"

    response = LeaseStreamingResponse(body(), on_close=on_close)
    await response.aclose_and_release()
    await response.aclose_and_release()
    rows = await fetch_all(sessionmaker)
    assert len(rows) == 1
    assert rows[0].usage_source == USAGE_SOURCE_PROVIDER
