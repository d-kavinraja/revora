import logging
import uuid
from datetime import datetime

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.token_usage import LlmTokenUsage

logger = logging.getLogger(__name__)


class TokenManager:
    async def record_usage(
        self,
        db: AsyncSession,
        user_id: uuid.UUID,
        provider: str,
        model: str,
        input_tokens: int,
        output_tokens: int,
        input_cost_usd: float,
        output_cost_usd: float,
        feature: str,
        latency_ms: float,
        api_key_id: uuid.UUID | None = None,
        review_id: uuid.UUID | None = None,
        request_id: str | None = None,
        is_fallback: bool = False,
        cached: bool = False,
    ) -> LlmTokenUsage | None:
        """Write one legacy llm_token_usage row, unless that is switched off.

        This is the single write choke point for the legacy table, so the
        Phase 5 switch covers every caller without touching their control
        flow. Returning None means "not written", not an error: callers keep
        recording through llm_request_log and keep their budget/review work.
        Historical rows and every reader are untouched by this switch.
        """
        if not settings.LEGACY_USAGE_WRITES_ENABLED:
            logger.debug(
                "legacy_usage_write_skipped provider=%s feature=%s",
                provider,
                feature,
            )
            return None

        # Callers historically pass ids as strings (the pipeline's
        # api_key_id is a str). PostgreSQL's UUID bind tolerates that; the
        # SQLite Uuid bind does not ('str' object has no attribute 'hex'),
        # which silently dropped every usage row on local installs.
        def _uuid(value: uuid.UUID | str | None) -> uuid.UUID | None:
            if value is None or isinstance(value, uuid.UUID):
                return value
            try:
                return uuid.UUID(str(value))
            except (TypeError, ValueError):
                return None

        record = LlmTokenUsage(
            user_id=_uuid(user_id),
            provider=provider,
            model=model,
            api_key_id=_uuid(api_key_id),
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            total_tokens=input_tokens + output_tokens,
            input_cost_usd=input_cost_usd,
            output_cost_usd=output_cost_usd,
            total_cost_usd=input_cost_usd + output_cost_usd,
            feature=feature,
            review_id=_uuid(review_id),
            request_id=request_id,
            latency_ms=latency_ms,
            is_fallback=is_fallback,
            cached=cached,
        )
        db.add(record)
        await db.commit()
        await db.refresh(record)
        return record

    def _apply_filters(
        self,
        query,
        provider: str | None = None,
        model: str | None = None,
        api_key_id: str | None = None,
        repo_id: str | None = None,
    ):
        if provider:
            query = query.where(LlmTokenUsage.provider == provider)
        if model:
            query = query.where(LlmTokenUsage.model == model)
        if api_key_id:
            import uuid

            try:
                parsed_api_key_id = (
                    uuid.UUID(api_key_id) if isinstance(api_key_id, str) else api_key_id
                )
                query = query.where(LlmTokenUsage.api_key_id == parsed_api_key_id)
            except (ValueError, AttributeError, TypeError) as exc:
                raise HTTPException(
                    status_code=400, detail="Invalid api_key_id"
                ) from exc
        if repo_id:
            import uuid

            from app.models.github import PullRequest
            from app.models.review import Review

            try:
                parsed_repo_id = (
                    uuid.UUID(repo_id) if isinstance(repo_id, str) else repo_id
                )
                query = query.join(Review, Review.id == LlmTokenUsage.review_id)
                query = query.join(PullRequest, PullRequest.id == Review.pr_id)
                query = query.where(PullRequest.repo_id == parsed_repo_id)
            except (ValueError, AttributeError, TypeError) as exc:
                raise HTTPException(status_code=400, detail="Invalid repo_id") from exc
        return query

    async def get_usage_by_user(
        self,
        db: AsyncSession,
        user_id: uuid.UUID,
        start: datetime | None = None,
        end: datetime | None = None,
        provider: str | None = None,
        model: str | None = None,
        api_key_id: str | None = None,
        repo_id: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[LlmTokenUsage]:
        query = select(LlmTokenUsage).where(LlmTokenUsage.user_id == user_id)
        if start:
            query = query.where(LlmTokenUsage.created_at >= start)
        if end:
            query = query.where(LlmTokenUsage.created_at <= end)

        query = self._apply_filters(query, provider, model, api_key_id, repo_id)

        query = (
            query.order_by(LlmTokenUsage.created_at.desc()).offset(offset).limit(limit)
        )
        result = await db.execute(query)
        return list(result.scalars().all())

    async def get_cost_breakdown(
        self,
        db: AsyncSession,
        user_id: uuid.UUID,
        start: datetime | None = None,
        end: datetime | None = None,
        provider: str | None = None,
        model: str | None = None,
        api_key_id: str | None = None,
        repo_id: str | None = None,
        *,
        include_usage_counts: bool = False,
    ) -> dict:
        dimensions = (LlmTokenUsage.provider, LlmTokenUsage.model, LlmTokenUsage.feature)
        query = select(
            *dimensions,
            func.sum(LlmTokenUsage.total_cost_usd).label("total_cost_usd"),
            func.sum(LlmTokenUsage.total_tokens).label("total_tokens"),
            func.sum(LlmTokenUsage.input_tokens).label("input_tokens"),
            func.sum(LlmTokenUsage.output_tokens).label("output_tokens"),
            func.count().label("request_count"),
        ).where(LlmTokenUsage.user_id == user_id)
        if start:
            query = query.where(LlmTokenUsage.created_at >= start)
        if end:
            query = query.where(LlmTokenUsage.created_at <= end)

        query = self._apply_filters(query, provider, model, api_key_id, repo_id)

        result = await db.execute(query.group_by(*dimensions))

        by_provider = {}
        by_model = {}
        by_feature = {}
        total_cost = 0.0
        total_tokens = 0
        input_tokens = output_tokens = request_count = 0

        for r in result:
            total_cost += r.total_cost_usd
            total_tokens += r.total_tokens
            input_tokens += r.input_tokens
            output_tokens += r.output_tokens
            request_count += r.request_count

            by_provider[r.provider] = by_provider.get(r.provider, 0) + r.total_cost_usd
            by_model[r.model] = by_model.get(r.model, 0) + r.total_cost_usd
            by_feature[r.feature] = by_feature.get(r.feature, 0) + r.total_cost_usd

        breakdown = {
            "total_cost_usd": round(total_cost, 6),
            "total_tokens": total_tokens,
            "by_provider": by_provider,
            "by_model": by_model,
            "by_feature": by_feature,
        }
        if include_usage_counts:
            breakdown.update(
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                request_count=request_count,
            )
        return breakdown

    async def get_total_cost(
        self,
        db: AsyncSession,
        user_id: uuid.UUID,
        start: datetime | None = None,
        end: datetime | None = None,
        provider: str | None = None,
        model: str | None = None,
        api_key_id: str | None = None,
        repo_id: str | None = None,
    ) -> float:
        breakdown = await self.get_cost_breakdown(
            db, user_id, start, end, provider, model, api_key_id, repo_id
        )
        return breakdown["total_cost_usd"]

    async def get_daily_trend(
        self,
        db: AsyncSession,
        user_id: uuid.UUID,
        start: datetime | None = None,
        end: datetime | None = None,
        provider: str | None = None,
        model: str | None = None,
        api_key_id: str | None = None,
        repo_id: str | None = None,
    ) -> list[dict]:
        query = select(
            func.date_trunc("day", LlmTokenUsage.created_at).label("day"),
            func.sum(LlmTokenUsage.total_cost_usd).label("cost_usd"),
            func.sum(LlmTokenUsage.total_tokens).label("tokens"),
        ).where(LlmTokenUsage.user_id == user_id)

        if start:
            query = query.where(LlmTokenUsage.created_at >= start)
        if end:
            query = query.where(LlmTokenUsage.created_at <= end)

        query = self._apply_filters(query, provider, model, api_key_id, repo_id)

        query = query.group_by("day").order_by("day")

        result = await db.execute(query)
        rows = result.all()

        return [
            {
                "date": row.day.strftime("%Y-%m-%d") if row.day else "",
                "cost_usd": float(row.cost_usd) if row.cost_usd else 0.0,
                "tokens": int(row.tokens) if row.tokens else 0,
            }
            for row in rows
        ]


token_manager = TokenManager()
