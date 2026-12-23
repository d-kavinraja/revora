"""Regression tests verifying ApiKey.last_used_at is persisted on completions."""

import logging
import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import StaticPool

import app.ai.llm as llm_mod
import app.services.retry_failover as retry_failover_mod
from app.core.security import encryption_service
from app.db.base import Base
from app.models.api_key import ApiKey
from app.models.user import User


def _fake_completion_response(text: str = "ok"):
    return SimpleNamespace(
        choices=[
            SimpleNamespace(
                message=SimpleNamespace(content=text), finish_reason="stop"
            )
        ],
        usage=SimpleNamespace(prompt_tokens=10, completion_tokens=5),
    )


async def _seed_user_and_key(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    provider: str = "openai",
    label: str = "primary",
    base_url: str | None = None,
    endpoint_kind: str = "standard",
) -> tuple[uuid.UUID, uuid.UUID]:
    user_id = uuid.uuid4()
    key_id = uuid.uuid4()
    async with session_factory() as db:
        db.add(
            User(
                id=user_id,
                name="LastUsed Tester",
                email=f"lastused-{user_id.hex[:8]}@example.com",
                role="user",
                is_verified=True,
            )
        )
        db.add(
            ApiKey(
                id=key_id,
                user_id=user_id,
                provider=provider,
                label=label,
                encrypted_key=encryption_service.encrypt("sk-test-secret"),
                endpoint_kind=endpoint_kind,
                base_url=base_url,
                is_valid=True,
                is_enabled=True,
            )
        )
        await db.commit()
    return user_id, key_id


@pytest.fixture
async def isolated_session_factory(monkeypatch):
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    factory = async_sessionmaker(
        bind=engine,
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
    )
    monkeypatch.setattr(llm_mod, "AsyncSessionLocal", factory)
    monkeypatch.setattr(retry_failover_mod, "AsyncSessionLocal", factory)
    try:
        yield factory
    finally:
        await engine.dispose()


async def test_get_completion_updates_last_used_at_by_key_id(
    isolated_session_factory, monkeypatch
):
    user_id, key_id = await _seed_user_and_key(isolated_session_factory)

    async def _fake_acompletion(**_kwargs):
        return _fake_completion_response()

    monkeypatch.setattr(llm_mod, "acompletion", _fake_acompletion)

    text, inp, out, reason = await llm_mod.llm_service.get_completion(
        user_id=user_id,
        provider="openai",
        messages=[{"role": "user", "content": "hi"}],
        model="gpt-4o",
        api_key_id=str(key_id),
    )

    assert (text, inp, out, reason) == ("ok", 10, 5, "stop")
    async with isolated_session_factory() as db:
        refreshed = await db.get(ApiKey, key_id)
        assert refreshed is not None
        assert refreshed.last_used_at is not None


async def test_get_completion_updates_last_used_at_by_provider(
    isolated_session_factory, monkeypatch
):
    user_id, key_id = await _seed_user_and_key(
        isolated_session_factory, provider="anthropic"
    )

    async def _fake_acompletion(**_kwargs):
        return _fake_completion_response()

    monkeypatch.setattr(llm_mod, "acompletion", _fake_acompletion)

    text, *_ = await llm_mod.llm_service.get_completion(
        user_id=user_id,
        provider="anthropic",
        messages=[{"role": "user", "content": "hi"}],
        model="claude-3-5-sonnet-20241022",
    )

    assert text == "ok"
    async with isolated_session_factory() as db:
        refreshed = await db.get(ApiKey, key_id)
        assert refreshed is not None
        assert refreshed.last_used_at is not None


async def test_get_completion_updates_last_used_at_for_openai_compatible(
    isolated_session_factory, monkeypatch
):
    user_id, key_id = await _seed_user_and_key(
        isolated_session_factory,
        provider="openai_compatible",
        endpoint_kind="openai_compatible",
        base_url="https://endpoint.example.com/v1",
    )

    async def _fake_acompletion(**_kwargs):
        return _fake_completion_response()

    monkeypatch.setattr(llm_mod, "acompletion", _fake_acompletion)

    text, *_ = await llm_mod.llm_service.get_completion(
        user_id=user_id,
        provider="openai_compatible",
        messages=[{"role": "user", "content": "hi"}],
        model="custom-model",
        api_key_id=str(key_id),
    )

    assert text == "ok"
    async with isolated_session_factory() as db:
        refreshed = await db.get(ApiKey, key_id)
        assert refreshed is not None
        assert refreshed.last_used_at is not None


async def test_failed_get_completion_does_not_update_last_used_at(
    isolated_session_factory, monkeypatch
):
    user_id, key_id = await _seed_user_and_key(isolated_session_factory)

    async def _failing_acompletion(**_kwargs):
        raise RuntimeError("401 unauthorized")

    monkeypatch.setattr(llm_mod, "acompletion", _failing_acompletion)

    with pytest.raises(RuntimeError, match="Invalid API key"):
        await llm_mod.llm_service.get_completion(
            user_id=user_id,
            provider="openai",
            messages=[{"role": "user", "content": "hi"}],
            model="gpt-4o",
            api_key_id=str(key_id),
        )

    async with isolated_session_factory() as db:
        refreshed = await db.get(ApiKey, key_id)
        assert refreshed is not None
        assert refreshed.last_used_at is None


async def test_retry_failover_execute_persists_last_used_at(
    isolated_session_factory, monkeypatch
):
    user_id, key_id = await _seed_user_and_key(isolated_session_factory)

    async def _stub_completion(*_args, **_kwargs):
        return "done", 12, 6, "stop"

    monkeypatch.setattr(
        retry_failover_mod.retry_failover.llm_service,
        "get_completion",
        _stub_completion,
    )

    result = await retry_failover_mod.retry_failover.execute(
        user_id=user_id,
        provider="openai",
        model="gpt-4o",
        messages=[{"role": "user", "content": "hi"}],
        api_key_id=str(key_id),
    )

    assert result.content == "done"
    async with isolated_session_factory() as db:
        refreshed = await db.get(ApiKey, key_id)
        assert refreshed is not None
        assert refreshed.last_used_at is not None


async def test_retry_failover_logs_warning_when_mark_last_used_fails(
    isolated_session_factory, monkeypatch, caplog
):
    user_id, key_id = await _seed_user_and_key(isolated_session_factory)

    async def _stub_completion(*_args, **_kwargs):
        return "done", 12, 6, "stop"

    async def _failing_mark_last_used(_db, _key_id):
        raise RuntimeError("db unavailable")

    monkeypatch.setattr(
        retry_failover_mod.retry_failover.llm_service,
        "get_completion",
        _stub_completion,
    )
    monkeypatch.setattr(
        retry_failover_mod.api_key_service,
        "mark_last_used",
        _failing_mark_last_used,
    )

    with caplog.at_level(logging.WARNING, logger="app.services.retry_failover"):
        result = await retry_failover_mod.retry_failover.execute(
            user_id=user_id,
            provider="openai",
            model="gpt-4o",
            messages=[{"role": "user", "content": "hi"}],
            api_key_id=str(key_id),
        )

    assert result.content == "done"
    warnings = [
        rec.message
        for rec in caplog.records
        if "Failed to update last_used_at" in rec.message
    ]
    assert warnings
    # The failure is reported by class only: neither the key identifier nor
    # the exception text may reach the logs.
    for message in warnings:
        assert "RuntimeError" in message
        assert str(key_id) not in message
        assert "db unavailable" not in message
