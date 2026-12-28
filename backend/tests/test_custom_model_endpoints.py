"""Custom OpenAI-compatible endpoint creation and normalization tests."""

from __future__ import annotations

import ipaddress
import json

import httpx
import pytest

from app.core.config import settings
from app.security import url_validator
from app.services import model_endpoints


def test_normalize_base_url_requires_api_prefix(monkeypatch):
    monkeypatch.setattr(settings, "OPENAI_COMPATIBLE_ENABLED", True)
    monkeypatch.setattr(
        model_endpoints,
        "validate_model_endpoint",
        lambda value: value.rstrip("/"),
    )
    with pytest.raises(model_endpoints.EndpointValidationError) as exc:
        model_endpoints.normalize_base_url("https://gateway.example.com")
    assert exc.value.error_type == "missing_api_prefix"
    with pytest.raises(model_endpoints.EndpointValidationError):
        model_endpoints.normalize_base_url("https://gateway.example.com/v1?key=1")


def test_cloud_mode_blocks_private_endpoint_even_if_allowlisted(monkeypatch):
    monkeypatch.setattr(settings, "DEPLOYMENT_MODE", "cloud")
    monkeypatch.setattr(settings, "ALLOW_PRIVATE_MODEL_ENDPOINTS", True)
    monkeypatch.setattr(settings, "MODEL_ENDPOINT_ALLOWLIST", "internal.example.com")
    monkeypatch.setattr(settings, "ALLOW_HTTP_SELF_HOSTED", False)
    monkeypatch.setattr(
        url_validator,
        "_resolved_addresses",
        lambda host: [ipaddress.ip_address("10.0.0.5")],
    )
    with pytest.raises(url_validator.SSRFValidationError):
        url_validator.validate_model_endpoint("https://internal.example.com/v1")


def test_self_hosted_private_endpoint_requires_opt_in(monkeypatch):
    monkeypatch.setattr(settings, "DEPLOYMENT_MODE", "self_hosted")
    monkeypatch.setattr(settings, "ALLOW_PRIVATE_MODEL_ENDPOINTS", False)
    monkeypatch.setattr(settings, "MODEL_ENDPOINT_ALLOWLIST", "")
    monkeypatch.setattr(
        url_validator,
        "_resolved_addresses",
        lambda host: [ipaddress.ip_address("192.168.1.20")],
    )
    with pytest.raises(url_validator.SSRFValidationError):
        url_validator.validate_model_endpoint("http://lab.local:11434/v1")

    monkeypatch.setattr(settings, "ALLOW_PRIVATE_MODEL_ENDPOINTS", True)
    assert url_validator.validate_model_endpoint("http://lab.local:11434/v1")


def _serve_catalogue(monkeypatch, body: bytes) -> list[httpx.Request]:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, content=body)

    client_cls = httpx.AsyncClient
    monkeypatch.setattr(settings, "OPENAI_COMPATIBLE_ENABLED", True)
    monkeypatch.setattr(
        model_endpoints,
        "validate_model_endpoint",
        lambda value: value.rstrip("/"),
    )
    monkeypatch.setattr(
        model_endpoints.httpx,
        "AsyncClient",
        lambda **kwargs: client_cls(
            transport=httpx.MockTransport(handler), **kwargs
        ),
    )
    return requests


async def test_probe_accepts_a_multi_vendor_gateway_catalogue(monkeypatch):
    # Same size and shape as TrustedRouter's public list: ~1000 rows, ~2.4 MB.
    rows = [
        {"id": f"vendor/model-{index}", "description": "x" * 2400}
        for index in range(1000)
    ]
    body = json.dumps({"data": rows}).encode()
    assert len(body) > 2 * 1024 * 1024
    requests = _serve_catalogue(monkeypatch, body)

    result = await model_endpoints.probe_openai_compatible(
        "https://api.trustedrouter.com/v1", "test-key"
    )

    assert result.valid, result.message
    assert result.models[0] == "vendor/model-0"
    assert len(result.models) == model_endpoints.MAX_MODELS
    assert str(requests[0].url) == "https://api.trustedrouter.com/v1/models"
    assert requests[0].headers["authorization"] == "Bearer test-key"


async def test_probe_still_refuses_an_oversized_catalogue(monkeypatch):
    _serve_catalogue(monkeypatch, b" " * (model_endpoints.MAX_RESPONSE_BYTES + 1))

    result = await model_endpoints.probe_openai_compatible(
        "https://gateway.example.com/v1", "test-key"
    )

    assert not result.valid
    assert result.error_type == "response_too_large"


def test_create_custom_endpoint_stores_metadata_and_never_returns_secret(
    client, monkeypatch
):
    monkeypatch.setattr(settings, "OPENAI_COMPATIBLE_ENABLED", True)
    monkeypatch.setattr(
        model_endpoints,
        "validate_model_endpoint",
        lambda value: value.rstrip("/"),
    )
    secret = "sk-custom-super-secret-value"
    response = client.post(
        "/api/v1/api-keys",
        json={
            "provider": "openai_compatible",
            "label": "Lab vLLM",
            "api_key": secret,
            "endpoint_kind": "openai_compatible",
            "base_url": "https://gateway.example.com/v1",
            "model_hints": ["qwen2.5-coder"],
        },
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["endpoint_kind"] == "openai_compatible"
    assert body["base_url"] == "https://gateway.example.com/v1"
    assert body["model_hints"] == ["qwen2.5-coder"]
    assert secret not in response.text
    assert body["masked_key"] != secret


def test_create_custom_endpoint_blocked_when_disabled(client, monkeypatch):
    monkeypatch.setattr(settings, "OPENAI_COMPATIBLE_ENABLED", False)
    response = client.post(
        "/api/v1/api-keys",
        json={
            "provider": "openai_compatible",
            "label": "Lab vLLM",
            "api_key": "sk-anything",
            "base_url": "https://gateway.example.com/v1",
        },
    )
    assert response.status_code == 403
