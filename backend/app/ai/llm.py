"""LiteLLM wrapper for LLM API calls.

Provides async interface to LLM providers via LiteLLM,
with user API key resolution from database.

BYOK Principle: This service uses EXACTLY the key and model it is given.
No fallback, no key cycling, no provider switching.
"""

import asyncio
import logging
import math
import os
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

# LiteLLM fetches its remote model-cost map at import time by default. That
# makes application startup and test collection depend on network latency and
# can hang indefinitely on an offline/restricted host. Use the bundled map;
# pricing is available from provider/model metadata without a startup fetch.
os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")

from litellm import acompletion

from app.ai import kllm_client
from app.ai.discovery.aiapi_network import (
    AIAPI_NETWORK_API_BASE,
    aiapi_network_client,
)
from app.ai.discovery.trustedrouter import (
    TRUSTEDROUTER_API_BASE,
    TRUSTEDROUTER_APP_HEADERS,
)
from app.ai.model_registry import canonical_registry
from app.core.config import settings
from app.core.constants import LLM_DEFAULT_TIMEOUT
from app.core.security import encryption_service
from app.db.session import AsyncSessionLocal
from app.services.api_key_service import api_key_service
from app.services.cost_estimator import cost_estimator
from app.services.kllm_cloud_catalog import CLOUD_PROVIDER_SLUG
from app.services.kllm_service import KLLM_SLUG

logger = logging.getLogger(__name__)


class ManagedModelError(RuntimeError):
    """Managed-provider failure that keeps its structured lifecycle reason."""

    def __init__(self, message: str, reason_code: str):
        super().__init__(message)
        self.message = message
        self.reason_code = reason_code or "kllm_error"


#: Shape of :meth:`LLMService.get_completion` today.
CompletionTuple = tuple[str | None, int, int, str]

#: Reason code carried by a provider call that exceeded the configured time
#: budget. Surfaced through the verdict system as ``provider_timeout``.
PROVIDER_TIMEOUT_REASON = "provider_timeout"


class ProviderCallTimeoutError(RuntimeError):
    """One provider call exceeded the configured time budget.

    Deliberately **not** classified as transient: an operator must be able to
    rely on one bounded call instead of discovering that a stalled provider was
    silently retried into a bigger stall. The message avoids the orchestrator's
    transient-error markers on purpose, and the orchestrator additionally
    re-raises this type without a retry.
    """

    def __init__(self, message: str):
        super().__init__(message)
        self.reason_code = PROVIDER_TIMEOUT_REASON


#: Reason code carried by a call that a cost budget stopped.
BUDGET_EXCEEDED_REASON = "budget_exceeded"


class BudgetExceededError(RuntimeError):
    """A cost budget covering this call is already spent; nothing was sent.

    Like :class:`ProviderCallTimeoutError` this is never retried and never falls
    back to another provider. The message leaves out the amounts on purpose: the
    retry paths match error text, and a limit of "$500" would read as HTTP 500.
    """

    def __init__(self) -> None:
        super().__init__(
            "Your cost budget for this period has been reached. Raise the limit "
            "in Settings > Usage or wait for the next period."
        )
        self.reason_code = BUDGET_EXCEEDED_REASON


def _is_timeout_exception(exc: BaseException) -> bool:
    """Whether ``exc`` is a provider/library timeout rather than a normal error."""
    if isinstance(exc, (asyncio.TimeoutError, TimeoutError)):
        return True
    name = type(exc).__name__.lower()
    text = str(exc).lower()
    return "timeout" in name or "timeout" in text or "timed out" in text


def provider_timeout_seconds() -> float:
    """The configured wall-clock ceiling for one provider call.

    Invalid configuration (zero, negative, NaN, infinite, unparsable) fails
    safely to the documented default instead of disabling the bound.
    """
    default = 180.0
    try:
        value = float(
            getattr(settings, "LOCAL_ANALYSIS_PROVIDER_TIMEOUT_SECONDS", default)
        )
    except (TypeError, ValueError):
        return default
    if not math.isfinite(value) or value <= 0:
        return default
    return value


#: Provider stop-reason spellings that mean the same thing, normalised once so
#: no consumer has to know a provider's vocabulary. Anything not listed passes
#: through lowercased: an unknown reason stays unknown. Restores the Batch 6
#: adapter contract (length ≠ content_filter) that this file lost.
_FINISH_REASON_FAMILIES: dict[str, str] = {
    "stop": "stop",
    "end_turn": "stop",
    "eos": "stop",
    "finished": "stop",
    "stop_sequence": "stop",
    "complete": "stop",
    "length": "length",
    "max_tokens": "length",
    "max_output_tokens": "length",
    "max_completion_tokens": "length",
    "model_length": "length",
    "content_filter": "content_filter",
    "content-filter": "content_filter",
    "contentfilter": "content_filter",
    "safety": "content_filter",
    "refusal": "content_filter",
    "refused": "content_filter",
    "tool_calls": "tool_calls",
    "function_call": "tool_calls",
}


def normalize_finish_reason(raw: Any) -> str:
    """Map a provider stop reason onto the product's small vocabulary.

    ``""`` means the provider reported nothing; it never means "finished".
    """
    if raw is None:
        return ""
    text = str(getattr(raw, "value", raw)).strip().lower()
    if not text:
        return ""
    return _FINISH_REASON_FAMILIES.get(text, text)


def normalize_completion_result(result: Any) -> CompletionTuple:
    """Accept the documented 4-tuple and the historical 3-tuple.

    The fourth element (the provider stop reason) was added in Phase 2D so an
    answer cut off by an output limit can be reported as limited instead of
    complete. Callers written against the 3-element shape still work: an unknown
    stop reason is simply reported as unknown, never guessed.
    """
    items = tuple(result) if isinstance(result, (tuple, list)) else (result,)
    if not items:
        return (None, 0, 0, "")
    text = items[0]
    tokens_in = int(items[1] or 0) if len(items) > 1 else 0
    tokens_out = int(items[2] or 0) if len(items) > 2 else 0
    reason = str(items[3] or "").lower() if len(items) > 3 and items[3] else ""
    return (text, tokens_in, tokens_out, reason)


class LLMService:
    """Async LLM service — single provider, single key, single model per call."""

    async def get_completion(
        self,
        user_id: uuid.UUID,
        provider: str,
        messages: list,
        model: str | None = None,
        api_key_id: str | None = None,
        timeout: int = LLM_DEFAULT_TIMEOUT,
        cancel_check: Callable[[], Awaitable[bool]] | None = None,
        max_tokens: int | None = None,
        feature: str | None = None,
    ) -> tuple[str | None, int, int, str]:
        """Execute exactly one LLM call with the given provider/key/model.

        Args:
            user_id: User UUID for API key lookup.
            provider: LLM provider name (gemini, openai, anthropic, etc.).
            messages: List of message dicts for the LLM.
            model: Model name to use (must be provided).
            api_key_id: Specific API key ID to use (must be provided for MODE 1).
            timeout: Timeout in seconds for the LLM call.
            max_tokens: Hard output ceiling to request from the provider. It is
                only sent when the caller knows its output reserve, so the
                provider cannot silently cut an answer off at a default.
            feature: Usage feature label ("code_review", ...). Budgets scoped to
                a feature only apply to calls that pass it.

        Returns:
            Tuple of (response_text, input_tokens, output_tokens, finish_reason).
            ``finish_reason`` is the provider's own stop reason or "" when it
            did not report one.

        Raises:
            ValueError: If no valid API key is found.
            BudgetExceededError: If a matching cost budget is already spent.
            RuntimeError: If LLM call fails (exact error surfaced).
        """
        if not model:
            raise ValueError(f"Model must be specified for provider '{provider}'")

        await self._check_budget(user_id, provider, feature)
        (
            content,
            input_tokens,
            output_tokens,
            finish_reason,
            used_key_id,
        ) = await self._call_provider(
            user_id,
            provider,
            messages,
            model,
            api_key_id=api_key_id,
            timeout=timeout,
            cancel_check=cancel_check,
            max_tokens=max_tokens,
            feature=feature,
        )
        # Outside the provider error mapping: a failed budget write must surface
        # as itself, not as an "AI provider error". Counts the provider did not
        # report are estimated the way LLMOrchestrator estimates them for usage.
        await self._record_spend(
            user_id,
            provider,
            feature,
            input_tokens or len(str(messages)) // 4,
            output_tokens or len(content or "") // 4,
            api_key_id=used_key_id,
        )
        return content, input_tokens, output_tokens, finish_reason

    async def _check_budget(
        self,
        user_id: uuid.UUID,
        provider: str,
        feature: str | None,
        api_key_id: uuid.UUID | None = None,
    ) -> None:
        async with AsyncSessionLocal() as db:
            allowed = await cost_estimator.check_budget(
                db,
                user_id,
                provider=provider,
                feature=feature,
                api_key_id=api_key_id,
            )
        if not allowed:
            raise BudgetExceededError()

    async def _record_spend(
        self,
        user_id: uuid.UUID,
        provider: str,
        feature: str | None,
        input_tokens: int,
        output_tokens: int,
        api_key_id: uuid.UUID | None = None,
    ) -> None:
        cost_usd = cost_estimator.estimate(provider, input_tokens, output_tokens)
        if cost_usd <= 0:
            return
        async with AsyncSessionLocal() as db:
            await cost_estimator.record_spend(
                db,
                user_id,
                cost_usd,
                provider=provider,
                feature=feature,
                api_key_id=api_key_id,
            )

    async def _call_provider(
        self,
        user_id: uuid.UUID,
        provider: str,
        messages: list,
        model: str,
        *,
        api_key_id: str | None,
        timeout: int,
        cancel_check: Callable[[], Awaitable[bool]] | None,
        max_tokens: int | None,
        feature: str | None = None,
    ) -> tuple[str | None, int, int, str, uuid.UUID | None]:
        """The provider call behind :meth:`get_completion`.

        Which key serves the call is known only here, so budgets of one key are
        checked here. The last item returned is that key, for recording spend.
        """
        managed = await self._is_managed(provider)
        custom_base_url: str | None = None
        custom_api_key: str | None = None
        resolved_key_id: uuid.UUID | None = None
        if provider == "openai_compatible":
            # Custom endpoints are user-owned: one endpoint per credential,
            # resolved exactly as configured. No environment fallback and no
            # provider switching.
            api_key_record = await self._resolve_api_key_record(
                user_id, provider, api_key_id
            )
            if api_key_record is None or not api_key_record.base_url:
                raise ValueError(
                    "No OpenAI-compatible endpoint is configured. "
                    "Add one in Settings > API Keys."
                )
            try:
                custom_api_key = (
                    encryption_service.decrypt(api_key_record.encrypted_key)
                    if api_key_record.encrypted_key
                    else None
                )
            except Exception as exc:
                raise ValueError(
                    "Stored endpoint credential could not be decrypted."
                ) from exc
            custom_base_url = api_key_record.base_url
            resolved_key_id = api_key_record.id
        if managed and await self._is_cloud(provider):
            # kLLM Cloud is server-owned but has its own relay, catalog and
            # approval gate: it must never touch KLLM_SERVER_URL or a user key.
            content, prompt_tokens, completion_tokens, finish_reason = (
                await self._cloud_completion(
                    model, messages, timeout=timeout, max_tokens=max_tokens
                )
            )
            return content, prompt_tokens, completion_tokens, finish_reason, None
        if managed:
            # Server-owned provider: no user key, and readiness is validated
            # against live kLLM state immediately before the call.
            await self._ensure_managed_ready(model, cancel_check=cancel_check)
            api_key = settings.KLLM_GATEWAY_API_KEY or "sk-kllm-local"
        elif provider == "openai_compatible":
            # Some local OpenAI-compatible servers accept an empty key. LiteLLM
            # still requires a value, so use a non-secret placeholder.
            api_key = custom_api_key or "sk-no-key"
        else:
            if (
                type(self)._resolve_api_key is _DEFAULT_RESOLVE_API_KEY
                and "_resolve_api_key" not in self.__dict__
            ):
                resolved_key_id, api_key = await self._resolve_api_key_with_id(
                    user_id, provider, api_key_id
                )
            else:
                api_key = await self._resolve_api_key(user_id, provider, api_key_id)
            if not api_key:
                raise ValueError(
                    f"No valid API key found for provider '{provider}'. "
                    f"Please add an API key in Settings > API Keys."
                )

        if resolved_key_id is not None:
            await self._check_budget(user_id, provider, feature, resolved_key_id)

        model_to_use, _ = self._resolve_model(provider, model)

        display_model = model
        if model_to_use.startswith("nvidia_nim/"):
            display_model = model_to_use[len("nvidia_nim/") :]
        elif model_to_use.startswith("openai/") and (
            provider in {"ollama_cloud", "trustedrouter", "aiapi-network"} or managed
        ):
            display_model = model_to_use[len("openai/") :]

        # Determine custom base URL for cloud providers
        api_base = None
        if managed:
            api_base = f"{settings.KLLM_SERVER_URL.rstrip('/')}/v1"
        elif provider == "openai_compatible":
            api_base = custom_base_url
        elif provider == "ollama_cloud":
            api_base = "https://ollama.com/v1"
        elif provider == "trustedrouter":
            api_base = TRUSTEDROUTER_API_BASE
        elif provider == "aiapi-network":
            api_base = AIAPI_NETWORK_API_BASE

        try:
            # Removed asyncio.wait_for to ensure the system waits as long as needed
            # for the AI to complete its response without failing due to artificial limits.
            request_kwargs: dict = {}
            if provider == "trustedrouter":
                request_kwargs["extra_headers"] = dict(TRUSTEDROUTER_APP_HEADERS)
            elif provider == "aiapi-network":
                request_kwargs["client"] = aiapi_network_client(api_key)
            if max_tokens is not None and max_tokens > 0:
                request_kwargs["max_tokens"] = int(max_tokens)
            # One bounded call: the configured ceiling applies to the provider
            # library itself (so it can cancel in-flight work) *and* to this
            # await (so a library that ignores its own timeout still cannot
            # hold the caller forever). Covers the first attempt, every bounded
            # repair and every evidence pass, because all of them arrive here.
            effective_timeout = provider_timeout_seconds()
            if timeout is not None:
                try:
                    effective_timeout = min(effective_timeout, float(timeout))
                except (TypeError, ValueError):
                    pass

            async def _invoke(**invoke_kwargs: Any) -> Any:
                try:
                    return await asyncio.wait_for(
                        acompletion(
                            model=model_to_use,
                            messages=messages,
                            api_key=api_key,
                            api_base=api_base,
                            num_retries=1 if managed else 2,
                            timeout=effective_timeout,
                            **invoke_kwargs,
                        ),
                        timeout=effective_timeout,
                    )
                except asyncio.CancelledError:
                    # User cancellation / worker shutdown is never a provider
                    # timeout: it propagates untouched.
                    raise
                except Exception as exc:
                    if _is_timeout_exception(exc):
                        raise ProviderCallTimeoutError(
                            f"Provider {provider}/{display_model} exceeded the "
                            f"configured time budget ({effective_timeout:g}s)."
                        ) from exc
                    raise

            response = await _invoke(**request_kwargs)

            if isinstance(response, dict):
                logger.warning(
                    "litellm returned dict for %s (keys suppressed)", display_model
                )
                raise RuntimeError(  # noqa: TRY004
                    "LLM provider returned an error response for "
                    f"'{display_model}'. Please try again later."
                )

            if (
                response
                and hasattr(response, "choices")
                and response.choices
                and response.choices[0].message
            ):
                content = response.choices[0].message.content
                input_tokens = 0
                output_tokens = 0
                if hasattr(response, "usage") and response.usage:
                    input_tokens = getattr(response.usage, "prompt_tokens", 0) or 0
                    output_tokens = getattr(response.usage, "completion_tokens", 0) or 0
                finish_reason = ""
                try:
                    raw_reason = getattr(response.choices[0], "finish_reason", None)
                except (AttributeError, IndexError, TypeError):
                    raw_reason = None
                finish_reason = normalize_finish_reason(raw_reason)
                if resolved_key_id is not None:
                    await self._mark_api_key_used(resolved_key_id)
                return (
                    content,
                    input_tokens,
                    output_tokens,
                    finish_reason,
                    resolved_key_id,
                )
            return None, 0, 0, "", resolved_key_id

        except TimeoutError as exc:
            # Defensive: a timeout that escaped the bounded invocation above is
            # still a provider timeout, not an ordinary failure.
            raise ProviderCallTimeoutError(
                f"Provider {provider}/{display_model} exceeded the configured "
                f"time budget ({provider_timeout_seconds():.0f}s)."
            ) from exc
        except Exception as e:
            if isinstance(e, ProviderCallTimeoutError):
                # The typed budget error must reach the caller untouched, so it
                # can be classified as a timeout instead of a generic failure.
                raise
            error_str = str(e).lower()
            if managed:
                raise RuntimeError(self._managed_error_message(e, display_model)) from e
            if (
                "overloaded" in error_str
                or "503" in error_str
                or "busy" in error_str
                or "capacity" in error_str
            ):
                raise RuntimeError(
                    f"Provider server is temporarily overloaded for '{display_model}'. "
                    f"The API is experiencing high traffic. Please try again in a moment."
                ) from e
            elif "429" in error_str or "rate" in error_str or "quota" in error_str:
                raise RuntimeError(
                    f"Rate limit exceeded for model '{display_model}'. "
                    f"Please wait a moment and try again."
                ) from e
            elif "401" in error_str or "unauthorized" in error_str:
                raise RuntimeError(
                    f"Invalid API key for {provider}. "
                    f"Please update your API key in Settings > API Keys."
                ) from e
            elif "403" in error_str or "forbidden" in error_str:
                raise RuntimeError(
                    f"API access denied for model '{display_model}'. "
                    f"Your API key may not have the required permissions."
                ) from e
            elif "404" in error_str or "not found" in error_str:
                raise RuntimeError(
                    f"Model '{display_model}' not found or deprecated by the provider. "
                    f"Please check your provider settings."
                ) from e
            elif (
                "410" in error_str
                or "end of life" in error_str
                or "gone" in error_str
                or "removed" in error_str
            ):
                raise RuntimeError(
                    f"Model '{display_model}' has reached its end of life and is no longer available from the provider. "
                    f"Please select a different model."
                ) from e
            elif "timeout" in error_str:
                raise RuntimeError(
                    f"AI provider timed out for '{display_model}'. "
                    f"Please try again later."
                ) from e
            elif "connection" in error_str or "connect" in error_str:
                raise RuntimeError(
                    f"Unable to connect to AI provider '{provider}'. "
                    f"Please check your network connection."
                ) from e
            else:
                raise RuntimeError(
                    f"AI provider error for '{display_model}'. Please try again later."
                ) from e

    async def _is_managed(self, provider: str) -> bool:
        """True for server-owned providers (kLLM), which never use user keys."""
        try:
            async with AsyncSessionLocal() as db:
                from app.services.provider_registry import provider_registry_service

                row = await provider_registry_service.get_by_identifier(db, provider)
                if row is not None:
                    return bool(row.is_managed)
        except Exception as exc:
            logger.warning("Managed-provider lookup failed: %s", type(exc).__name__)
        return provider.lower() == "kllm"

    async def _is_cloud(self, provider: str) -> bool:
        """True when provider is the independent kLLM Cloud provider."""
        if provider.lower() in ("kllm-cloud", "kllm_cloud"):
            return True
        try:
            async with AsyncSessionLocal() as db:
                from app.services.provider_registry import provider_registry_service

                row = await provider_registry_service.get_by_identifier(db, provider)
                return bool(
                    row is not None
                    and row.is_managed
                    and row.slug == "kllm-cloud"
                )
        except Exception as exc:
            logger.warning("Cloud-provider lookup failed: %s", type(exc).__name__)
        return False

    async def _cloud_completion(
        self,
        model: str,
        messages: list[dict[str, Any]],
        *,
        timeout: float | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        surface: str = "review",
    ) -> tuple[str, int, int, str]:
        """Non-streaming kLLM Cloud call behind the shared approval gate.

        Returns (content, prompt_tokens, completion_tokens, finish_reason): the
        caller needs the provider's stop reason to tell a finished answer from
        one the output limit cut short.
        """
        from app.ai import kllm_cloud_client
        from app.services import kllm_cloud_service

        # The namespaced key is Revora's routing identity; the relay only ever
        # accepts the bare canonical id. Normalize here so an internal caller
        # cannot leak the prefix upstream.
        model_id = kllm_cloud_service.model_id_from_key(model) or model
        try:
            async with AsyncSessionLocal() as db:
                await kllm_cloud_service.ensure_model_ready(
                    db, model_id, surface=surface
                )
        except kllm_cloud_service.KllmCloudError as exc:
            raise ManagedModelError(
                exc.message, exc.reason_code or "kllm_cloud_error"
            ) from exc
        result = await kllm_cloud_client.kllm_cloud_client.complete(
            model_id,
            messages,
            max_tokens=max_tokens,
            temperature=temperature,
            timeout=float(timeout) if timeout else None,
        )
        return (
            result.content,
            result.prompt_tokens,
            result.completion_tokens,
            str(getattr(result, "finish_reason", "") or "").lower(),
        )

    def _managed_error_message(self, error: Exception, display_model: str) -> str:
        """Map managed kLLM errors to safe, user-facing messages.

        Never surface raw upstream payloads, account names, URLs, or credentials.
        """
        error_str = str(error).lower()
        if "401" in error_str or "403" in error_str or "unauthorized" in error_str:
            return (
                "kLLM rejected the server credentials. "
                "Check KLLM_GATEWAY_API_KEY in the backend environment."
            )
        if "404" in error_str or "not found" in error_str:
            return (
                f"Model '{display_model}' was not found in kLLM. "
                "Refresh the dashboard and select a loaded model."
            )
        if (
            "overloaded" in error_str
            or "503" in error_str
            or "busy" in error_str
            or "capacity" in error_str
            or "429" in error_str
            or "rate" in error_str
        ):
            return (
                f"kLLM is busy or at capacity for '{display_model}'. "
                "Please try again in a moment."
            )
        if "timeout" in error_str or "timed out" in error_str:
            return f"kLLM timed out while serving '{display_model}'."
        if "connection" in error_str or "connect" in error_str:
            return (
                "Unable to connect to kLLM. Ensure the kLLM relay is "
                "running and KLLM_SERVER_URL is correct."
            )
        return f"kLLM error while serving '{display_model}'. Please try again later."

    async def complete_managed(
        self,
        model: str,
        messages: list[dict[str, Any]],
        *,
        user_id: uuid.UUID,
        feature: str | None = None,
        max_tokens: int = 1024,
        temperature: float | None = None,
        reasoning_effort: str | None = None,
        timeout: float | None = None,
    ) -> tuple[str, int, int, str | None]:
        """Non-streaming completion via the direct kLLM relay client.

        The kLLM Chat pathway deliberately bypasses LiteLLM: kLLM already
        speaks the OpenAI protocol and LiteLLM rejects relay-supported
        parameters such as ``reasoning_effort`` before any HTTP request.
        The caller must validate readiness with kllm_service.ensure_model_ready()
        immediately before calling; this method never autoloads.
        """
        await self._check_budget(user_id, KLLM_SLUG, feature)
        result = await kllm_client.kllm_chat_client.complete(
            model,
            messages,
            max_tokens=max_tokens,
            temperature=temperature,
            reasoning_effort=reasoning_effort,
            timeout=timeout,
        )
        await self._record_spend(
            user_id,
            KLLM_SLUG,
            feature,
            result.prompt_tokens,
            result.completion_tokens,
        )
        # The provider finish reason is returned, never inferred: the endpoint
        # must not report a clean stop for a length/filter termination.
        return (
            result.content,
            result.prompt_tokens,
            result.completion_tokens,
            getattr(result, "finish_reason", None),
        )

    def stream_managed_completion(
        self,
        model: str,
        messages: list[dict[str, Any]],
        *,
        user_id: uuid.UUID | str,
        feature: str | None = None,
        max_tokens: int = 1024,
        temperature: float | None = None,
        reasoning_effort: str | None = None,
    ) -> AsyncIterator[kllm_client.ContentDelta | kllm_client.StreamMeta]:
        """Stream normalized kLLM events via the direct relay client.

        Yields ``ContentDelta`` (a ``str`` subclass) for text and ``StreamMeta``
        for presence-gated metadata (usage, timings, neutral status, done).
        Existing string-only consumers keep working unchanged. The caller must
        validate readiness first; this method never autoloads or persists data.
        """
        stream = kllm_client.kllm_chat_client.stream(
            model,
            messages,
            max_tokens=max_tokens,
            temperature=temperature,
            reasoning_effort=reasoning_effort,
        )
        return self._stream_within_budget(stream, user_id, KLLM_SLUG, feature)

    async def complete_cloud(
        self,
        model: str,
        messages: list[dict[str, Any]],
        *,
        user_id: uuid.UUID,
        feature: str | None = None,
        max_tokens: int = 1024,
        temperature: float | None = None,
        timeout: float | None = None,
    ) -> tuple[str, int, int, str | None]:
        """Non-streaming completion via the independent kLLM Cloud relay.

        ``model`` is the bare canonical relay id (the namespaced cloud key is
        resolved by the caller). The caller must validate availability with
        kllm_cloud_service.ensure_model_ready() first; this never autoloads.
        """
        from app.ai import kllm_cloud_client

        await self._check_budget(user_id, CLOUD_PROVIDER_SLUG, feature)
        result = await kllm_cloud_client.kllm_cloud_client.complete(
            model,
            messages,
            max_tokens=max_tokens,
            temperature=temperature,
            timeout=timeout,
        )
        await self._record_spend(
            user_id,
            CLOUD_PROVIDER_SLUG,
            feature,
            result.prompt_tokens,
            result.completion_tokens,
        )
        return (
            result.content,
            result.prompt_tokens,
            result.completion_tokens,
            getattr(result, "finish_reason", None),
        )

    def stream_cloud_completion(
        self,
        model: str,
        messages: list[dict[str, Any]],
        *,
        user_id: uuid.UUID,
        feature: str | None = None,
        max_tokens: int = 1024,
        temperature: float | None = None,
        request_id: str | None = None,
    ) -> AsyncIterator[Any]:
        """Stream normalized kLLM Cloud events, same contract as kLLM."""
        from app.ai import kllm_cloud_client

        stream = kllm_cloud_client.kllm_cloud_client.stream(
            model,
            messages,
            max_tokens=max_tokens,
            temperature=temperature,
            request_id=request_id,
        )
        return self._stream_within_budget(stream, user_id, CLOUD_PROVIDER_SLUG, feature)

    async def _stream_within_budget(
        self,
        stream: AsyncIterator[Any],
        user_id: uuid.UUID | str,
        provider: str,
        feature: str | None,
    ) -> AsyncIterator[Any]:
        """Check budgets before the first item and charge usage as it arrives.

        Spend is recorded before the usage frame is passed on, because a client
        that disconnects closes this generator and nothing after the ``yield``
        would run. Usage frames are running totals, so only the increase since
        the previous frame is charged.
        """
        # stream_chat_sse identifies the user by string.
        user_id = uuid.UUID(str(user_id))
        await self._check_budget(user_id, provider, feature)
        charged_input = charged_output = 0
        async for item in stream:
            if isinstance(item, kllm_client.StreamMeta) and item.kind == "usage":
                input_tokens = max(charged_input, item.data.get("prompt_tokens") or 0)
                output_tokens = max(
                    charged_output, item.data.get("completion_tokens") or 0
                )
                await self._record_spend(
                    user_id,
                    provider,
                    feature,
                    input_tokens - charged_input,
                    output_tokens - charged_output,
                )
                charged_input, charged_output = input_tokens, output_tokens
            yield item

    async def _ensure_managed_ready(
        self,
        model: str,
        *,
        cancel_check: Callable[[], Awaitable[bool]] | None = None,
    ) -> None:
        """Wait for genuine kLLM readiness before inference.

        A ready model returns immediately. An unloaded model is loaded only
        when the administrator approved that exact model for review-demand
        loading; otherwise this fails without substituting another model.
        The cancellation callback is forwarded into the readiness wait so a
        cancelled review cannot remain parked until the load timeout.
        """
        from app.services import kllm_autoload
        from app.services.kllm_service import KllmError

        try:
            async with AsyncSessionLocal() as db:
                await kllm_autoload.ensure_model_ready_with_autoload(
                    db,
                    model,
                    cancel_check=cancel_check,
                )
        except KllmError as exc:
            raise ManagedModelError(
                exc.message, exc.reason_code or "kllm_error"
            ) from exc

    async def _resolve_api_key_record(
        self,
        user_id: uuid.UUID,
        provider: str,
        api_key_id: str | None = None,
    ):
        """Resolve the credential row holding endpoint metadata.

        Custom endpoints live in the existing api_keys table; there is no
        parallel endpoint store. Exactly one selected/top valid credential is
        returned, scoped to the caller, with no fallback to another row.
        """
        async with AsyncSessionLocal() as db:
            if api_key_id:
                try:
                    key_uuid = uuid.UUID(api_key_id)
                except (TypeError, ValueError):
                    return None
                record = await api_key_service.get_by_id(db, key_uuid)
                if (
                    record is None
                    or record.user_id != user_id
                    or record.provider != provider
                    or not record.is_valid
                    or not record.is_enabled
                ):
                    return None
                return record
            return await api_key_service.get_usable_key(db, user_id, provider)

    async def _mark_api_key_used(self, key_id: uuid.UUID) -> None:
        try:
            async with AsyncSessionLocal() as db:
                await api_key_service.mark_last_used(db, key_id)
        except Exception as exc:
            logger.warning(
                "Failed to update last_used_at for api_key_id=%s: %s",
                key_id,
                exc,
            )

    async def _resolve_api_key_with_id(
        self,
        user_id: uuid.UUID,
        provider: str,
        api_key_id: str | None = None,
    ) -> tuple[uuid.UUID | None, str | None]:
        """Resolve API key and its database ID from the database only.

        When api_key_id is provided (MODE 1), ONLY that specific key is used.
        When api_key_id is None (MODE 2), the first valid key for the provider is used.

        No environment variable fallback — env keys are handled by resolve_provider_config().
        """
        try:
            async with AsyncSessionLocal() as db:
                if api_key_id:
                    logger.info("Resolving API key by id")
                    from app.core.security import encryption_service

                    try:
                        key_uuid = (
                            api_key_id
                            if isinstance(api_key_id, uuid.UUID)
                            else uuid.UUID(api_key_id)
                        )
                    except (TypeError, ValueError):
                        logger.warning("Invalid API key ID format")
                        return None, None

                    db_key = await api_key_service.get_by_id(db, key_uuid)
                    if (
                        db_key
                        and db_key.user_id == user_id
                        and db_key.is_valid
                        and db_key.is_enabled
                    ):
                        decrypted = encryption_service.decrypt(db_key.encrypted_key)
                        logger.info(
                            f"Resolved API key by id: {db_key.label} "
                            f"(provider={db_key.provider})"
                        )
                        return db_key.id, decrypted
                    logger.warning("API key not found or not valid for user")
                    return None, None
                else:
                    logger.info(
                        f"Resolving API key by provider={provider} for user={user_id}"
                    )
                    all_keys = await api_key_service.get_all_decrypted_keys(
                        db, user_id, provider
                    )
                    if all_keys:
                        key_id, key_value = all_keys[0]
                        logger.info(
                            f"Resolved API key: id={key_id} "
                            f"(provider={provider}, {len(all_keys)} total keys)"
                        )
                        return key_id, key_value
                    logger.warning(
                        f"No API key found for provider={provider}, user={user_id}"
                    )
                    return None, None
        except Exception as e:
            logger.warning(f"Failed to resolve API key from database: {e}")
            return None, None

    async def _resolve_api_key(
        self,
        user_id: uuid.UUID,
        provider: str,
        api_key_id: str | None = None,
    ) -> str | None:
        """Resolve API key from database only.

        When api_key_id is provided (MODE 1), ONLY that specific key is used.
        When api_key_id is None (MODE 2), the first valid key for the provider is used.

        No environment variable fallback — env keys are handled by resolve_provider_config().
        """
        _, key_value = await self._resolve_api_key_with_id(
            user_id, provider, api_key_id
        )
        return key_value

    async def get_provider_keys_for_user(
        self,
        user_id: uuid.UUID,
        provider: str,
    ) -> list:
        """Get all decrypted API keys for a provider (MODE 2 provider discovery).

        No environment variable fallback.
        """
        try:
            async with AsyncSessionLocal() as db:
                db_keys = await api_key_service.get_all_decrypted_keys(
                    db, user_id, provider
                )
                if db_keys:
                    return db_keys
        except Exception as e:
            logger.warning(f"Failed to get API keys from database: {e}")
        return []

    def _resolve_model(self, provider: str, model: str):
        """Resolve model name through Canonical Model Registry.

        Args:
            provider: Provider name.
            model: Model name to resolve (must be provided by caller).

        Returns:
            Tuple of (litellm_model_name, canonical_model_or_None)
        """
        if not model:
            raise ValueError(f"Model must be specified for provider '{provider}'")

        canonical_model = canonical_registry.resolve(provider, model)
        if canonical_model:
            return canonical_model.litellm_model_name, canonical_model

        # kLLM and user-configured endpoints are OpenAI-compatible (`/v1`),
        # so LiteLLM uses the openai adapter with an explicit api_base.
        if provider.lower() in {"kllm", "openai_compatible"}:
            return f"openai/{model.removeprefix('openai/')}", None

        if provider == "anthropic" and not model.startswith("anthropic/"):
            model = f"anthropic/{model}"
        elif provider == "gemini" and not model.startswith("gemini/"):
            model = f"gemini/{model}"
        elif provider == "deepseek" and not model.startswith("deepseek/"):
            model = f"deepseek/{model}"
        elif provider == "groq" and not model.startswith("groq/"):
            model = f"groq/{model}"
        elif provider == "grok" and not model.startswith("xai/"):
            model = f"xai/{model}"
        elif provider == "nvidia" and not model.startswith("nvidia_nim/"):
            model = f"nvidia_nim/{model}"
        elif provider == "openrouter" and not model.startswith("openrouter/"):
            model = f"openrouter/{model}"
        elif provider == "mistral" and not model.startswith("mistral/"):
            model = f"mistral/{model}"
        elif provider == "ollama_cloud":
            model = model.removeprefix("ollama/")
            if not model.startswith("openai/"):
                model = f"openai/{model}"
        elif provider == "aiapi-network":
            model = f"openai/{model.removeprefix('openai/')}"
        elif provider == "trustedrouter":
            # Always prefixed: TrustedRouter's own ids may start with
            # ``openai/`` (openai/gpt-5.5), and LiteLLM drops the first one.
            model = f"openai/{model}"
        elif provider == "cohere":
            model = model.removeprefix("cohere/")
            if not model.startswith("cohere_chat/"):
                model = f"cohere_chat/{model}"

        return model, None


_DEFAULT_RESOLVE_API_KEY = LLMService._resolve_api_key
llm_service = LLMService()
