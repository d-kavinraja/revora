"""Single write path for request-level usage analytics.

llm_request_log is the table the Usage dashboard reads. This module owns its
writes so that four properties hold on every request path:

* Isolation - recording uses its own session, never the caller's. A rollback
  in the request path cannot erase a usage row, and a usage row cannot hold a
  request transaction open.
* Non-disruption - recording never raises into the request path. A failed
  analytics write must not break chat, a streaming response, or a review.
* Idempotency - the row is keyed by request_id; a duplicated close hook, a
  retry, or a replayed lifecycle writes at most one row.
* Honest classification - surface and usage_source are set from server-side
  knowledge only. Callers state the evidence they actually have; the recorder
  never upgrades a guess into a provider measurement.

The legacy llm_token_usage system is untouched: this module adds the
request-level record and nothing else.
"""

from __future__ import annotations

import hashlib
import logging
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal

from sqlalchemy.exc import IntegrityError

from app.db.session import AsyncSessionLocal
from app.models.observability import LLMRequestLog
from app.services.analytics_shared import (
    USAGE_SOURCE_ESTIMATED,
    USAGE_SOURCE_MISSING,
    USAGE_SOURCE_PROVIDER,
    USAGE_SOURCE_UNKNOWN,
    normalize_surface,
    normalize_usage_source,
)
from app.services.cost_estimator import cost_estimator

logger = logging.getLogger(__name__)

# Evidence a caller can offer about its token figures. These are statements of
# provenance, never guesses:
#
#   provider   the provider reported these token counts itself
#   estimated  the application computed them locally (a known estimate)
#   absent     no usage occurred, so there is nothing to report
#   unknown    the request may have consumed tokens but nothing is known
EVIDENCE_PROVIDER = "provider"
EVIDENCE_ESTIMATED = "estimated"
EVIDENCE_ABSENT = "absent"
EVIDENCE_UNKNOWN = "unknown"

UsageEvidence = Literal["provider", "estimated", "absent", "unknown"]

STATUS_SUCCESS = "success"
STATUS_ERROR = "error"

# Error types used when a stream ends without a provider error of its own.
ERROR_CANCELLED = "cancelled"
ERROR_INTERRUPTED = "interrupted"
ERROR_STREAM_FAILED = "stream_failed"


def classify_usage_source(
    evidence: str | None,
    *,
    input_tokens: int,
    output_tokens: int,
) -> str:
    """Map provenance evidence onto the approved usage_source values.

    A caller that claims provider or estimated figures but ended up with no
    tokens is reporting an absence, not a measurement: zero recorded usage is
    missing. Anything a caller cannot vouch for stays unknown - the recorder
    never invents provenance to fill the column.
    """
    tokens = max(0, int(input_tokens or 0)) + max(0, int(output_tokens or 0))
    if evidence == EVIDENCE_PROVIDER:
        return USAGE_SOURCE_PROVIDER if tokens else USAGE_SOURCE_MISSING
    if evidence == EVIDENCE_ESTIMATED:
        return USAGE_SOURCE_ESTIMATED if tokens else USAGE_SOURCE_MISSING
    if evidence == EVIDENCE_ABSENT:
        return USAGE_SOURCE_MISSING
    return USAGE_SOURCE_UNKNOWN


def _hash_messages(messages: Any) -> str:
    """Stable message fingerprint - the same shape the legacy tracker wrote."""
    payload = str(messages if messages is not None else [])
    return hashlib.sha256(payload.encode()).hexdigest()


def _hash_text(text: str | None) -> str | None:
    if not text:
        return None
    return hashlib.sha256(text.encode()).hexdigest()


def _as_uuid(value: Any) -> uuid.UUID | None:
    """Accept a UUID or its string form; never invent one."""
    if value is None or isinstance(value, uuid.UUID):
        return value
    try:
        return uuid.UUID(str(value))
    except (AttributeError, TypeError, ValueError):
        return None


def _as_utc(value: datetime | None) -> datetime:
    if value is None:
        return datetime.now(UTC)
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


@dataclass(frozen=True)
class UsageRecord:
    """One request as the analytics table should remember it."""

    request_id: str
    user_id: uuid.UUID
    provider: str
    model: str
    feature: str
    surface: str | None = None
    evidence: UsageEvidence = EVIDENCE_UNKNOWN
    started_at: datetime | None = None
    completed_at: datetime | None = None
    latency_ms: float = 0.0
    input_tokens: int = 0
    output_tokens: int = 0
    status: str = STATUS_SUCCESS
    messages: Any = None
    response_text: str | None = None
    error_type: str | None = None
    error_message: str | None = None
    was_fallback: bool = False
    original_provider: str | None = None
    attempt_number: int = 1
    api_key_id: uuid.UUID | None = None
    review_id: uuid.UUID | None = None


class UsageRecorder:
    """Writes at most one llm_request_log row per request, and never raises."""

    def __init__(self, session_factory=AsyncSessionLocal) -> None:
        self._session_factory = session_factory

    async def record(self, record: UsageRecord) -> bool:
        """Persist the record. Returns False when nothing was written.

        Every failure - a duplicate request_id, a database outage, a bad value
        - is swallowed after logging. The caller's response is never affected
        by analytics.
        """
        try:
            return await self._write(record)
        except Exception:
            logger.warning(
                "usage_record_failed request_id=%s feature=%s",
                record.request_id,
                record.feature,
                exc_info=True,
            )
            return False

    async def _write(self, record: UsageRecord) -> bool:
        user_id = _as_uuid(record.user_id)
        if user_id is None:
            logger.warning(
                "usage_record_no_user request_id=%s feature=%s",
                record.request_id,
                record.feature,
            )
            return False
        input_tokens = max(0, int(record.input_tokens or 0))
        output_tokens = max(0, int(record.output_tokens or 0))
        started_at = _as_utc(record.started_at)
        completed_at = _as_utc(record.completed_at or datetime.now(UTC))
        row = LLMRequestLog(
            request_id=str(record.request_id)[:64],
            user_id=user_id,
            provider=str(record.provider or "unknown")[:50],
            model=str(record.model or "unknown")[:100],
            feature=str(record.feature or "unknown")[:50],
            surface=normalize_surface(record.surface),
            usage_source=normalize_usage_source(
                classify_usage_source(
                    record.evidence,
                    input_tokens=input_tokens,
                    output_tokens=output_tokens,
                )
            ),
            messages_hash=_hash_messages(record.messages),
            status=record.status,
            response_hash=_hash_text(record.response_text),
            error_type=record.error_type,
            error_message=record.error_message,
            started_at=started_at,
            completed_at=completed_at,
            latency_ms=max(0.0, float(record.latency_ms or 0.0)),
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            # Computed once, here: every path records the same number for the
            # same provider/token pair instead of each caller estimating again.
            cost_usd=cost_estimator.estimate(
                str(record.provider or ""), input_tokens, output_tokens
            ),
            was_fallback=record.was_fallback,
            original_provider=record.original_provider,
            attempt_number=record.attempt_number,
            api_key_id=_as_uuid(record.api_key_id),
            review_id=_as_uuid(record.review_id),
        )
        async with self._session_factory() as db:
            db.add(row)
            try:
                await db.commit()
            except IntegrityError:
                # The unique request_id already exists: a retried or duplicated
                # lifecycle must not create a second row.
                await db.rollback()
                logger.debug(
                    "usage_record_duplicate request_id=%s", record.request_id
                )
                return False
        return True


@dataclass
class StreamUsageSnapshot:
    """What a streaming request learned about itself, for the close hook.

    The generator mutates this as frames arrive; the response records it once
    after the body is closed. Nothing is written from inside the generator, so
    a client disconnect can neither skip nor duplicate the record.
    """

    request_id: str
    user_id: uuid.UUID
    provider: str
    model: str
    feature: str
    surface: str | None = None
    started_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    input_tokens: int = 0
    output_tokens: int = 0
    usage_seen: bool = False
    completed: bool = False
    cancelled: bool = False
    failed: bool = False
    error_type: str | None = None
    finish_reason: str | None = None
    chars_emitted: int = 0

    def note_usage(self, data: Any) -> None:
        """Accumulate a provider usage frame without changing the stream."""
        if not isinstance(data, dict):
            return
        prompt = data.get("prompt_tokens", data.get("input_tokens"))
        completion = data.get("completion_tokens", data.get("output_tokens"))
        seen = False
        if isinstance(prompt, int) and prompt >= 0:
            self.input_tokens = prompt
            seen = True
        if isinstance(completion, int) and completion >= 0:
            self.output_tokens = completion
            seen = True
        if seen:
            self.usage_seen = True

    def note_delta(self, delta: str) -> None:
        if delta:
            self.chars_emitted += len(delta)

    def mark_completed(self, finish_reason: str | None = None) -> None:
        self.completed = True
        self.finish_reason = finish_reason

    def mark_cancelled(self) -> None:
        self.cancelled = True

    def mark_failed(self, error_type: str | None = None) -> None:
        self.failed = True
        self.error_type = error_type or ERROR_STREAM_FAILED

    @property
    def evidence(self) -> str:
        if self.usage_seen:
            return EVIDENCE_PROVIDER
        if self.failed or self.cancelled:
            # A partial stream may have been billed; without a usage frame we
            # cannot claim absence, so provenance stays unknown.
            return EVIDENCE_UNKNOWN
        if self.completed and not self.chars_emitted and not self.input_tokens:
            return EVIDENCE_ABSENT
        return EVIDENCE_UNKNOWN

    @property
    def status(self) -> str:
        # Only a stream that reached its own terminal event is a success.
        return STATUS_SUCCESS if self.completed else STATUS_ERROR

    def to_record(self, *, latency_ms: float | None = None) -> UsageRecord:
        elapsed = latency_ms
        if elapsed is None:
            delta = datetime.now(UTC) - _as_utc(self.started_at)
            elapsed = delta.total_seconds() * 1000
        error_type = None
        if self.status != STATUS_SUCCESS:
            if self.cancelled:
                error_type = ERROR_CANCELLED
            elif self.error_type:
                error_type = self.error_type
            elif self.failed:
                error_type = ERROR_STREAM_FAILED
            else:
                error_type = ERROR_INTERRUPTED
        return UsageRecord(
            request_id=self.request_id,
            user_id=self.user_id,
            provider=self.provider,
            model=self.model,
            feature=self.feature,
            surface=self.surface,
            evidence=self.evidence,
            started_at=self.started_at,
            latency_ms=elapsed,
            input_tokens=self.input_tokens,
            output_tokens=self.output_tokens,
            status=self.status,
            error_type=error_type,
        )


usage_recorder = UsageRecorder()


async def record_if_enabled(record: UsageRecord) -> bool:
    """Record only when the operator enabled usage analytics; never raises.

    The platform switch is read here so every new path honours the same flag
    the legacy writes already honour, without repeating the check.
    """
    try:
        from app.services.platform_settings import platform_settings_service

        if not await platform_settings_service.is_usage_analytics_enabled():
            return False
    except Exception:
        logger.debug("usage_analytics_flag_unavailable", exc_info=True)
        return False
    return await usage_recorder.record(record)


async def record_stream_snapshot(
    snapshot: StreamUsageSnapshot, *, latency_ms: float | None = None
) -> bool:
    """Record a finished stream once. Safe from a shielded close hook."""
    return await record_if_enabled(snapshot.to_record(latency_ms=latency_ms))
