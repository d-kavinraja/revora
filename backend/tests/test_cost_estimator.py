"""Rates, estimates, budget ownership and spend scoping of CostEstimator.

Resets are covered in test_budget_periods.py, the kLLM Cloud rate in
test_kllm_cloud_cost.py.
"""

from __future__ import annotations

import uuid

import pytest

from app.models.user import User
from app.services.cost_estimator import cost_estimator


@pytest.mark.parametrize(
    "provider, expected",
    [
        ("openai", {"input": 0.0025, "output": 0.01}),
        ("anthropic", {"input": 0.003, "output": 0.015}),
        ("gemini", {"input": 0.000125, "output": 0.0005}),
        ("ollama", {"input": 0.0, "output": 0.0}),
        (" OpenAI ", {"input": 0.0025, "output": 0.01}),
    ],
)
def test_known_provider_rates(provider, expected):
    assert cost_estimator.get_rates(provider) == expected


def test_unknown_provider_uses_the_generic_rate():
    assert cost_estimator.get_rates("new-provider") == {"input": 0.001, "output": 0.003}


@pytest.mark.parametrize(
    "provider, input_tokens, output_tokens, expected",
    [
        ("openai", 1000, 1000, 0.0125),
        ("openai", 500, 0, 0.00125),
        ("openai", 0, 500, 0.005),
        ("openai", 1, 1, 0.000013),  # 0.0000125 before rounding
        ("ollama", 9999, 9999, 0.0),
    ],
)
def test_estimate(provider, input_tokens, output_tokens, expected):
    assert cost_estimator.estimate(provider, input_tokens, output_tokens) == expected


async def test_another_user_cannot_reach_a_budget(test_db, mock_user):
    owner = mock_user.id
    other = uuid.uuid4()
    test_db.add(User(id=other, name="Other", email="other@example.com", role="user"))
    await test_db.commit()
    budget = await cost_estimator.create_budget(
        test_db, owner, {"budget_type": "monthly", "limit_usd": 10.0}
    )

    assert await cost_estimator.get_budgets(test_db, other) == []
    change = {"limit_usd": 25.0}
    assert await cost_estimator.update_budget(test_db, budget.id, other, change) is None
    assert await cost_estimator.delete_budget(test_db, budget.id, other) is False
    await test_db.refresh(budget)
    assert budget.limit_usd == 10.0

    assert await cost_estimator.get_budgets(test_db, owner) == [budget]
    await cost_estimator.update_budget(test_db, budget.id, owner, change)
    await test_db.refresh(budget)
    assert budget.limit_usd == 25.0
    assert await cost_estimator.delete_budget(test_db, budget.id, owner) is True
    assert await cost_estimator.get_budgets(test_db, owner) == []


@pytest.mark.parametrize(
    "scope, charged",
    [
        ({}, True),
        ({"provider": "openai"}, True),
        ({"feature": "chat"}, True),
        ({"provider": "openai", "feature": "chat"}, True),
        ({"provider": "anthropic"}, False),
        ({"feature": "review"}, False),
        ({"provider": "openai", "feature": "review"}, False),
        ({"is_active": False}, False),
    ],
)
async def test_record_spend_charges_only_matching_budgets(
    test_db, mock_user, scope, charged
):
    budget = await cost_estimator.create_budget(
        test_db, mock_user.id, {"budget_type": "monthly", "limit_usd": 10.0, **scope}
    )
    await cost_estimator.record_spend(
        test_db, mock_user.id, 1.5, provider="openai", feature="chat"
    )
    await test_db.refresh(budget)
    assert budget.spent_usd == (1.5 if charged else 0.0)


async def test_spend_without_a_provider_skips_provider_budgets(test_db, mock_user):
    budget = await cost_estimator.create_budget(
        test_db,
        mock_user.id,
        {"budget_type": "monthly", "limit_usd": 10.0, "provider": "openai"},
    )
    await cost_estimator.record_spend(test_db, mock_user.id, 1.5)
    await test_db.refresh(budget)
    assert budget.spent_usd == 0.0
