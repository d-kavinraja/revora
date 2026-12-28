"""OpenAI-compatible endpoint helpers.

Endpoint credentials live on the existing API-key row. This module owns
normalization, bounded redirect handling and model discovery; it never
logs or returns raw keys.
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field
from urllib.parse import urljoin, urlparse

import httpx

from app.core.config import settings
from app.security.url_validator import (
    SSRFValidationError,
    validate_model_endpoint,
)

logger = logging.getLogger(__name__)

ENDPOINT_KIND_PROVIDER = "provider"
ENDPOINT_KIND_OPENAI_COMPATIBLE = "openai_compatible"
# Gateways that front many vendors publish large catalogues: TrustedRouter's
# /models is about 2.4 MB, over the previous 2 MiB cap.
MAX_RESPONSE_BYTES = 8 * 1024 * 1024
MAX_MODELS = 200
MAX_MODEL_ID_LENGTH = 200


class EndpointValidationError(ValueError):
    def __init__(self, message: str, error_type: str = "invalid_endpoint"):
        super().__init__(message)
        self.message = message
        self.error_type = error_type


@dataclass(frozen=True)
class EndpointProbeResult:
    valid: bool
    status: str
    message: str
    models: list[str] = field(default_factory=list)
    error_type: str | None = None
    latency_ms: float = 0.0


def normalize_endpoint_kind(value: str | None) -> str:
    kind = (value or ENDPOINT_KIND_PROVIDER).strip().lower().replace("-", "_")
    if kind in {ENDPOINT_KIND_PROVIDER, "managed"}:
        return ENDPOINT_KIND_PROVIDER
    if kind in {ENDPOINT_KIND_OPENAI_COMPATIBLE, "custom", "local"}:
        return ENDPOINT_KIND_OPENAI_COMPATIBLE
    raise EndpointValidationError("Unsupported endpoint kind.")


def normalize_model_hints(values: list[str] | None) -> list[str]:
    cleaned: list[str] = []
    for value in values or []:
        item = str(value or "").strip()
        if not item:
            continue
        if len(item) > MAX_MODEL_ID_LENGTH or any(ord(ch) < 32 for ch in item):
            raise EndpointValidationError("A model identifier is invalid.")
        if item not in cleaned:
            cleaned.append(item)
        if len(cleaned) >= 50:
            break
    return cleaned


def normalize_base_url(value: str | None) -> str:
    if not settings.OPENAI_COMPATIBLE_ENABLED:
        raise EndpointValidationError(
            "OpenAI-compatible endpoints are disabled in this deployment.",
            error_type="provider_disabled",
        )
    if not value or not value.strip():
        raise EndpointValidationError("Base URL is required.")
    try:
        validated = validate_model_endpoint(value)
    except SSRFValidationError as exc:
        raise EndpointValidationError(str(exc), error_type="blocked_endpoint") from exc
    parsed = urlparse(validated)
    if parsed.query:
        raise EndpointValidationError(
            "Base URL must not contain a query string.",
            error_type="invalid_endpoint",
        )
    if parsed.path in ("", "/"):
        # A bare origin is almost always a configuration mistake: OpenAI-
        # compatible servers expose the catalogue at <base>/models.
        raise EndpointValidationError(
            "Base URL should include the API prefix, usually /v1.",
            error_type="missing_api_prefix",
        )
    return validated


def _models_url(base_url: str) -> str:
    return f"{base_url.rstrip('/')}/models"


def _auth_headers(api_key: str | None) -> dict[str, str]:
    headers = {"Accept": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    return headers


def _parse_models(payload: object) -> list[str]:
    entries: object = []
    if isinstance(payload, dict):
        entries = payload.get("data") or payload.get("models") or []
    elif isinstance(payload, list):
        entries = payload
    if not isinstance(entries, list):
        return []
    models: list[str] = []
    for entry in entries:
        if isinstance(entry, str):
            model_id = entry
        elif isinstance(entry, dict):
            model_id = entry.get("id") or entry.get("name") or entry.get("model")
        else:
            continue
        if not isinstance(model_id, str):
            continue
        item = model_id.strip()
        if not item or len(item) > MAX_MODEL_ID_LENGTH or any(ord(ch) < 32 for ch in item):
            continue
        if item not in models:
            models.append(item)
        if len(models) >= MAX_MODELS:
            break
    return models


async def _limited_get(
    client: httpx.AsyncClient,
    url: str,
    headers: dict[str, str],
) -> tuple[httpx.Response, bytes]:
    async with client.stream("GET", url, headers=headers) as response:
        chunks: list[bytes] = []
        total = 0
        async for chunk in response.aiter_bytes():
            total += len(chunk)
            if total > MAX_RESPONSE_BYTES:
                raise EndpointValidationError(
                    "Model endpoint response is too large.",
                    error_type="response_too_large",
                )
            chunks.append(chunk)
        return response, b"".join(chunks)


async def probe_openai_compatible(
    base_url: str,
    api_key: str | None,
    *,
    timeout_s: float | None = None,
) -> EndpointProbeResult:
    """Fetch the endpoint's model catalogue with bounded reads/redirects."""
    started = time.monotonic()
    try:
        normalized = normalize_base_url(base_url)
    except EndpointValidationError as exc:
        return EndpointProbeResult(
            valid=False,
            status="failed",
            message=exc.message,
            error_type=exc.error_type,
        )

    url = _models_url(normalized)
    timeout = timeout_s if timeout_s is not None else settings.MODEL_ENDPOINT_TIMEOUT_S
    max_redirects = max(0, min(int(settings.MODEL_ENDPOINT_MAX_REDIRECTS), 3))
    headers = _auth_headers(api_key)

    try:
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(timeout),
            follow_redirects=False,
        ) as client:
            for attempt in range(max_redirects + 1):
                response, body = await _limited_get(client, url, headers)
                if response.status_code in {301, 302, 303, 307, 308}:
                    location = response.headers.get("location")
                    if not location or attempt >= max_redirects:
                        return EndpointProbeResult(
                            valid=False,
                            status="failed",
                            message="Model endpoint returned an unsupported redirect.",
                            error_type="redirect_not_allowed",
                        )
                    url = urljoin(url, location)
                    try:
                        validate_model_endpoint(url)
                    except SSRFValidationError:
                        return EndpointProbeResult(
                            valid=False,
                            status="failed",
                            message="Model endpoint redirected to a blocked address.",
                            error_type="blocked_endpoint",
                        )
                    continue
                break
    except httpx.TimeoutException:
        return EndpointProbeResult(
            valid=False,
            status="busy",
            message="Model endpoint timed out.",
            error_type="timeout",
            latency_ms=(time.monotonic() - started) * 1000.0,
        )
    except EndpointValidationError as exc:
        return EndpointProbeResult(
            valid=False,
            status="failed",
            message=exc.message,
            error_type=exc.error_type,
            latency_ms=(time.monotonic() - started) * 1000.0,
        )
    except httpx.HTTPError:
        return EndpointProbeResult(
            valid=False,
            status="unavailable",
            message="Model endpoint is unreachable.",
            error_type="provider_unavailable",
            latency_ms=(time.monotonic() - started) * 1000.0,
        )

    latency_ms = (time.monotonic() - started) * 1000.0
    if response.status_code in {401, 403}:
        return EndpointProbeResult(
            valid=False,
            status="failed",
            message="Endpoint rejected the credential.",
            error_type="invalid_key",
            latency_ms=latency_ms,
        )
    if response.status_code == 404:
        return EndpointProbeResult(
            valid=False,
            status="failed",
            message="Model catalogue was not found at this base URL. Include /v1.",
            error_type="not_found",
            latency_ms=latency_ms,
        )
    if response.status_code == 429:
        return EndpointProbeResult(
            valid=False,
            status="busy",
            message="Model endpoint is rate limited.",
            error_type="rate_limited",
            latency_ms=latency_ms,
        )
    if response.status_code >= 500:
        return EndpointProbeResult(
            valid=False,
            status="unavailable",
            message="Model endpoint is temporarily unavailable.",
            error_type="provider_unavailable",
            latency_ms=latency_ms,
        )
    if response.status_code >= 400:
        return EndpointProbeResult(
            valid=False,
            status="failed",
            message="Model endpoint rejected the request.",
            error_type="configuration_error",
            latency_ms=latency_ms,
        )
    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return EndpointProbeResult(
            valid=False,
            status="failed",
            message="Model endpoint did not return a JSON model catalogue.",
            error_type="invalid_response",
            latency_ms=latency_ms,
        )
    models = _parse_models(payload)
    if not models:
        return EndpointProbeResult(
            valid=False,
            status="unavailable",
            message="Model endpoint returned no usable models.",
            error_type="empty_models",
            latency_ms=latency_ms,
        )
    return EndpointProbeResult(
        valid=True,
        status="success",
        message=f"{len(models)} models accessible.",
        models=models,
        latency_ms=latency_ms,
    )
