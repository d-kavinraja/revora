import hashlib
import logging
import time
import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.platform_settings import platform_settings_service
from app.core.deps import get_current_user
from app.core.deps_flags import require_feature
from app.db.session import get_db
from app.models.user import User
from app.security.content_guard import detect_injection, sanitize_messages
from app.services.api_key_service import api_key_service
from app.services.cost_estimator import cost_estimator
from app.services.model_discovery import classify_provider_error
from app.services.model_overrides import model_overrides_service
from app.services.model_router import model_router
from app.services.provider_registry import (
    ProviderUnavailableError,
    provider_registry_service,
)
from app.services.retry_failover import retry_failover
from app.services.token_manager import token_manager
from app.services.usage_recorder import (
    EVIDENCE_ABSENT,
    EVIDENCE_ESTIMATED,
    EVIDENCE_PROVIDER,
    STATUS_ERROR,
    STATUS_SUCCESS,
    UsageRecord,
    record_if_enabled,
)

router = APIRouter()


class LLMExecuteRequest(BaseModel):
    messages: list
    feature: str = "code_review"
    preferred_provider: str | None = None
    preferred_model: str | None = None
    api_key_id: str | None = None


class LLMExecuteResponse(BaseModel):
    content: str
    provider: str
    model: str
    input_tokens: int
    output_tokens: int
    latency_ms: float
    estimated_cost_usd: float
    is_fallback: bool


@router.post("/execute", response_model=LLMExecuteResponse)
async def execute_llm(
    data: LLMExecuteRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _: None = Depends(require_feature("model_lab")),
):
    """Execute an LLM call using the user's own API keys."""
    # Sanitize messages and detect injection
    sanitized_messages = sanitize_messages(data.messages)

    # Check for injection in user messages
    for msg in sanitized_messages:
        if msg.get("role") == "user":
            is_injection, patterns = detect_injection(msg.get("content", ""))
            if is_injection:
                raise HTTPException(
                    status_code=400,
                    detail="Potential prompt injection detected. Please revise your input.",
                )

    # Resolve provider: prefer explicit user preference, otherwise use routing
    provider = data.preferred_provider
    model = data.preferred_model
    api_key_id = data.api_key_id

    if not provider or not model:
        routes = await model_router.route(
            db,
            current_user.id,
            data.feature,
            data.preferred_provider,
            data.preferred_model,
        )
        if not routes:
            raise HTTPException(
                status_code=404,
                detail="No available routes. Add an API key for a supported provider.",
            )
        # Use the best route — single provider, no fallback
        best_route = routes[0]
        provider = best_route.provider
        model = best_route.model
        api_key_id = best_route.api_key_id

    # Provider/credential enforcement (C1): an admin-blocked provider or a
    # disabled credential is refused before any provider call. The provider's
    # actionable status_message is surfaced when available (CD2).
    if provider:
        try:
            await provider_registry_service.ensure_usable(db, provider)
        except ProviderUnavailableError as exc:
            raise HTTPException(status_code=400, detail=exc.message)

    if api_key_id:
        try:
            db_key = await api_key_service.get_by_id(db, uuid.UUID(api_key_id))
        except (ValueError, AttributeError):
            db_key = None
        if (
            db_key is None
            or str(db_key.user_id) != str(current_user.id)
            or not db_key.is_valid
            or not db_key.is_enabled
        ):
            raise HTTPException(
                status_code=400, detail="Invalid API key selected."
            )

    # Per-model overrides (§11.2): a disabled model is refused explicitly —
    # other models and the provider stay usable (precedence: provider/credential
    # blocks are checked upstream; the override is the last block).
    if await model_overrides_service.is_model_disabled(db, provider, model):
        raise HTTPException(
            status_code=400,
            detail="The selected model is currently unavailable. Please pick another model.",
        )

    start_time = time.time()
    request_id = hashlib.sha256(
        f"{current_user.id}:{time.time()}".encode()
    ).hexdigest()[:16]

    try:
        result = await retry_failover.execute(
            user_id=current_user.id,
            provider=provider,
            model=model,
            messages=sanitized_messages,
            api_key_id=api_key_id,
        )

        if await platform_settings_service.is_usage_analytics_enabled(db):
            # Record token usage
            if result.input_tokens > 0 or result.output_tokens > 0:
                await token_manager.record_usage(
                    db=db,
                    user_id=current_user.id,
                    provider=result.provider,
                    model=result.model,
                    input_tokens=result.input_tokens,
                    output_tokens=result.output_tokens,
                    input_cost_usd=cost_estimator.estimate(
                        result.provider, result.input_tokens, 0
                    ),
                    output_cost_usd=cost_estimator.estimate(
                        result.provider, 0, result.output_tokens
                    ),
                    feature=data.feature,
                    latency_ms=result.latency_ms,
                    api_key_id=uuid.UUID(api_key_id) if api_key_id else None,
                    request_id=request_id,
                    is_fallback=False,
                )

            # Record budget spend (atomic)
            await cost_estimator.record_spend(
                db,
                current_user.id,
                result.estimated_cost_usd,
                result.provider,
                data.feature,
            )

            # Log request for observability. This endpoint is generic, so
            # the surface stays unclassified: the server cannot prove which
            # UI called it and must not invent an attribution.
            await record_if_enabled(
                UsageRecord(
                    request_id=request_id,
                    user_id=current_user.id,
                    provider=result.provider,
                    model=result.model,
                    feature=data.feature,
                    surface=None,
                    evidence=(
                        EVIDENCE_PROVIDER
                        if result.usage_reported
                        else EVIDENCE_ESTIMATED
                    ),
                    started_at=datetime.fromtimestamp(start_time, UTC),
                    latency_ms=result.latency_ms,
                    input_tokens=result.input_tokens,
                    output_tokens=result.output_tokens,
                    status=STATUS_SUCCESS,
                    messages=sanitized_messages,
                    response_text=result.content,
                    was_fallback=result.is_fallback,
                )
            )

        return result

    except Exception as e:
        # Never surface raw provider output: classify first, then return and
        # persist only the safe message. Raw detail stays server-side in logs.
        error_type, safe_message, _ = classify_provider_error(e)
        logger_safe = logging.getLogger(__name__)
        logger_safe.warning(
            "LLM execute failed type=%s exc=%s", error_type, type(e).__name__
        )
        if await platform_settings_service.is_usage_analytics_enabled(db):
            # Log failed request: nothing was consumed, which is an absence
            # the recorder can state rather than a measurement it invents.
            await record_if_enabled(
                UsageRecord(
                    request_id=request_id,
                    user_id=current_user.id,
                    provider=data.preferred_provider or "unknown",
                    model=data.preferred_model or "unknown",
                    feature=data.feature,
                    surface=None,
                    evidence=EVIDENCE_ABSENT,
                    started_at=datetime.fromtimestamp(start_time, UTC),
                    latency_ms=(time.time() - start_time) * 1000,
                    input_tokens=0,
                    output_tokens=0,
                    status=STATUS_ERROR,
                    messages=sanitized_messages,
                    error_type=error_type,
                    error_message=safe_message,
                )
            )
        raise HTTPException(status_code=500, detail=safe_message)
