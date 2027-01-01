import uuid
from datetime import UTC, datetime

from sqlalchemy import case, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only

from app.models.token_usage import CostBudget

# Cost per 1K tokens by provider (input/output) - updated 2026 pricing
PROVIDER_COST_TABLE = {
    "openai": {"input": 0.0025, "output": 0.01},  # GPT-4o
    "anthropic": {"input": 0.003, "output": 0.015},  # Claude Sonnet
    "gemini": {"input": 0.000125, "output": 0.0005},  # Gemini 2.5 Flash
    "groq": {"input": 0.00015, "output": 0.0006},  # GPT-OSS 120B flagship rate
    "deepseek": {"input": 0.00014, "output": 0.00028},  # DeepSeek Chat
    "openrouter": {"input": 0.003, "output": 0.015},  # Varies by model
    "trustedrouter": {"input": 0.003, "output": 0.015},  # Varies by model
    "aiapi-network": {"input": 0.003, "output": 0.015},  # Varies by model
    "ollama": {"input": 0.0, "output": 0.0},  # Local, free
    "ollama_cloud": {"input": 0.0, "output": 0.0},  # Cloud free tier, no token cost
    "cohere": {"input": 0.0015, "output": 0.002},  # Command R+
    "mistral": {"input": 0.002, "output": 0.006},  # Mistral Large
    # Managed local kLLM: server-owned GPU capacity, zero marginal cost.
    "kllm": {"input": 0.0, "output": 0.0},
    # kLLM Cloud: a Revora-managed relay, so the convention above applies and
    # no per-token rate is invented here. The relay billing model is not
    # documented in this repository; an operator that is charged per token sets
    # KLLM_CLOUD_INPUT_COST_PER_1K / KLLM_CLOUD_OUTPUT_COST_PER_1K.
    "kllm-cloud": {"input": 0.0, "output": 0.0},
}


def _cloud_rates() -> dict[str, float]:
    """Explicit (never inherited) kLLM Cloud rates from server settings."""
    from app.core.config import settings

    return {
        "input": max(0.0, float(settings.KLLM_CLOUD_INPUT_COST_PER_1K)),
        "output": max(0.0, float(settings.KLLM_CLOUD_OUTPUT_COST_PER_1K)),
    }


def _utc_period_starts() -> tuple[datetime, datetime]:
    today = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    return today, today.replace(day=1)


async def _roll_budget_period(
    db: AsyncSession, budget: CostBudget, today_start: datetime, month_start: datetime
) -> None:
    if budget.budget_type not in ("daily", "monthly"):
        return
    start = (
        month_start if budget.budget_type == "monthly" else today_start
    ).isoformat()
    if budget.reset_at is not None and budget.reset_at >= start:
        return

    # A concurrent spend may already have advanced the period. Check the stored
    # marker before clearing spend, and keep the balance of unmarked budgets.
    expired = CostBudget.reset_at < start
    await db.execute(
        update(CostBudget)
        .where(
            CostBudget.id == budget.id,
            CostBudget.user_id == budget.user_id,
            CostBudget.reset_at.is_(None) | expired,
        )
        .values(
            reset_at=start,
            spent_usd=case((expired, 0.0), else_=CostBudget.spent_usd),
        )
        .execution_options(synchronize_session=False)
    )
    await db.commit()
    await db.refresh(budget)


class CostEstimator:
    def get_rates(self, provider: str, model: str | None = None) -> dict[str, float]:
        normalized = provider.lower().strip()
        # Provider display names ("kLLM Cloud") and slugs ("kllm-cloud") must
        # resolve to the same explicit row; never fall back to a generic rate
        # for a managed provider.
        rates = PROVIDER_COST_TABLE.get(normalized) or PROVIDER_COST_TABLE.get(
            normalized.replace(" ", "-")
        )
        if rates is None:
            return {"input": 0.001, "output": 0.003}
        if normalized in ("kllm-cloud", "kllm cloud"):
            return _cloud_rates()
        return rates

    def estimate(self, provider: str, input_tokens: int, output_tokens: int) -> float:
        rates = self.get_rates(provider)
        return round(
            (input_tokens * rates["input"] + output_tokens * rates["output"]) / 1000, 6
        )

    async def check_and_reserve_budget(
        self,
        db: AsyncSession,
        user_id: uuid.UUID,
        cost_usd: float,
        provider: str | None = None,
        feature: str | None = None,
        api_key_id: uuid.UUID | None = None,
    ) -> bool:
        """Atomic check-and-reserve: returns False if budget would be exceeded."""
        today_start, month_start = _utc_period_starts()

        result = await db.execute(
            select(CostBudget).where(
                CostBudget.user_id == user_id,
                CostBudget.is_active == True,
            )
        )
        budgets = list(result.scalars().all())

        for budget in budgets:
            if budget.provider and budget.provider != provider:
                continue
            if budget.feature and budget.feature != feature:
                continue
            if budget.api_key_id and budget.api_key_id != api_key_id:
                continue

            await _roll_budget_period(db, budget, today_start, month_start)

            # Check if this spend would exceed the budget
            if budget.spent_usd + cost_usd > budget.limit_usd:
                return False

        return True

    async def check_budget(
        self,
        db: AsyncSession,
        user_id: uuid.UUID,
        provider: str | None = None,
        feature: str | None = None,
        api_key_id: uuid.UUID | None = None,
    ) -> bool:
        """Check if user has any budget remaining."""
        today_start, month_start = _utc_period_starts()

        result = await db.execute(
            select(CostBudget).where(
                CostBudget.user_id == user_id,
                CostBudget.is_active == True,
            )
        )
        budgets = list(result.scalars().all())

        for budget in budgets:
            if budget.provider and budget.provider != provider:
                continue
            if budget.feature and budget.feature != feature:
                continue
            if budget.api_key_id and budget.api_key_id != api_key_id:
                continue

            if budget.budget_type not in ("daily", "monthly"):
                continue
            await _roll_budget_period(db, budget, today_start, month_start)
            if budget.spent_usd >= budget.limit_usd:
                return False

        return True

    async def record_spend(
        self,
        db: AsyncSession,
        user_id: uuid.UUID,
        cost_usd: float,
        provider: str | None = None,
        feature: str | None = None,
        api_key_id: uuid.UUID | None = None,
    ) -> None:
        """Roll over and record spend in one update, even if the check ran yesterday.

        ``None`` for ``provider``, ``feature`` or ``api_key_id`` means unknown, as
        in ``check_budget``: only budgets without that scope are charged.
        """
        today_start, month_start = _utc_period_starts()
        start = case(
            (CostBudget.budget_type == "daily", today_start.isoformat()),
            (CostBudget.budget_type == "monthly", month_start.isoformat()),
        )
        # A NULL marker on a legacy budget keeps the existing increment behavior.
        expired = CostBudget.reset_at < start
        await db.execute(
            update(CostBudget)
            .where(
                CostBudget.user_id == user_id,
                CostBudget.is_active == True,
                (CostBudget.provider == None) | (CostBudget.provider == provider),
                (CostBudget.feature == None) | (CostBudget.feature == feature),
                (CostBudget.api_key_id == None) | (CostBudget.api_key_id == api_key_id),
            )
            .values(
                spent_usd=case(
                    (expired, cost_usd), else_=CostBudget.spent_usd + cost_usd
                ),
                reset_at=case((expired, start), else_=CostBudget.reset_at),
            )
            # Refresh just the changed fields on budgets already in the session.
            .returning(CostBudget)
            .options(load_only(CostBudget.spent_usd, CostBudget.reset_at))
        )
        await db.commit()

    async def get_budgets(
        self, db: AsyncSession, user_id: uuid.UUID
    ) -> list[CostBudget]:
        result = await db.execute(
            select(CostBudget).where(CostBudget.user_id == user_id)
        )
        return list(result.scalars().all())

    async def create_budget(
        self, db: AsyncSession, user_id: uuid.UUID, data: dict
    ) -> CostBudget:
        budget = CostBudget(user_id=user_id, **data)
        today_start, month_start = _utc_period_starts()
        start = month_start if budget.budget_type == "monthly" else today_start
        budget.reset_at = start.isoformat()
        db.add(budget)
        await db.commit()
        await db.refresh(budget)
        return budget

    async def update_budget(
        self,
        db: AsyncSession,
        budget_id: uuid.UUID,
        user_id: uuid.UUID,
        data: dict,
    ) -> CostBudget | None:
        # Ownership is part of the lookup: never load/update another user's row.
        result = await db.execute(
            select(CostBudget).where(
                CostBudget.id == budget_id,
                CostBudget.user_id == user_id,
            )
        )
        budget = result.scalars().first()
        if not budget:
            return None
        for key, value in data.items():
            if value is not None:
                setattr(budget, key, value)
        db.add(budget)
        await db.commit()
        await db.refresh(budget)
        return budget

    async def delete_budget(
        self, db: AsyncSession, budget_id: uuid.UUID, user_id: uuid.UUID
    ) -> bool:
        result = await db.execute(
            select(CostBudget).where(
                CostBudget.id == budget_id,
                CostBudget.user_id == user_id,
            )
        )
        budget = result.scalars().first()
        if not budget:
            return False
        await db.delete(budget)
        await db.commit()
        return True


cost_estimator = CostEstimator()
