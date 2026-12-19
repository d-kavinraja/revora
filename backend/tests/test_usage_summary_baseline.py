"""Characterization baseline for ``GET /api/v1/platform-usage/summary`` (Phase 0).

Locks the behaviour that already ships so later phases can prove they did not
move these numbers by accident. Expectations were read off the current
implementation, including the parts the new dashboards must deliberately not
copy (for example: an empty window currently reports ``0`` rather than
``unavailable``).

Fixtures are disposable (in-memory SQLite via ``test_db``).
"""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import event, insert
from sqlalchemy.ext.asyncio import AsyncSession

import app.models  # noqa: F401  (register tables)
from app.api.v1.endpoints.usage import get_usage_summary
from app.models.token_usage import LlmTokenUsage
from app.models.user import User

SUMMARY_KEYS = {
    "period",
    "total_cost_usd",
    "total_tokens",
    "input_tokens",
    "output_tokens",
    "request_count",
    "by_provider",
    "by_model",
    "by_feature",
}


async def _user(db: AsyncSession, email: str) -> User:
    user = User(
        id=uuid.uuid4(),
        name="Baseline User",
        email=email,
        role="user",
        is_verified=True,
    )
    db.add(user)
    await db.commit()
    await db.refresh(user)
    return user


def _usage(
    user_id,
    *,
    provider="openai",
    model="gpt-4o",
    feature="code_review",
    input_tokens=100,
    output_tokens=50,
    total_cost_usd=0.01,
    created_at=None,
) -> LlmTokenUsage:
    return LlmTokenUsage(
        id=uuid.uuid4(),
        user_id=user_id,
        provider=provider,
        model=model,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        total_tokens=input_tokens + output_tokens,
        input_cost_usd=total_cost_usd * 2 / 3,
        output_cost_usd=total_cost_usd / 3,
        total_cost_usd=total_cost_usd,
        feature=feature,
        latency_ms=100.0,
        is_fallback=False,
        created_at=created_at or datetime.now(UTC),
    )


async def test_baseline_summary_totals_and_breakdowns(test_db):
    user = await _user(test_db, "usage-baseline@example.com")
    test_db.add(
        _usage(
            user.id,
            provider="openai",
            model="gpt-4o",
            input_tokens=100,
            output_tokens=50,
            total_cost_usd=0.01,
        )
    )
    test_db.add(
        _usage(
            user.id,
            provider="groq",
            model="llama",
            input_tokens=200,
            output_tokens=100,
            total_cost_usd=0.002,
        )
    )
    await test_db.commit()

    summary = await get_usage_summary(period="month", db=test_db, current_user=user)

    assert summary.period == "month"
    assert summary.request_count == 2
    assert summary.total_tokens == 450
    assert summary.input_tokens == 300
    assert summary.output_tokens == 150
    assert summary.total_cost_usd == pytest.approx(0.012)
    assert summary.by_provider == pytest.approx(
        {"openai": 0.01, "groq": 0.002}
    )
    assert summary.by_model == pytest.approx({"gpt-4o": 0.01, "llama": 0.002})
    assert summary.by_feature == pytest.approx({"code_review": 0.012})


async def test_summary_counts_all_requests_without_loading_usage_rows(test_db):
    user = await _user(test_db, "usage-large@example.com")
    count = 10_001
    row = {
        "user_id": user.id,
        "provider": "openai",
        "model": "gpt-4o",
        "feature": "code_review",
        "input_tokens": 7,
        "output_tokens": 3,
        "total_tokens": 10,
        "input_cost_usd": 0.05,
        "output_cost_usd": 0.01,
        "total_cost_usd": 0.06,
        "latency_ms": 100.0,
    }
    await test_db.execute(insert(LlmTokenUsage), [row] * count)
    await test_db.commit()

    loaded = 0

    @event.listens_for(test_db.sync_session, "loaded_as_persistent")
    def count_loaded_rows(session, instance):
        nonlocal loaded
        if isinstance(instance, LlmTokenUsage):
            loaded += 1

    summary = await get_usage_summary(period="month", db=test_db, current_user=user)

    assert summary.request_count == count
    assert summary.input_tokens == 7 * count
    assert summary.output_tokens == 3 * count
    assert summary.total_tokens == 10 * count
    assert summary.total_cost_usd == pytest.approx(0.06 * count)
    assert loaded == 0


async def test_baseline_window_excludes_rows_outside_the_period(test_db):
    user = await _user(test_db, "usage-window@example.com")
    test_db.add(_usage(user.id, total_cost_usd=0.01))
    test_db.add(
        _usage(
            user.id,
            total_cost_usd=0.5,
            created_at=datetime.now(UTC) - timedelta(days=40),
        )
    )
    await test_db.commit()

    summary = await get_usage_summary(period="month", db=test_db, current_user=user)

    assert summary.request_count == 1
    assert summary.total_cost_usd == pytest.approx(0.01)


async def test_baseline_provider_filter_narrows_every_total(test_db):
    user = await _user(test_db, "usage-filter@example.com")
    test_db.add(_usage(user.id, provider="openai", model="gpt-4o"))
    test_db.add(
        _usage(
            user.id,
            provider="groq",
            model="llama",
            input_tokens=200,
            output_tokens=100,
            total_cost_usd=0.002,
        )
    )
    await test_db.commit()

    summary = await get_usage_summary(
        period="month", provider="openai", db=test_db, current_user=user
    )

    assert summary.request_count == 1
    assert summary.total_tokens == 150
    assert set(summary.by_provider) == {"openai"}
    assert set(summary.by_model) == {"gpt-4o"}


async def test_baseline_empty_window_reports_zero_not_unavailable(test_db):
    """Current behaviour: no rows means ``0``, with no availability signal.

    Recorded on purpose. The Phase 3 dashboards must not inherit this: an
    unrecorded metric has to be reported as unrecorded, never as a zero.
    """
    user = await _user(test_db, "usage-empty@example.com")

    summary = await get_usage_summary(period="month", db=test_db, current_user=user)

    assert summary.request_count == 0
    assert summary.total_tokens == 0
    assert summary.total_cost_usd == 0.0
    assert summary.by_provider == {}
    assert summary.by_model == {}
    assert summary.by_feature == {}
    assert not hasattr(summary, "available")


async def test_baseline_http_serialisation(client, test_db, mock_user):
    test_db.add(_usage(mock_user.id))
    await test_db.commit()

    response = client.get("/api/v1/platform-usage/summary")

    assert response.status_code == 200
    body = response.json()
    assert set(body) == SUMMARY_KEYS
    assert body["period"] == "month"
    assert body["request_count"] == 1
