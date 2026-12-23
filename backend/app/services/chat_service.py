"""Temporary kLLM chat orchestration.

This module enforces chat-specific limits and provides SSE streaming without
persisting prompts, responses, or chat metadata.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections import deque
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from time import monotonic
from typing import Any
from uuid import uuid4

from fastapi import HTTPException, Request

from app.ai.kllm_client import StreamMeta
from app.ai.llm import BudgetExceededError, llm_service
from app.core.config import settings
from app.core.stream_diagnostics import (
    EVENT_CHAT_STREAM_END,
    OUTCOME_CANCELLED,
    OUTCOME_CLIENT_DISCONNECT,
    OUTCOME_COMPLETED,
    OUTCOME_ERROR,
    OUTCOME_TIMEOUT_IDLE,
    OUTCOME_TIMEOUT_PREFILL,
    OUTCOME_TIMEOUT_TOTAL,
    OUTCOME_UPSTREAM_EOF_NO_TERMINAL,
)
from app.core.stream_diagnostics import emit as emit_stream_diagnostic
from app.security.content_guard import sanitize_input
from app.services.kllm_service import KllmError
from app.services.usage_recorder import StreamUsageSnapshot

logger = logging.getLogger(__name__)

# Fixed fallbacks, used only when the selected model's context window is unknown.
MAX_MESSAGES = 20
MAX_CONTEXT_CHARS = 240_000
# Provider-independent conversation ceilings. A model with a large window may
# receive the whole conversation, never more than this.
MAX_CONTEXT_MESSAGES_GLOBAL = 200
MAX_CONTEXT_CHARS_GLOBAL = 1_200_000
# Safety ceiling for a single message payload. Real capacity is further bounded by
# the selected model context window and gateway/runtime limits.
MAX_MESSAGE_CHARS = 200_000
# Wire ceiling: one per-chat history holds at most MAX_CONTEXT_MESSAGES_GLOBAL
# turns, so a client can never send a conversation the store could not hold.
MAX_REQUEST_MESSAGES = MAX_CONTEXT_MESSAGES_GLOBAL
MAX_REQUEST_CHARS = MAX_CONTEXT_CHARS_GLOBAL
# Output budget is derived from the resolved model context window instead of a
# flat small default. The ceiling is bounded: a 128K/256K model still gets a
# generous but finite generation budget, and reasoning effort (which shares the
# same budget in the relay) cannot consume an unbounded amount.
MAX_OUTPUT_TOKENS = 16_384
DEFAULT_OUTPUT_TOKENS = 4_096  # conservative fallback when context is unknown
MIN_OUTPUT_TOKENS = 1_024      # target floor, never forced past remaining context
OUTPUT_CONTEXT_RESERVE = 2_048  # headroom for KV cache / concurrent slots
CHARS_PER_TOKEN_ESTIMATE = 4    # documented approximation, not an exact count
# Conservative characters-per-token used to fit a prompt to a real window.
# The relay budgets roughly ``len(body) / 3.2``, so 3 cannot over-admit.
CHARS_PER_TOKEN_FIT = 3
# Smallest prompt allowance considered useful. A client-supplied max_tokens is
# clamped so at least this much input still fits, instead of collapsing a real
# conversation to a one-character prompt.
MIN_INPUT_TOKENS = 512
# Outbound-only marker inserted when one turn is too large for the window. The
# stored message is never modified; exactly one marker is created per request,
# so it can never accumulate across turns.
CLIP_MARKER = "\n\n[... clipped to fit the model context ...]\n\n"
# Share of the room given to the beginning of an oversized turn. The beginning
# carries the instruction/question, so it keeps the larger share.
CLIP_HEAD_SHARE = 0.6
# Reported when a stream ended cleanly without ever signalling a terminal
# completion reason: the answer may be incomplete and must not read as "stop".
INCOMPLETE_FINISH_REASON = "incomplete"
RATE_LIMIT_REQUESTS = 20
RATE_LIMIT_WINDOW_SECONDS = 60
# Generic refusal for both a duplicate chat and the per-user cap. The client
# never learns which one fired, but the wording still tells it to stop the
# running answer.
CHAT_BUSY_MESSAGE = (
    "A response is already being generated. Stop it before sending another message."
)
FIRST_TOKEN_TIMEOUT_SECONDS = 90
IDLE_TIMEOUT_SECONDS = 60
TOTAL_TIMEOUT_SECONDS = 600

STREAM_HEADERS = {
    # `no-transform` is required for live streaming: the reverse proxy in front
    # of the app compresses text/event-stream responses, and zlib buffers small
    # SSE frames until the stream ends, so the browser only sees the answer at
    # completion. This directive makes intermediaries forward frames untouched.
    "Cache-Control": "no-store, no-transform",
    "Connection": "keep-alive",
    "X-Accel-Buffering": "no",
}


@dataclass
class _UserRateState:
    hits: deque[float]


# One admitted generation, owned by exactly one user request.
# ``chat_id`` is the optional client chat identifier: when present it makes
# the lease single-flight for that chat, when absent two anonymous chats of
# the same user are allowed (backward compatible with older clients).
@dataclass(frozen=True)
class ChatLease:
    lease_id: str
    user_id: str
    chat_id: str | None
    expires_at: float


_rate_state: dict[str, _UserRateState] = {}
_rate_lock = asyncio.Lock()
# Owner-scoped lease registry. A lease is keyed by its opaque id and indexed
# per user, so a release can only ever free the exact generation that took
# it: a late callback from a stopped stream can never clear a newer stream.
_chat_leases: dict[str, ChatLease] = {}
_user_leases: dict[str, set[str]] = {}


def reset_chat_runtime_state() -> None:
    """Test-only helper to clear in-process rate and lease state."""
    _rate_state.clear()
    _chat_leases.clear()
    _user_leases.clear()


def estimate_input_tokens(messages: list[dict[str, str]]) -> int:
    """Approximate the trimmed prompt size in tokens.

    No tokenizer is available in this pathway. The same conservative
    ``CHARS_PER_TOKEN_FIT`` ratio that fits the prompt is used here, so the
    fitted prompt, the permitted output and the safety headroom are expressed
    in one unit and cannot silently over-commit the window.
    """
    chars = sum(len(str(msg.get("content") or "")) for msg in messages)
    return (chars + CHARS_PER_TOKEN_FIT - 1) // CHARS_PER_TOKEN_FIT


def resolve_max_tokens(
    requested: int | None,
    context_window: int | None,
    messages: list[dict[str, str]],
) -> int:
    """Resolve a bounded, context-aware generation budget.

    An explicit ``requested`` value is honoured but clamped to the safe remaining
    context, the output reserve and the global ceiling. With no override, the
    target is the smaller of the conservative default and the window reserve.
    Every bound is computed with the same chars/token ratio used to fit the
    prompt, so prompt + output + headroom can never exceed the window.
    """
    if not context_window or context_window <= 0:
        target = requested if requested is not None else DEFAULT_OUTPUT_TOKENS
        return max(1, min(target, MAX_OUTPUT_TOKENS))

    input_tokens = estimate_input_tokens(messages)
    headroom = output_safety_headroom(context_window)
    remaining = context_window - input_tokens - headroom
    reserve = output_reserve_for_window(requested, context_window)
    target = requested if requested is not None else min(DEFAULT_OUTPUT_TOKENS, reserve)
    allowed = min(target, reserve, max(1, remaining))
    return max(1, min(allowed, MAX_OUTPUT_TOKENS))


def safe_chat_error(
    exc: Exception,
    *,
    display_model: str | None = None,
    provider_label: str = "kLLM",
) -> tuple[str, str]:
    if isinstance(exc, HTTPException):
        detail = exc.detail if isinstance(exc.detail, str) else "Chat request failed."
        return "chat_error", detail
    if isinstance(exc, KllmError):
        return exc.reason_code or "kllm_error", exc.message
    if isinstance(exc, BudgetExceededError):
        return exc.reason_code, str(exc)
    if isinstance(exc, asyncio.TimeoutError):
        model_text = f" for '{display_model}'" if display_model else ""
        return "timeout", f"{provider_label} timed out while serving{model_text}."
    if provider_label != "kLLM":
        # Cloud failures never borrow the local kLLM wording or its hints.
        model_text = f" for '{display_model}'" if display_model else ""
        return (
            "kllm_cloud_error",
            f"{provider_label} could not complete the request{model_text}. "
            "Please try again later.",
        )
    message = llm_service._managed_error_message(exc, display_model or "model")
    lower = message.lower()
    if "busy" in lower or "capacity" in lower:
        return "kllm_busy", message
    if "timed out" in lower or "timeout" in lower:
        return "timeout", message
    if "connect" in lower:
        return "kllm_unavailable", message
    if "not found" in lower:
        return "model_not_found", message
    if "credentials" in lower:
        return "kllm_auth_error", message
    return "kllm_error", message


def _drop_lease(lease_id: str) -> None:
    lease = _chat_leases.pop(lease_id, None)
    if lease is None:
        return
    owned = _user_leases.get(lease.user_id)
    if owned is not None:
        owned.discard(lease_id)
        if not owned:
            _user_leases.pop(lease.user_id, None)


def _reap_expired_leases(now: float) -> int:
    expired = [
        lease_id
        for lease_id, lease in _chat_leases.items()
        if lease.expires_at <= now
    ]
    for lease_id in expired:
        _drop_lease(lease_id)
    return len(expired)


async def acquire_chat_lease(user_id: str, chat_id: str | None = None) -> ChatLease:
    """Admit one generation for ``user_id``, or raise the generic 429.

    Admission is bounded: a duplicate ``chat_id`` of the same user is refused,
    and so is any request beyond the configured per-user concurrency cap. The
    cap is per user, so two users can always run their own chats in parallel.
    """
    now = monotonic()
    # Expired leases are recovered lazily, so a crashed worker can never keep
    # capacity reserved for longer than the configured TTL.
    _reap_expired_leases(now)
    owned = _user_leases.get(user_id)
    if owned:
        if chat_id is not None:
            for lease_id in owned:
                if _chat_leases[lease_id].chat_id == chat_id:
                    raise HTTPException(status_code=429, detail=CHAT_BUSY_MESSAGE)
        if len(owned) >= settings.CHAT_MAX_CONCURRENT_REQUESTS_PER_USER:
            raise HTTPException(status_code=429, detail=CHAT_BUSY_MESSAGE)
    lease = ChatLease(
        lease_id=uuid4().hex,
        user_id=user_id,
        chat_id=chat_id,
        expires_at=now + settings.CHAT_LEASE_TTL_SECONDS,
    )
    _chat_leases[lease.lease_id] = lease
    _user_leases.setdefault(user_id, set()).add(lease.lease_id)
    return lease


async def touch_chat_lease(lease: ChatLease) -> bool:
    """Extend a live lease, but only when it is still the current one."""
    current = _chat_leases.get(lease.lease_id)
    if current != lease:
        return False
    _chat_leases[lease.lease_id] = ChatLease(
        lease_id=lease.lease_id,
        user_id=lease.user_id,
        chat_id=lease.chat_id,
        expires_at=monotonic() + settings.CHAT_LEASE_TTL_SECONDS,
    )
    return True


async def release_chat_lease(lease: ChatLease) -> bool:
    """Release ``lease`` only when this request still owns it.

    Owner-scoped and idempotent: a missing, expired, superseded or foreign
    lease is a no-op, so duplicate cleanup can never free a newer generation.
    """
    current = _chat_leases.get(lease.lease_id)
    if current is None:
        return False
    if current.user_id != lease.user_id or current.chat_id != lease.chat_id:
        return False
    _drop_lease(lease.lease_id)
    return True


async def reap_expired_chat_leases(now: float | None = None) -> int:
    """Drop every lease past its expiry; returns how many were recovered."""
    return _reap_expired_leases(monotonic() if now is None else now)


async def release_chat_single_flight(user_id: str) -> int:
    """Deprecated best-effort cleanup: release every lease of one user."""
    released = 0
    for lease_id in list(_user_leases.get(user_id, ())):
        _drop_lease(lease_id)
        released += 1
    return released


def _prune_rate_state(now: float) -> None:
    stale_before = now - (RATE_LIMIT_WINDOW_SECONDS * 2)
    for uid, item in list(_rate_state.items()):
        if uid in _user_leases:
            continue
        if not item.hits or item.hits[-1] < stale_before:
            _rate_state.pop(uid, None)


async def enforce_chat_limits(user_id: str, chat_id: str | None = None) -> ChatLease:
    """Apply the per-user rate limit, then admit one leased generation."""
    now = monotonic()
    async with _rate_lock:
        state = _rate_state.get(user_id)
        if state is None:
            state = _UserRateState(hits=deque())
            _rate_state[user_id] = state
        window_start = now - RATE_LIMIT_WINDOW_SECONDS
        while state.hits and state.hits[0] < window_start:
            state.hits.popleft()
        if len(state.hits) >= RATE_LIMIT_REQUESTS:
            raise HTTPException(
                status_code=429,
                detail="You're sending messages too quickly. Please wait a moment and try again.",
            )
    # The lease is taken before the rate hit is recorded, so a request refused
    # for concurrency does not consume the user's rate budget.
    lease = await acquire_chat_lease(user_id, chat_id)
    async with _rate_lock:
        _rate_state.setdefault(user_id, _UserRateState(hits=deque())).hits.append(now)
    _prune_rate_state(now)
    return lease


def output_safety_headroom(context_window: int | None) -> int:
    """Headroom kept free for provider overhead and estimator error."""
    if not context_window or context_window <= 0:
        return OUTPUT_CONTEXT_RESERVE
    # A tiny window cannot afford the full reserve or nothing would be left.
    if context_window < OUTPUT_CONTEXT_RESERVE * 4:
        return min(OUTPUT_CONTEXT_RESERVE, max(0, int(context_window) // 4))
    return OUTPUT_CONTEXT_RESERVE


def max_output_tokens_for_window(context_window: int | None) -> int:
    """Largest generation budget that still leaves a usable prompt allowance."""
    if not context_window or context_window <= 0:
        return MAX_OUTPUT_TOKENS
    room = int(context_window) - output_safety_headroom(context_window) - MIN_INPUT_TOKENS
    return max(1, min(room, MAX_OUTPUT_TOKENS))


def clamp_requested_max_tokens(
    requested: int | None, context_window: int | None
) -> int | None:
    """Clamp a client override so a real prompt still fits next to it."""
    if requested is None:
        return None
    return max(1, min(int(requested), max_output_tokens_for_window(context_window)))


def clip_to_budget(content: str, max_chars: int) -> str:
    """Clip one oversized turn, keeping its beginning and its end.

    Blindly keeping the tail of a large newest turn drops the instruction and
    leaves the model answering an anonymous excerpt. The beginning therefore
    keeps the larger share, and the end is kept as well because pasted code and
    error output usually finish with the part being asked about. The marker is
    outbound-only, so stored history is never rewritten, and exactly one marker
    is present even when the source already contained one.
    """
    if max_chars <= len(CLIP_MARKER) + 8:
        # Too small for a marker: keep the instruction rather than nothing.
        return content[: max(0, max_chars)]
    if len(content) <= max_chars:
        return content
    body = content.replace(CLIP_MARKER, "\n")
    room = max(1, max_chars - len(CLIP_MARKER))
    head_len = max(1, int(room * CLIP_HEAD_SHARE))
    tail_len = max(0, room - head_len)
    head = body[:head_len]
    tail = body[-tail_len:] if tail_len else ""
    return f"{head}{CLIP_MARKER}{tail}"


def context_fit_budget(
    context_window: int | None,
    requested_max_tokens: int | None = None,
) -> tuple[int, int]:
    """Return ``(max_messages, max_chars)`` for one provider request.

    The reserve for generated output is taken out of the window first, then the
    same safety headroom that bounds the generation budget, and only the
    remainder is offered to the prompt. One chars-per-token ratio is used for
    fitting and for estimating, so prompt + output + headroom add up inside the
    window instead of over-committing it.

    Without a known window the fixed legacy caps apply, so an unresolved model
    can never receive an unbounded prompt.
    """
    if not context_window or context_window <= 0:
        return MAX_MESSAGES, MAX_CONTEXT_CHARS
    reserve = output_reserve_for_window(requested_max_tokens, context_window)
    input_tokens = max(0, int(context_window) - reserve - output_safety_headroom(context_window))
    max_chars = min(MAX_CONTEXT_CHARS_GLOBAL, input_tokens * CHARS_PER_TOKEN_FIT)
    return MAX_CONTEXT_MESSAGES_GLOBAL, max(1, max_chars)


def trim_chat_context(
    messages: list[Any],
    *,
    strict_alternation: bool = False,
    context_window: int | None = None,
    requested_max_tokens: int | None = None,
) -> list[dict[str, str]]:
    """Fit a conversation to the selected model's real input budget.

    The budget comes from the ready model's own context window, so a large
    window receives the whole conversation instead of an arbitrary 20 turns.
    Whole oldest turns are dropped first; when a single turn overflows on its
    own, that turn is clipped head-and-tail (never headless) and marked, so the
    model keeps both the instruction and the end of a long paste. When the
    window is unknown the fixed legacy caps apply.

    The kLLM path keeps ``strict_alternation=False``: consecutive same-role
    turns survive, which the relay accepts. The kLLM Cloud relay behaves the
    same way; ``strict_alternation`` stays available for providers whose model
    chat templates are rendered from an alternating turn list.
    """
    max_messages, max_chars = context_fit_budget(context_window, requested_max_tokens)
    prepared: list[dict[str, str]] = []
    total_chars = 0

    for msg in reversed(messages):
        if len(prepared) >= max_messages:
            break
        role = getattr(msg, "role", None) if not isinstance(msg, dict) else msg.get("role")
        content_raw = (
            getattr(msg, "content", None) if not isinstance(msg, dict) else msg.get("content")
        )
        if role not in {"user", "assistant"}:
            continue
        content = sanitize_input(str(content_raw or "").strip())
        if not content:
            continue
        if prepared and total_chars + len(content) > max_chars:
            break
        if len(content) > max_chars:
            content = clip_to_budget(content, max_chars)
        prepared.append({"role": role, "content": content})
        total_chars += len(content)
        if total_chars >= max_chars:
            break

    prepared.reverse()
    while prepared and prepared[0]["role"] != "user":
        prepared.pop(0)
    if strict_alternation:
        prepared = _enforce_alternation(prepared, max_chars)
    return prepared


def _enforce_alternation(
    context: list[dict[str, str]], max_chars: int = MAX_CONTEXT_CHARS
) -> list[dict[str, str]]:
    """Collapse consecutive same-role turns into one, keeping strict alternation.

    The newest content is preserved by merging rather than dropping, so no user
    input is silently lost. The result starts and ends with a ``user`` turn and
    stays inside ``max_chars``.
    """
    merged: list[dict[str, str]] = []
    for message in context:
        if merged and merged[-1]["role"] == message["role"]:
            merged[-1] = {
                "role": message["role"],
                "content": f"{merged[-1]['content']}\n\n{message['content']}",
            }
        else:
            merged.append(dict(message))

    total_chars = sum(len(m["content"]) for m in merged)
    while len(merged) > 1 and total_chars > max_chars:
        removed = merged.pop(0)
        total_chars -= len(removed["content"])
    while merged and merged[0]["role"] != "user":
        total_chars -= len(merged.pop(0)["content"])
    while merged and merged[-1]["role"] != "user":
        total_chars -= len(merged.pop()["content"])
    if merged and total_chars > max_chars:
        merged[-1] = {
            "role": merged[-1]["role"],
            "content": clip_to_budget(merged[-1]["content"], max_chars),
        }
    return merged


def output_reserve_for_window(
    requested: int | None, context_window: int | None
) -> int:
    """Output budget to reserve before fitting a prompt to the window.

    Fitting the prompt first and only then deriving the generation budget would
    re-expand the budget into space the prompt already occupies, so the reserve is
    fixed up front from the request or a window-proportional default.
    """
    if requested is not None:
        # Never let an override take the whole window away from the prompt.
        return max(1, min(int(requested), max_output_tokens_for_window(context_window)))
    if not context_window or context_window <= 0:
        return DEFAULT_OUTPUT_TOKENS
    return min(MAX_OUTPUT_TOKENS, max(MIN_OUTPUT_TOKENS, context_window // 4))


def sse_event(event: dict[str, Any]) -> str:
    return f"data: {json.dumps(event, ensure_ascii=False, separators=(',', ':'))}\n\n"


async def stream_chat_sse(
    http_request: Request,
    *,
    user_id: str,
    model: str,
    messages: list[dict[str, str]],
    max_tokens: int,
    temperature: float | None,
    reasoning_effort: str | None = None,
    stream_factory: Callable[[], AsyncIterator[Any]] | None = None,
    provider_label: str = "kLLM",
    first_token_timeout: float | None = None,
    idle_timeout: float | None = None,
    total_timeout: float | None = None,
    status_interval: float | None = None,
    usage: StreamUsageSnapshot | None = None,
    request_id: str | None = None,
    feature: str | None = None,
) -> AsyncIterator[str]:
    """Stream a chat turn as SSE.

    ``first_token_timeout`` is an *absolute* prefill deadline measured from
    ``start``: relay keepalives and locally generated status events can never
    restart it. It ends as soon as the upstream produces anything other than a
    bare keepalive: a reasoning model proves the turn is being served by
    streaming its reasoning phase, which can outlast the whole budget and must
    not be reported as a prefill that never started. ``idle_timeout`` resets on
    every upstream item (content, a reasoning/status event, usage, a relay
    keepalive), so it only fires after genuine silence. ``total_timeout`` is an
    absolute ceiling that nothing can extend.
    """
    if first_token_timeout is None:
        first_token_timeout = FIRST_TOKEN_TIMEOUT_SECONDS
    if idle_timeout is None:
        idle_timeout = IDLE_TIMEOUT_SECONDS
    if total_timeout is None:
        total_timeout = TOTAL_TIMEOUT_SECONDS
    if status_interval is None:
        status_interval = 15.0
    start = monotonic()
    last_status_at = start
    _first_token_logged = False
    if settings.KLLM_CLOUD_DIAGNOSTICS:
        logger.info("cloud_chat_diag start model=%s", model)
    last_content_at = start
    last_idle_reset_at = start
    emitted = False
    # True once the upstream sent anything that is not a bare relay keepalive
    # (content, a reasoning/status event, usage, a terminal marker). The prefill
    # deadline exists to catch an upstream that never starts; a reasoning model
    # starts by streaming its reasoning phase, which can run longer than the
    # entire prefill budget. Keying the phase on content instead turned that
    # healthy turn into a `timeout_prefill` at the 90 s persistent default.
    upstream_serving = False
    finish_reason = "stop"
    terminal_seen = False
    ait = None
    # The read that is currently in flight against the upstream iterator. It is
    # kept across a wait-window expiry instead of being cancelled: cancelling
    # ``__anext__`` throws into the upstream generator and closes it, so a
    # slow-but-alive upstream would be reported as a clean end of stream.
    pending: asyncio.Future[Any] | None = None
    # Diagnostic-only counters. They never influence the stream: they record
    # what the stream already did, so a failure can be classified afterwards.
    outcome: str | None = None
    error_class: str | None = None
    error_code: str | None = None
    frames_seen = 0
    chars_emitted = 0
    first_item_ms: int | None = None
    first_token_ms: int | None = None
    last_content_ms: int | None = None
    try:
        if stream_factory is not None:
            stream = stream_factory()
        else:
            stream = llm_service.stream_managed_completion(
                model,
                messages,
                user_id=user_id,
                feature=feature,
                max_tokens=max_tokens,
                temperature=temperature,
                reasoning_effort=reasoning_effort,
            )
        ait = stream.__aiter__()
        while True:
            if await http_request.is_disconnected():
                outcome = OUTCOME_CLIENT_DISCONNECT
                logger.info(
                    "chat_stream_disconnected model=%s messages=%s chars=%s",
                    model,
                    len(messages),
                    sum(len(m.get("content", "")) for m in messages),
                )
                return

            now = monotonic()
            remaining_total = total_timeout - (now - start)
            if remaining_total <= 0:
                outcome = OUTCOME_TIMEOUT_TOTAL
                raise TimeoutError()

            if not upstream_serving:
                remaining_prefill = first_token_timeout - (now - start)
                wait_budget = min(remaining_prefill, remaining_total, status_interval)
            else:
                remaining_idle = idle_timeout - (now - last_idle_reset_at)
                wait_budget = min(remaining_idle, remaining_total, status_interval)

            if wait_budget <= 0:
                outcome = (
                    OUTCOME_TIMEOUT_PREFILL
                    if not upstream_serving
                    else OUTCOME_TIMEOUT_IDLE
                )
                raise TimeoutError()

            if pending is None:
                pending = asyncio.ensure_future(ait.__anext__())
            # Wait on a kept future instead of timing the read out. A timed-out
            # ``asyncio.wait_for`` cancels the read, and cancelling
            # ``__anext__`` throws into the upstream generator and closes it: an
            # upstream that is merely slow - a relay prefill longer than one
            # status interval - would then end the client stream as if it had
            # finished. The deadlines below still end the turn; they no longer
            # destroy the upstream read.
            done, _ = await asyncio.wait({pending}, timeout=wait_budget)
            if not done:
                now = monotonic()
                expired = False
                if not upstream_serving:
                    if (now - start) >= first_token_timeout or (now - start) >= total_timeout:
                        expired = True
                else:
                    if (now - last_idle_reset_at) >= idle_timeout or (now - start) >= total_timeout:
                        expired = True
                if expired:
                    # The total ceiling wins over the phase deadline: it is the
                    # only one that ends the whole stream.
                    if (now - start) >= total_timeout:
                        outcome = OUTCOME_TIMEOUT_TOTAL
                    elif not upstream_serving:
                        outcome = OUTCOME_TIMEOUT_PREFILL
                    else:
                        outcome = OUTCOME_TIMEOUT_IDLE
                    raise TimeoutError()
                # Status interval elapsed without an upstream item: emit a local,
                # rate-limited waiting status. It is NOT content, does NOT flip
                # `emitted`, and does NOT reset any deadline.
                if now - last_status_at >= status_interval:
                    phase = (
                        "waiting_for_first_token" if not emitted else "waiting_for_more_tokens"
                    )
                    yield sse_event(
                        {
                            "type": "status",
                            "status": "thinking",
                            "phase": phase,
                            "elapsed_seconds": int(now - start),
                        }
                    )
                    last_status_at = now
                continue
            try:
                item = pending.result()
            except StopAsyncIteration:
                pending = None
                break
            pending = None

            now = monotonic()
            frames_seen += 1
            if first_item_ms is None:
                first_item_ms = int((now - start) * 1000)
            if not (isinstance(item, StreamMeta) and item.kind == "keepalive"):
                # The upstream is serving this turn. A keepalive alone only
                # proves the relay holds the connection open, so it is excluded
                # here just as it is excluded from the prefill deadline itself.
                upstream_serving = True
            # The idle window measures total silence: any item at all - content,
            # a reasoning/status event, usage, or a relay keepalive - proves the
            # turn is still alive. Counting only content reported a reasoning
            # model that is thinking as a dead stream.
            last_idle_reset_at = now
            if isinstance(item, StreamMeta):
                if item.kind == "keepalive":
                    # Relay prefill comment: internal liveness only. Never sent
                    # to the client, never content, never a finish reason, and
                    # never a reason to leave the prefill phase. It does prove
                    # the upstream is alive, which the idle reset above already
                    # recorded; it must not reset the absolute total.
                    continue
                if item.kind == "end":
                    terminal_seen = True
                    continue
                if item.kind == "status" and item.data:
                    # Upstream status is forwarded only if it carries a neutral
                    # status value; arbitrary payloads are dropped. It is not
                    # content, but it is upstream output, so it already reset the
                    # idle window above.
                    if isinstance(item.data, dict) and item.data.get("status") in (
                        "thinking",
                        "waking",
                        "queued",
                    ):
                        yield sse_event({"type": "status", **item.data})
                    continue
                if item.kind == "usage" and item.data:
                    # Observe the provider usage report for analytics; the
                    # frame itself is forwarded unchanged.
                    if usage is not None:
                        usage.note_usage(item.data)
                    yield sse_event({"type": "usage", **item.data})
                    continue
                if item.kind == "timings" and item.data:
                    yield sse_event({"type": "timings", **item.data})
                    continue
                if item.kind == "progress" and item.data:
                    yield sse_event({"type": "progress", **item.data})
                    continue
                if item.kind == "model" and item.data:
                    yield sse_event({"type": "model", **item.data})
                    continue
                if item.kind == "done":
                    terminal_seen = True
                    reason = None
                    if isinstance(item.data, dict):
                        reason = item.data.get("finish_reason")
                    if isinstance(reason, str) and reason:
                        finish_reason = reason
                    continue
                continue

            delta = str(item)
            if not delta:
                continue
            emitted = True
            if usage is not None:
                usage.note_delta(delta)
            chars_emitted += len(delta)
            if first_token_ms is None:
                first_token_ms = int((now - start) * 1000)
            last_content_ms = int((now - start) * 1000)
            last_content_at = now
            last_idle_reset_at = now
            last_status_at = now
            if settings.KLLM_CLOUD_DIAGNOSTICS and not _first_token_logged:
                _first_token_logged = True
                logger.info(
                    "cloud_chat_diag first_token model=%s ms=%s",
                    model,
                    int((now - start) * 1000),
                )
            yield sse_event({"type": "delta", "content": delta})

        if not terminal_seen:
            outcome = OUTCOME_UPSTREAM_EOF_NO_TERMINAL
            finish_reason = INCOMPLETE_FINISH_REASON
            logger.warning(
                "chat_stream_missing_terminal model=%s messages=%s emitted=%s duration_ms=%s",
                model,
                len(messages),
                emitted,
                int((monotonic() - start) * 1000),
            )
        if usage is not None:
            usage.mark_completed(finish_reason)
        if outcome is None:
            outcome = OUTCOME_COMPLETED
        yield sse_event({"type": "done", "finish_reason": finish_reason})
        logger.info(
            "chat_stream_complete model=%s messages=%s chars=%s duration_ms=%s emitted=%s",
            model,
            len(messages),
            sum(len(m.get("content", "")) for m in messages),
            int((monotonic() - start) * 1000),
            emitted,
        )
    except asyncio.CancelledError:
        outcome = OUTCOME_CANCELLED
        if usage is not None:
            usage.mark_cancelled()
        logger.info(
            "chat_stream_cancelled model=%s messages=%s duration_ms=%s",
            model,
            len(messages),
            int((monotonic() - start) * 1000),
        )
        raise
    except Exception as exc:
        # A deadline that fired has already classified the outcome (prefill,
        # idle or total). Only an unexpected failure is an error.
        if outcome is None:
            outcome = OUTCOME_ERROR
        # Only the exception class and the categorical code are recorded; the
        # message can contain provider detail and is never persisted.
        error_class = type(exc).__name__
        if usage is not None:
            usage.mark_failed(type(exc).__name__)
        code, message = safe_chat_error(
            exc, display_model=model, provider_label=provider_label
        )
        error_code = code
        logger.warning(
            "chat_stream_error model=%s code=%s error_type=%s duration_ms=%s idle_ms=%s",
            model,
            code,
            type(exc).__name__,
            int((monotonic() - start) * 1000),
            int((monotonic() - last_content_at) * 1000),
        )
        yield sse_event({"type": "error", "code": code, "message": message})
    finally:
        # Emitted first and synchronously: it must survive a cancellation, and
        # it must be written before the body iterator is torn down.
        emit_stream_diagnostic(
            EVENT_CHAT_STREAM_END,
            {
                "request_id": request_id,
                "provider": provider_label,
                "model": model,
                "outcome": outcome or OUTCOME_ERROR,
                "error_class": error_class,
                "error_code": error_code,
                "total_ms": int((monotonic() - start) * 1000),
                "first_item_ms": first_item_ms,
                "first_token_ms": first_token_ms,
                "last_content_ms": last_content_ms,
                "chars_emitted": chars_emitted,
                "frames_seen": frames_seen,
                "terminal_seen": terminal_seen,
            },
        )
        # Stop a read that is still in flight before closing the generator: a
        # generator cannot be closed while another task is reading it, and an
        # abandoned read would keep the upstream connection alive.
        if pending is not None:
            pending.cancel()
            try:
                await pending
            except (asyncio.CancelledError, Exception):
                pass
        aclose = getattr(ait, "aclose", None)
        if callable(aclose):
            try:
                await aclose()
            except Exception:
                pass

