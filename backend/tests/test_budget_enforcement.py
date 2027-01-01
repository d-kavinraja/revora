"""Cost budgets stop provider calls and count what completed calls cost."""

import json
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.ai.llm as llm_mod
from app.ai.kllm_client import (
    CompletionResult,
    ContentDelta,
    StreamMeta,
    kllm_chat_client,
)
from app.ai.kllm_cloud_client import kllm_cloud_client
from app.api.v1.endpoints import persistent_chat
from app.core.config import settings
from app.core.security import encryption_service
from app.db.base import Base
from app.models.api_key import ApiKey
from app.models.token_usage import CostBudget
from app.models.user import User
from app.orchestrator.models import FallbackRoute
from app.orchestrator.orchestrator import LLMOrchestrator
from app.pipeline.orchestrator import ReviewPipeline
from app.prompt_engine.models import CompiledPrompt
from app.services import kllm_cloud_service
from app.services.chat_service import reset_chat_runtime_state
from app.services.cost_estimator import cost_estimator
from app.services.persistent_chat_service import acquire_claim, create_conversation
from app.services.platform_settings import platform_settings_service
from app.services.retry_failover import retry_failover

MESSAGES = [{"role": "user", "content": "hi"}]
# 1000 input + 1000 output tokens at the OpenAI rates in PROVIDER_COST_TABLE.
OPENAI_COST = 0.0125
# The same tokens at the kLLM Cloud rates set by the cloud_rates fixture.
CLOUD_COST = 3.0
CLOUD_KEY = kllm_cloud_service.cloud_key("qwen3.8-27b")


@pytest.fixture(autouse=True)
def _use_test_db(test_db, monkeypatch):
    @asynccontextmanager
    async def _cm():
        yield test_db

    monkeypatch.setattr(llm_mod, "AsyncSessionLocal", _cm)
    monkeypatch.setattr("app.api.v1.endpoints.chat.AsyncSessionLocal", _cm)
    monkeypatch.setattr(settings, "REDIS_URL", None, raising=False)
    reset_chat_runtime_state()
    yield
    reset_chat_runtime_state()


@pytest.fixture
def cloud_rates(monkeypatch):
    monkeypatch.setattr(settings, "KLLM_CLOUD_INPUT_COST_PER_1K", 1.0)
    monkeypatch.setattr(settings, "KLLM_CLOUD_OUTPUT_COST_PER_1K", 2.0)


@pytest.fixture
async def provider_calls(test_db, mock_user, monkeypatch):
    """Usable keys plus a fake LiteLLM; returns the models that were called."""
    for provider in ("openai", "anthropic"):
        test_db.add(
            ApiKey(
                user_id=mock_user.id,
                provider=provider,
                label=provider,
                encrypted_key=encryption_service.encrypt("sk-test"),
                endpoint_kind="standard",
                is_valid=True,
                is_enabled=True,
            )
        )
    await test_db.commit()
    calls: list[str] = []

    async def fake_acompletion(**kwargs):
        calls.append(kwargs["model"])
        return _response()

    monkeypatch.setattr(llm_mod, "acompletion", fake_acompletion)
    return calls


def _response(prompt_tokens=1000, completion_tokens=1000):
    return SimpleNamespace(
        choices=[
            SimpleNamespace(message=SimpleNamespace(content="ok"), finish_reason="stop")
        ],
        usage=SimpleNamespace(
            prompt_tokens=prompt_tokens, completion_tokens=completion_tokens
        ),
    )


async def _budget(db, user_id, *, spent=0.0, limit=1.0, **scope) -> CostBudget:
    budget = await cost_estimator.create_budget(
        db, user_id, {"budget_type": "monthly", "limit_usd": limit, **scope}
    )
    budget.spent_usd = spent
    await db.commit()
    return budget


async def _spent(db, budget) -> float:
    await db.refresh(budget)
    return budget.spent_usd


def _complete(user_id, provider="openai", feature=None, key=None):
    return llm_mod.llm_service.get_completion(
        user_id=user_id,
        provider=provider,
        messages=MESSAGES,
        model="gpt-4o" if provider == "openai" else "claude-3-5-sonnet-20241022",
        feature=feature,
        api_key_id=str(key.id) if key else None,
    )


async def _key(db, user_id, label, **fields) -> ApiKey:
    key = ApiKey(
        user_id=user_id,
        label=label,
        encrypted_key=encryption_service.encrypt(f"sk-{label}"),
        **{"provider": "openai", "is_valid": True, "is_enabled": True, **fields},
    )
    db.add(key)
    await db.commit()
    return key


# ── get_completion ──────────────────────────────────────────────


async def test_spent_budget_rejects_before_the_provider_call(
    test_db, mock_user, provider_calls
):
    budget = await _budget(test_db, mock_user.id, spent=1.0)

    with pytest.raises(llm_mod.BudgetExceededError) as caught:
        await _complete(mock_user.id)

    assert caught.value.reason_code == "budget_exceeded"
    assert provider_calls == []
    assert await _spent(test_db, budget) == 1.0


@pytest.mark.parametrize(
    "scope, provider, feature, blocked",
    [
        ({"provider": "openai"}, "openai", "chat", True),
        ({"provider": "openai"}, "anthropic", "chat", False),
        ({"feature": "code_review"}, "openai", "code_review", True),
        ({"feature": "code_review"}, "openai", "chat", False),
        ({"feature": "code_review"}, "openai", None, False),
        ({"provider": "openai", "feature": "chat"}, "openai", "chat", True),
        ({"provider": "openai", "feature": "chat"}, "anthropic", "chat", False),
        ({"provider": "openai", "feature": "chat"}, "openai", "code_review", False),
    ],
)
async def test_spent_budget_only_blocks_its_own_scope(
    test_db, mock_user, provider_calls, scope, provider, feature, blocked
):
    await _budget(test_db, mock_user.id, spent=1.0, **scope)

    if blocked:
        with pytest.raises(llm_mod.BudgetExceededError):
            await _complete(mock_user.id, provider, feature)
        assert provider_calls == []
    else:
        await _complete(mock_user.id, provider, feature)
        assert len(provider_calls) == 1


async def test_call_is_charged_to_exactly_the_matching_budgets(
    test_db, mock_user, provider_calls
):
    other_user = User(
        id=uuid.uuid4(), name="Other", email="other@example.com", role="user"
    )
    test_db.add(other_user)
    await test_db.commit()
    charged = [
        await _budget(test_db, mock_user.id),
        await _budget(test_db, mock_user.id, provider="openai"),
        await _budget(test_db, mock_user.id, feature="chat"),
        await _budget(test_db, mock_user.id, provider="openai", feature="chat"),
    ]
    paused = await _budget(test_db, mock_user.id)
    paused.is_active = False
    await test_db.commit()
    untouched = [
        paused,
        await _budget(test_db, mock_user.id, provider="anthropic"),
        await _budget(test_db, mock_user.id, feature="code_review"),
        await _budget(test_db, mock_user.id, provider="openai", feature="code_review"),
        await _budget(test_db, other_user.id),
    ]

    await _complete(mock_user.id, "openai", "chat")

    assert [await _spent(test_db, b) for b in charged] == [OPENAI_COST] * 4
    assert [await _spent(test_db, b) for b in untouched] == [0] * 5


async def test_calls_stop_once_recorded_spend_reaches_the_limit(
    test_db, mock_user, provider_calls
):
    budget = await _budget(test_db, mock_user.id, limit=2 * OPENAI_COST)

    await _complete(mock_user.id)
    await _complete(mock_user.id)
    with pytest.raises(llm_mod.BudgetExceededError):
        await _complete(mock_user.id)

    assert len(provider_calls) == 2
    assert await _spent(test_db, budget) == 2 * OPENAI_COST


async def test_failed_provider_call_is_not_charged(
    test_db, mock_user, provider_calls, monkeypatch
):
    budget = await _budget(test_db, mock_user.id)

    async def failing(**_kwargs):
        raise RuntimeError("401 unauthorized")

    monkeypatch.setattr(llm_mod, "acompletion", failing)
    with pytest.raises(RuntimeError, match="Invalid API key"):
        await _complete(mock_user.id)

    assert await _spent(test_db, budget) == 0


async def test_budget_database_errors_are_not_swallowed(
    test_db, mock_user, provider_calls, monkeypatch
):
    async def broken(*_args, **_kwargs):
        raise OperationalError("SELECT", {}, Exception("database is down"))

    with monkeypatch.context() as patched:
        patched.setattr(cost_estimator, "check_budget", broken)
        with pytest.raises(OperationalError):
            await _complete(mock_user.id)
    assert provider_calls == []

    monkeypatch.setattr(cost_estimator, "record_spend", broken)
    with pytest.raises(OperationalError):
        await _complete(mock_user.id)


# ── Budgets of one API key ──────────────────────────────────────


async def test_spent_key_budget_stops_that_key_and_no_other(
    test_db, mock_user, provider_calls
):
    sandbox = await _key(test_db, mock_user.id, "sandbox")
    production = await _key(test_db, mock_user.id, "production")
    spent = await _budget(test_db, mock_user.id, spent=1.0, api_key_id=sandbox.id)

    with pytest.raises(llm_mod.BudgetExceededError):
        await _complete(mock_user.id, key=sandbox)
    assert provider_calls == []

    await _complete(mock_user.id, key=production)
    assert len(provider_calls) == 1
    assert await _spent(test_db, spent) == 1.0


async def test_key_budget_of_one_feature_leaves_the_keys_other_calls_alone(
    test_db, mock_user, provider_calls
):
    sandbox = await _key(test_db, mock_user.id, "sandbox")
    await _budget(
        test_db,
        mock_user.id,
        spent=1.0,
        feature="code_review",
        api_key_id=sandbox.id,
    )

    with pytest.raises(llm_mod.BudgetExceededError):
        await _complete(mock_user.id, feature="code_review", key=sandbox)
    assert provider_calls == []

    await _complete(mock_user.id, feature="chat", key=sandbox)
    assert len(provider_calls) == 1


async def test_call_is_charged_to_the_budgets_of_the_key_that_served_it(
    test_db, mock_user, provider_calls
):
    sandbox = await _key(test_db, mock_user.id, "sandbox")
    production = await _key(test_db, mock_user.id, "production")
    charged = [
        await _budget(test_db, mock_user.id),
        await _budget(test_db, mock_user.id, api_key_id=production.id),
        await _budget(
            test_db, mock_user.id, provider="openai", api_key_id=production.id
        ),
    ]
    untouched = [
        await _budget(test_db, mock_user.id, api_key_id=sandbox.id),
        await _budget(
            test_db, mock_user.id, feature="code_review", api_key_id=production.id
        ),
    ]

    await _complete(mock_user.id, "openai", "chat", key=production)

    assert [await _spent(test_db, b) for b in charged] == [OPENAI_COST] * 3
    assert [await _spent(test_db, b) for b in untouched] == [0] * 2


async def test_call_that_names_no_key_counts_for_the_key_that_was_picked(
    test_db, mock_user, provider_calls
):
    """Without a key id the most recently used key of the provider serves the call."""
    picked = await _key(
        test_db, mock_user.id, "picked", last_used_at=datetime(2026, 12, 1, tzinfo=UTC)
    )
    budget = await _budget(
        test_db, mock_user.id, limit=OPENAI_COST, api_key_id=picked.id
    )

    await _complete(mock_user.id)
    assert await _spent(test_db, budget) == OPENAI_COST
    with pytest.raises(llm_mod.BudgetExceededError):
        await _complete(mock_user.id)

    assert len(provider_calls) == 1


async def test_key_budget_covers_an_openai_compatible_endpoint(
    test_db, mock_user, provider_calls
):
    endpoint = await _key(
        test_db,
        mock_user.id,
        "endpoint",
        provider="openai_compatible",
        endpoint_kind="openai_compatible",
        base_url="https://llm.example.com/v1",
    )
    budget = await _budget(
        test_db, mock_user.id, limit=0.004, api_key_id=endpoint.id
    )

    await _complete(mock_user.id, "openai_compatible")
    # 1000 input + 1000 output tokens at the default rates.
    assert await _spent(test_db, budget) == 0.004
    with pytest.raises(llm_mod.BudgetExceededError):
        await _complete(mock_user.id, "openai_compatible")


async def test_orchestrator_does_not_fall_back_from_a_spent_key(
    test_db, mock_user, provider_calls
):
    sandbox = await _key(test_db, mock_user.id, "sandbox")
    await _budget(test_db, mock_user.id, spent=1.0, api_key_id=sandbox.id)

    with pytest.raises(llm_mod.BudgetExceededError):
        await LLMOrchestrator().complete(
            _prompt(),
            str(mock_user.id),
            preferred_provider="openai",
            preferred_model="gpt-4o",
            api_key_id=str(sandbox.id),
            fallback_routes=[
                FallbackRoute(provider="anthropic", model="claude-3-5-sonnet-20241022")
            ],
            feature="code_review",
        )

    assert provider_calls == []


async def test_reserve_check_respects_the_key(test_db, mock_user):
    sandbox = await _key(test_db, mock_user.id, "sandbox")
    await _budget(test_db, mock_user.id, limit=1.0, api_key_id=sandbox.id)

    def fits(**scope):
        return cost_estimator.check_and_reserve_budget(
            test_db, mock_user.id, 2.0, provider="openai", **scope
        )

    assert not await fits(api_key_id=sandbox.id)
    assert await fits(api_key_id=uuid.uuid4())
    assert await fits()


async def test_budget_endpoint_takes_only_the_callers_own_key(
    client, test_db, mock_user
):
    url = "/api/v1/platform-usage/budgets"
    other = User(id=uuid.uuid4(), name="Other", email="other@example.com", role="user")
    test_db.add(other)
    own = await _key(test_db, mock_user.id, "own")
    foreign = await _key(test_db, other.id, "foreign")

    def create(key, **scope):
        return client.post(
            url,
            json={
                "budget_type": "monthly",
                "limit_usd": 20,
                "api_key_id": str(key),
                **scope,
            },
        )

    assert create(foreign.id).status_code == 404
    assert create(uuid.uuid4()).status_code == 404
    assert create(own.id, provider="anthropic").status_code == 400
    assert client.get(url).json() == []

    created = create(own.id, provider="openai")
    assert created.status_code == 201
    assert [b["api_key_id"] for b in client.get(url).json()] == [str(own.id)]


async def test_deleting_a_key_deletes_its_budgets_only(client, test_db, mock_user):
    """Left behind without its key, such a budget would cover nothing or everything."""
    key = await _key(test_db, mock_user.id, "old")
    await _budget(test_db, mock_user.id, api_key_id=key.id)
    account = await _budget(test_db, mock_user.id)

    assert client.delete(f"/api/v1/api-keys/{key.id}").status_code == 204

    left = client.get("/api/v1/platform-usage/budgets").json()
    assert [b["id"] for b in left] == [str(account.id)]


# ── record_spend ────────────────────────────────────────────────


async def test_record_spend_without_a_provider_skips_provider_budgets(
    test_db, mock_user
):
    unscoped = await _budget(test_db, mock_user.id)
    scoped = await _budget(test_db, mock_user.id, provider="openai")

    await cost_estimator.record_spend(test_db, mock_user.id, 0.5)

    assert await _spent(test_db, unscoped) == 0.5
    assert await _spent(test_db, scoped) == 0


async def test_new_period_unblocks_calls_and_restarts_only_matching_budgets(
    test_db, mock_user, provider_calls
):
    with patch("app.services.cost_estimator.datetime") as clock:
        clock.now.return_value = datetime(2028, 2, 29, 23, 59, tzinfo=UTC)
        openai = await _budget(test_db, mock_user.id, spent=1.0, provider="openai")
        anthropic = await _budget(test_db, mock_user.id, spent=1.0, provider="anthropic")
        with pytest.raises(llm_mod.BudgetExceededError):
            await _complete(mock_user.id)

        clock.now.return_value = datetime(2028, 3, 1, tzinfo=UTC)
        await _complete(mock_user.id)

    assert await _spent(test_db, openai) == OPENAI_COST
    assert await _spent(test_db, anthropic) == 1.0


# ── Review orchestrator ─────────────────────────────────────────


def _prompt() -> CompiledPrompt:
    system, user = "Review this diff. " * 20, "diff --git a/x b/x"
    return CompiledPrompt(
        system_prompt=system,
        user_prompt=user,
        total_tokens=len(system + user) // 4,
    )


async def test_orchestrator_neither_retries_nor_falls_back_when_over_budget(
    test_db, mock_user, provider_calls, monkeypatch
):
    await _budget(
        test_db, mock_user.id, spent=1.0, provider="openai", feature="code_review"
    )
    checks = []
    check_budget = cost_estimator.check_budget

    async def counting(*args, **kwargs):
        checks.append(kwargs)
        return await check_budget(*args, **kwargs)

    monkeypatch.setattr(cost_estimator, "check_budget", counting)

    with pytest.raises(llm_mod.BudgetExceededError):
        await LLMOrchestrator().complete(
            _prompt(),
            str(mock_user.id),
            preferred_provider="openai",
            preferred_model="gpt-4o",
            fallback_routes=[
                FallbackRoute(provider="anthropic", model="claude-3-5-sonnet-20241022")
            ],
            feature="code_review",
        )

    assert checks == [
        {"provider": "openai", "feature": "code_review", "api_key_id": None}
    ]
    assert provider_calls == []


async def test_orchestrator_does_not_replay_a_paid_call_when_recording_fails(
    mock_user, provider_calls, monkeypatch
):
    async def broken(*_args, **_kwargs):
        # "connection" is one of the orchestrator's transient-error markers.
        raise OperationalError("UPDATE", {}, Exception("connection lost"))

    monkeypatch.setattr(cost_estimator, "record_spend", broken)

    with pytest.raises(OperationalError):
        await LLMOrchestrator().complete(
            _prompt(),
            str(mock_user.id),
            preferred_provider="openai",
            preferred_model="gpt-4o",
            fallback_routes=[
                FallbackRoute(provider="anthropic", model="claude-3-5-sonnet-20241022")
            ],
        )

    assert len(provider_calls) == 1


async def test_unreported_usage_is_charged_at_the_logged_estimate(
    test_db, mock_user, provider_calls, monkeypatch
):
    budget = await _budget(test_db, mock_user.id)

    async def no_usage(**_kwargs):
        return _response(prompt_tokens=0, completion_tokens=0)

    monkeypatch.setattr(llm_mod, "acompletion", no_usage)
    result = await LLMOrchestrator().complete(
        _prompt(),
        str(mock_user.id),
        preferred_provider="openai",
        preferred_model="gpt-4o",
    )

    assert result.usage_reported is False
    assert result.estimated_cost_usd > 0
    assert await _spent(test_db, budget) == result.estimated_cost_usd


async def test_review_pipeline_labels_its_calls_code_review(monkeypatch):
    seen = {}

    async def fake_complete(**kwargs):
        seen.update(kwargs)
        return SimpleNamespace(provider="p", model="m", input_tokens=1, output_tokens=1)

    async def emit(*_args, **_kwargs):
        return None

    monkeypatch.setattr(
        "app.pipeline.orchestrator.llm_orchestrator.complete", fake_complete
    )
    await ReviewPipeline()._stage_llm(
        SimpleNamespace(emit=emit), _prompt(), str(uuid.uuid4()), "openai", "gpt-4o"
    )
    assert seen["feature"] == "code_review"


async def test_retry_failover_does_not_retry_an_exceeded_budget(
    test_db, mock_user, provider_calls
):
    # "500" is a transient-error marker, so the limit must stay out of the message.
    await _budget(test_db, mock_user.id, spent=500, limit=500)

    with (
        patch("app.services.retry_failover.asyncio.sleep") as sleep,
        pytest.raises(llm_mod.BudgetExceededError),
    ):
        await retry_failover.execute(mock_user.id, "openai", "gpt-4o", MESSAGES)

    sleep.assert_not_called()
    assert provider_calls == []


# ── Server-owned providers (kLLM and kLLM Cloud) ────────────────


@pytest.fixture
def relay(monkeypatch):
    """Fake both relay clients; returns the transports that were used."""
    calls: list[str] = []

    def install(client, name):
        async def complete(*_args, **_kwargs):
            calls.append(name)
            return CompletionResult("ok", 1000, 1000, "stop")

        async def stream(*_args, **_kwargs):
            calls.append(name)
            yield ContentDelta("ok")
            # Usage frames are running totals, as StreamUsageSnapshot reads them.
            yield StreamMeta("usage", {"prompt_tokens": 1000, "completion_tokens": 0})
            yield StreamMeta(
                "usage", {"prompt_tokens": 1000, "completion_tokens": 1000}
            )
            yield StreamMeta("done", {"finish_reason": "stop"})

        monkeypatch.setattr(client, "complete", complete)
        monkeypatch.setattr(client, "stream", stream)

    install(kllm_chat_client, "kllm")
    install(kllm_cloud_client, "kllm-cloud")
    return calls


async def _use(method, user_id):
    result = getattr(llm_mod.llm_service, method)(
        "m", MESSAGES, user_id=user_id, feature="chat"
    )
    if method.startswith("stream"):
        return [item async for item in result]
    return await result


@pytest.mark.parametrize(
    "method, provider",
    [
        ("complete_managed", "kllm"),
        ("stream_managed_completion", "kllm"),
        ("complete_cloud", "kllm-cloud"),
        ("stream_cloud_completion", "kllm-cloud"),
    ],
)
async def test_server_owned_entry_points_enforce_budgets(
    test_db, mock_user, relay, cloud_rates, method, provider
):
    budget = await _budget(
        test_db, mock_user.id, limit=CLOUD_COST, provider=provider, feature="chat"
    )
    await _use(method, mock_user.id)
    assert relay == [provider]
    # Local kLLM has no marginal cost, so only the cloud relay adds spend.
    expected = CLOUD_COST if provider == "kllm-cloud" else 0
    assert await _spent(test_db, budget) == expected

    budget.spent_usd = budget.limit_usd
    await test_db.commit()
    with pytest.raises(llm_mod.BudgetExceededError):
        await _use(method, mock_user.id)
    assert relay == [provider]


async def test_stream_abandoned_after_its_usage_frame_is_still_charged(
    test_db, mock_user, relay, cloud_rates
):
    budget = await _budget(test_db, mock_user.id, limit=10)
    stream = llm_mod.llm_service.stream_cloud_completion(
        "m", MESSAGES, user_id=mock_user.id, feature="chat"
    )
    async for item in stream:
        if isinstance(item, StreamMeta) and item.data.get("completion_tokens"):
            break
    await stream.aclose()

    assert await _spent(test_db, budget) == CLOUD_COST


# ── Chat endpoints ──────────────────────────────────────────────


@pytest.fixture
def cloud_chat(client, relay, cloud_rates, monkeypatch):
    async def ready(_db, model, **_kwargs):
        return kllm_cloud_service.CloudModel(
            model_id=model,
            display_name=model,
            kind="chat",
            context_window=131072,
            approved=True,
            chat_enabled=True,
            ready=True,
            reason_code="ready",
        )

    monkeypatch.setattr(settings, "KLLM_CLOUD_ENABLED", True)
    monkeypatch.setattr(kllm_cloud_service, "ensure_model_ready", ready)

    async def analytics_off(*_args, **_kwargs):
        return False

    # Budgets must hold when the operator has turned usage analytics off.
    monkeypatch.setattr(
        platform_settings_service, "is_usage_analytics_enabled", analytics_off
    )

    def send(*, stream):
        return client.post(
            "/api/v1/chat/completions",
            json={
                "model": CLOUD_KEY,
                "messages": MESSAGES,
                "stream": stream,
            },
        )

    return send


@pytest.mark.parametrize("stream", [False, True])
async def test_chat_spends_then_reports_an_exceeded_budget(
    test_db, mock_user, cloud_chat, relay, stream
):
    budget = await _budget(test_db, mock_user.id, limit=CLOUD_COST, feature="chat")

    assert cloud_chat(stream=stream).status_code == 200
    assert await _spent(test_db, budget) == CLOUD_COST

    response = cloud_chat(stream=stream)
    if stream:
        # The SSE response has already started, so the error is a frame.
        assert response.status_code == 200
        error = json.loads(response.text.strip().removeprefix("data: "))
    else:
        assert response.status_code == 402
        error = response.json()["detail"]
    assert error["code"] == "budget_exceeded"
    assert "budget" in error["message"]
    assert relay == ["kllm-cloud"]


@pytest.fixture
async def file_db(tmp_path):
    """Sessions with their own connections, as in the running app.

    The persistent endpoint rolls its session back after every frame, which would
    also roll back everything else on the single connection behind ``test_db``.
    """
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'chat.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield async_sessionmaker(engine, expire_on_commit=False, autoflush=False)
    await engine.dispose()


@pytest.mark.parametrize("cloud", [False, True])
async def test_persistent_chat_uses_its_own_feature_budgets(
    file_db, relay, cloud_rates, monkeypatch, cloud
):
    monkeypatch.setattr(llm_mod, "AsyncSessionLocal", file_db)
    user = User(id=uuid.uuid4(), name="U", email="u@example.com", role="user")

    async def connected():
        return False

    async def send():
        async with file_db() as db:
            conversation = await create_conversation(db, user.id, None, "m")
            claim = await acquire_claim(db, user.id, conversation.id)
            await db.commit()
            response = await persistent_chat._generate(
                db,
                conversation,
                user.id,
                claim,
                model=CLOUD_KEY if cloud else "m",
                messages=MESSAGES,
                max_tokens=16,
                temperature=None,
                reasoning_effort=None,
                stream=True,
                request=SimpleNamespace(is_disconnected=connected),
            )
            return "".join([frame async for frame in response.body_iterator])

    async with file_db() as db:
        db.add(user)
        await db.commit()
        await _budget(db, user.id, spent=1.0, feature="chat")
        budget = await _budget(db, user.id, feature="persistent_chat")

    assert '"type":"done"' in await send()
    async with file_db() as db:
        budget = await db.get(CostBudget, budget.id)
        assert budget.spent_usd == (CLOUD_COST if cloud else 0)
        budget.spent_usd = budget.limit_usd
        await db.commit()

    assert '"code":"budget_exceeded"' in await send()
    assert len(relay) == 1
