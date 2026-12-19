"""New budgets roll over at the start of the next UTC period."""

from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest

from app.schemas.usage import CostBudgetCreate
from app.services.cost_estimator import cost_estimator


@pytest.mark.parametrize(
    "budget_type, start, boundary",
    [
        ("daily", datetime(2028, 2, 28, tzinfo=UTC), datetime(2028, 2, 29, tzinfo=UTC)),
        ("monthly", datetime(2028, 2, 1, tzinfo=UTC), datetime(2028, 3, 1, tzinfo=UTC)),
    ],
)
@pytest.mark.parametrize(
    "check, kwargs",
    [
        (cost_estimator.check_budget, {}),
        (cost_estimator.check_and_reserve_budget, {"cost_usd": 1}),
    ],
)
@pytest.mark.parametrize("legacy", [False, True])
async def test_budget_rollover(
    test_db, mock_user, budget_type, start, boundary, check, kwargs, legacy
):
    data = CostBudgetCreate(budget_type=budget_type, limit_usd=10)
    with patch("app.services.cost_estimator.datetime") as clock:
        clock.now.return_value = datetime(2028, 2, 28, 12, 30, 45, 123456, tzinfo=UTC)
        budget = await cost_estimator.create_budget(
            test_db, mock_user.id, data.model_dump()
        )
        if legacy:
            budget.reset_at = None
        else:
            assert budget.reset_at == start.isoformat()

        budget.spent_usd = budget.limit_usd
        await test_db.commit()
        clock.now.return_value = boundary - timedelta(microseconds=1)
        assert not await check(test_db, mock_user.id, **kwargs)
        await test_db.refresh(budget)
        assert budget.reset_at == start.isoformat()
        assert budget.spent_usd == budget.limit_usd

        clock.now.return_value = boundary
        assert await check(test_db, mock_user.id, **kwargs)
        await test_db.refresh(budget)
        assert budget.spent_usd == 0
        assert budget.reset_at == boundary.isoformat()


async def test_record_spend_across_midnight(test_db, mock_user):
    user_id = mock_user.id
    with patch("app.services.cost_estimator.datetime") as clock:
        clock.now.return_value = datetime(2028, 2, 28, 23, 59, tzinfo=UTC)
        daily = await cost_estimator.create_budget(
            test_db, user_id, {"budget_type": "daily", "limit_usd": 10}
        )
        monthly = await cost_estimator.create_budget(
            test_db, user_id, {"budget_type": "monthly", "limit_usd": 10}
        )
        await cost_estimator.record_spend(test_db, user_id, 4)
        assert await cost_estimator.check_budget(test_db, user_id)

        # Only the daily window changes while the request is in flight.
        clock.now.return_value = datetime(2028, 2, 29, tzinfo=UTC)
        await cost_estimator.record_spend(test_db, user_id, 2)
        assert daily.reset_at == clock.now.return_value.isoformat()
        await cost_estimator.record_spend(test_db, user_id, 1)
        assert await cost_estimator.check_budget(test_db, user_id)
        assert daily.spent_usd == 3
        assert monthly.spent_usd == 7

        clock.now.return_value = datetime(2028, 3, 1, tzinfo=UTC)
        await cost_estimator.record_spend(test_db, user_id, 5)
        assert await cost_estimator.check_budget(test_db, user_id)
        assert daily.spent_usd == monthly.spent_usd == 5
