"""Structured, metadata-only diagnostics for streaming chat turns.

A streaming failure is only diagnosable if its outcome is recorded somewhere
the operator can read it after the fact. These records are deliberately narrow:

* an explicit allow-list of fields - nothing else can ever be emitted;
* scalar values only - a nested structure (which could carry message content)
  is dropped rather than serialized;
* bounded strings, and an opaque request id that must look like a hex id.

No prompt, no completion, no raw SSE frame, no header, no token and no
user-identifying value is part of the permitted set. ``emit`` is the only
writer, so the privacy guarantee has exactly one place to be tested.
"""

from __future__ import annotations

import json
import logging
import re
import sys
from collections.abc import Mapping
from typing import Any

LOGGER_NAME = "app.stream_diagnostics"
logger = logging.getLogger(LOGGER_NAME)

# --- Outcome classifications --------------------------------------------------
# How a chat stream ended. Exactly one applies to a stream.
OUTCOME_COMPLETED = "completed"
# The upstream ended without ever signalling a terminal event, so the answer
# may be incomplete. The backend still emits its own terminal frame.
OUTCOME_UPSTREAM_EOF_NO_TERMINAL = "upstream_eof_no_terminal"
# The absolute prefill deadline passed before the upstream produced anything
# except bare relay keepalives (content, reasoning/status, usage or a terminal
# marker all end the prefill phase).
OUTCOME_TIMEOUT_PREFILL = "timeout_prefill"
# Nothing at all arrived from the upstream within the idle window.
OUTCOME_TIMEOUT_IDLE = "timeout_idle"
# The absolute total deadline passed.
OUTCOME_TIMEOUT_TOTAL = "timeout_total"
# The stream failed with an exception (never the raw message - only its class).
OUTCOME_ERROR = "error"
# The backend observed a client disconnect and stopped the stream.
OUTCOME_CLIENT_DISCONNECT = "client_disconnect"
# The stream was cancelled (the request task was cancelled).
OUTCOME_CANCELLED = "cancelled"

STREAM_OUTCOMES = frozenset(
    {
        OUTCOME_COMPLETED,
        OUTCOME_UPSTREAM_EOF_NO_TERMINAL,
        OUTCOME_TIMEOUT_PREFILL,
        OUTCOME_TIMEOUT_IDLE,
        OUTCOME_TIMEOUT_TOTAL,
        OUTCOME_ERROR,
        OUTCOME_CLIENT_DISCONNECT,
        OUTCOME_CANCELLED,
    }
)

# --- Event names --------------------------------------------------------------
EVENT_CHAT_STREAM_END = "chat_stream_end"
EVENT_CHAT_UPSTREAM_END = "chat_upstream_end"

STREAM_EVENTS = frozenset({EVENT_CHAT_STREAM_END, EVENT_CHAT_UPSTREAM_END})

# --- The permitted field set --------------------------------------------------
# Anything not listed here is dropped by ``emit``. Every entry must be safe
# metadata: timing, counters, categorical labels and opaque identifiers.
ALLOWED_FIELDS = frozenset(
    {
        # correlation
        "request_id",
        # what was called
        "provider",
        "model",
        # how it ended
        "outcome",
        "error_class",
        "error_code",
        # stream shape
        "total_ms",
        "first_item_ms",
        "first_token_ms",
        "last_content_ms",
        "chars_emitted",
        "frames_seen",
        "terminal_seen",
        # upstream (kLLM Cloud) shape
        "upstream_status",
        "upstream_frames",
        "upstream_terminal",
        "upstream_last_frame",
        "upstream_ms",
        "upstream_error_class",
        "upstream_clean_eof",
    }
)

_MAX_STRING = 120
# An opaque correlation id. Hex only, so no caller-supplied text can pass.
_REQUEST_ID_RE = re.compile(r"^[0-9a-f]{8,64}$")

# Identifier-like fields (model key, provider label, error code, exception
# class, frame category). Each has its own pattern, so a caller cannot smuggle
# message content through one of them:
#   provider   - a fixed label such as "kLLM Cloud"
#   model      - a registry key such as "kllm-cloud:qwen3.8-27b"
#   error_class- a Python exception class name
#   error_code - a categorical reason code
#   upstream_last_frame - a frame category
_IDENTIFIER_PATTERNS = {
    "provider": re.compile(r"^[A-Za-z0-9_. -]{1,60}$"),
    "model": re.compile(r"^[A-Za-z0-9_.:/-]{1,120}$"),
    "error_class": re.compile(r"^[A-Za-z0-9_]{1,60}$"),
    "error_code": re.compile(r"^[A-Za-z0-9_.-]{1,60}$"),
    "upstream_last_frame": re.compile(r"^[A-Za-z0-9_]{1,60}$"),
}


def _ensure_handler() -> None:
    """Give the diagnostic logger its own stderr handler, exactly once.

    The application is served by uvicorn, whose logging configuration defines
    handlers for the ``uvicorn`` loggers only. An application logger therefore
    has no handler at all, and its INFO records are dropped before they can
    reach stderr - which is why stream outcomes were previously invisible.
    This logger owns its handler so a record is emitted wherever the process
    runs (API server, worker or test), and ``propagate`` is off so the same
    record is never printed twice.
    """
    # The level is ensured even when another handler is already attached (a
    # test capture, for example): a diagnostic record must not be filtered out
    # by the root logger's default WARNING level.
    if logger.level == logging.NOTSET or logger.level > logging.INFO:
        logger.setLevel(logging.INFO)
    logger.propagate = False
    if logger.handlers:
        return
    handler = logging.StreamHandler(stream=sys.stderr)
    handler.setFormatter(
        logging.Formatter(
            "%(asctime)s %(name)s %(message)s", datefmt="%Y-%m-%dT%H:%M:%S"
        )
    )
    logger.addHandler(handler)


def _safe_value(key: str, value: Any) -> Any:
    """Return a value that is safe to emit, or ``None`` to drop the field."""
    if key == "request_id":
        if not isinstance(value, str) or not _REQUEST_ID_RE.match(value):
            return None
        return value
    identifier_pattern = _IDENTIFIER_PATTERNS.get(key)
    if identifier_pattern is not None:
        if not isinstance(value, str) or not identifier_pattern.match(value):
            return None
        return value
    if isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        # Bounded, and never content: only labels, ids and class names get here.
        return value[:_MAX_STRING]
    # Containers (dicts, lists) could carry message content: never emitted.
    return None


def build_record(event: str, payload: Mapping[str, Any]) -> dict[str, Any]:
    """Build the emitted record from the allow-list. Exposed for tests."""
    record: dict[str, Any] = {"event": event}
    for key in sorted(ALLOWED_FIELDS):
        if key not in payload:
            continue
        value = _safe_value(key, payload[key])
        if value is None:
            continue
        record[key] = value
    outcome = record.get("outcome")
    if outcome is not None and outcome not in STREAM_OUTCOMES:
        record.pop("outcome", None)
    return record


def emit(event: str, payload: Mapping[str, Any]) -> None:
    """Emit one diagnostic record. Never raises."""
    try:
        if event not in STREAM_EVENTS:
            return
        _ensure_handler()
        record = build_record(event, payload)
        logger.info("stream_diag %s", json.dumps(record, sort_keys=True, default=str))
    except Exception:  # pragma: no cover - diagnostics must never break a stream
        return
