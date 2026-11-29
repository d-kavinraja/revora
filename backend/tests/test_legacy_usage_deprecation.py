"""Phase 5: reversible legacy llm_token_usage write deprecation.

The tests use the isolated in-memory SQLite fixture only. They prove the
switch contract and overlapping-field parity; they do not claim production
data parity, which needs a real deployment database and is intentionally out
of scope for this phase.
"""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from app.core import config as config_module
from app.core.config import Settings
from app.models.observability import LLMRequestLog
from app.models.token_usage import LlmTokenUsage
from app.models.user import User
from app.services import usage_recorder as recorder_module
from app.services.analytics_shared import SURFACE_REVIEW, USAGE_SOURCE_PROVIDER
from app.services.platform_settings import platform_settings_service
from app.services.token_manager import token_manager
from app.services.usage_recorder import (
    EVIDENCE_PROVIDER,
    UsageRecord,
    UsageRecorder,
    record_if_enabled,
)


def _set_legacy_writes(monkeypatch, enabled: bool) -> None:
    monkeypatch.setattr(
        config_module.settings,
        "LEGACY_USAGE_WRITES_ENABLED",
        enabled,
        raising=False,
    )


async def _add_user(test_db) -> User:
    user = User(
        id=uuid.uuid4(),
        name="Legacy Switch Test",
        email=f"{uuid.uuid4().hex}@example.test",
        role="user",
        is_verified=True,
    )
    test_db.add(user)
    await test_db.commit()
    return user


def _recorder_on(test_db) -> UsageRecorder:
    @asynccontextmanager
    async def _session():
        yield test_db

    return UsageRecorder(session_factory=_session)


async def _legacy_rows(test_db) -> list[LlmTokenUsage]:
    result = await test_db.execute(select(LlmTokenUsage))
    return list(result.scalars().all())


async def _new_rows(test_db) -> list[LLMRequestLog]:
    result = await test_db.execute(select(LLMRequestLog))
    return list(result.scalars().all())


def _legacy_args(user_id: uuid.UUID, **overrides):
    values = {
        "user_id": user_id,
        "provider": "openai",
        "model": "gpt-4o",
        "input_tokens": 100,
        "output_tokens": 50,
        "input_cost_usd": 0.00025,
        "output_cost_usd": 0.0005,
        "feature": "code_review",
        "latency_ms": 250.0,
        "request_id": "legacy-req-1",
        "is_fallback": False,
        "cached": False,
    }
    values.update(overrides)
    return values


def test_legacy_write_switch_defaults_to_enabled() -> None:
    """Default True keeps existing deployments on the current dual-write path."""
    assert Settings.model_fields["LEGACY_USAGE_WRITES_ENABLED"].default is True


async def test_legacy_writes_enabled_still_writes(test_db, monkeypatch):
    _set_legacy_writes(monkeypatch, True)
    user = await _add_user(test_db)

    record = await token_manager.record_usage(test_db, **_legacy_args(user.id))

    assert record is not None
    assert (record.total_tokens, record.total_cost_usd) == (150, 0.00075)
    rows = await _legacy_rows(test_db)
    assert len(rows) == 1
    assert rows[0].request_id == "legacy-req-1"


async def test_legacy_writes_disabled_writes_nothing(test_db, monkeypatch):
    _set_legacy_writes(monkeypatch, False)
    user = await _add_user(test_db)

    record = await token_manager.record_usage(test_db, **_legacy_args(user.id))

    assert record is None
    assert await _legacy_rows(test_db) == []
    # The supplied session is still usable: the switch returns before any
    # add/commit and never breaks the caller.
    assert (await test_db.execute(select(User.id))).scalars().all() == [user.id]


async def test_new_recording_is_independent_of_legacy_switch(test_db, monkeypatch):
    _set_legacy_writes(monkeypatch, False)
    user = await _add_user(test_db)

    async def _enabled(*_args, **_kwargs):
        return True

    monkeypatch.setattr(
        platform_settings_service, "is_usage_analytics_enabled", _enabled
    )
    recorder = _recorder_on(test_db)
    monkeypatch.setattr(recorder_module, "usage_recorder", recorder)

    written = await record_if_enabled(
        UsageRecord(
            request_id="new-req-1",
            user_id=user.id,
            provider="openai",
            model="gpt-4o",
            feature="code_review",
            surface=SURFACE_REVIEW,
            evidence=EVIDENCE_PROVIDER,
            input_tokens=100,
            output_tokens=50,
            latency_ms=250.0,
        )
    )

    assert written is True
    assert await _legacy_rows(test_db) == []
    rows = await _new_rows(test_db)
    assert len(rows) == 1
    assert rows[0].request_id == "new-req-1"
    assert rows[0].usage_source == USAGE_SOURCE_PROVIDER


async def test_history_and_legacy_readers_survive_switch_off(test_db, monkeypatch):
    user = await _add_user(test_db)
    historical = LlmTokenUsage(
        user_id=user.id,
        provider="openai",
        model="gpt-4o",
        input_tokens=100,
        output_tokens=50,
        total_tokens=150,
        input_cost_usd=0.00025,
        output_cost_usd=0.0005,
        total_cost_usd=0.00075,
        feature="code_review",
        latency_ms=250.0,
        is_fallback=False,
        cached=False,
        created_at=datetime.now(UTC) - timedelta(days=1),
    )
    test_db.add(historical)
    await test_db.commit()
    before = (
        historical.id,
        historical.total_tokens,
        historical.total_cost_usd,
        historical.created_at,
    )

    _set_legacy_writes(monkeypatch, False)
    skipped = await token_manager.record_usage(
        test_db, **_legacy_args(user.id, request_id="legacy-req-2")
    )

    assert skipped is None
    rows = await token_manager.get_usage_by_user(test_db, user.id)
    assert len(rows) == 1
    assert (
        rows[0].id,
        rows[0].total_tokens,
        rows[0].total_cost_usd,
        rows[0].created_at,
    ) == before
    breakdown = await token_manager.get_cost_breakdown(test_db, user.id)
    assert breakdown["total_tokens"] == 150
    assert breakdown["total_cost_usd"] == 0.00075
    assert breakdown["by_provider"] == {"openai": 0.00075}


async def test_overlapping_fields_match_for_the_same_activity(test_db, monkeypatch):
    _set_legacy_writes(monkeypatch, True)
    user = await _add_user(test_db)

    legacy = await token_manager.record_usage(
        test_db, **_legacy_args(user.id, request_id="parity-req-1")
    )
    assert legacy is not None
    recorder = _recorder_on(test_db)
    assert await recorder.record(
        UsageRecord(
            request_id="parity-req-1",
            user_id=user.id,
            provider="openai",
            model="gpt-4o",
            feature="code_review",
            surface=SURFACE_REVIEW,
            evidence=EVIDENCE_PROVIDER,
            input_tokens=100,
            output_tokens=50,
            latency_ms=250.0,
        )
    ) is True

    new = (await _new_rows(test_db))[0]
    assert (new.provider, new.model, new.feature) == (
        legacy.provider,
        legacy.model,
        legacy.feature,
    )
    assert (new.input_tokens, new.output_tokens) == (
        legacy.input_tokens,
        legacy.output_tokens,
    )
    assert new.latency_ms == legacy.latency_ms
    assert new.was_fallback is legacy.is_fallback
    assert new.cost_usd == legacy.total_cost_usd
    assert new.surface == SURFACE_REVIEW
    assert new.usage_source == USAGE_SOURCE_PROVIDER
