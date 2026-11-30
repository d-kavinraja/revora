"""Relay URL hardening (F-10).

Covers the narrow, transport-observable checks: FQDN trailing dots are
normalized before the private/loopback guard, single-label names are treated as
LAN-only, plain HTTP needs the explicit development exception, and redirects are
disabled. DNS resolution is deliberately *not* performed, and these tests do not
claim rebinding protection.
"""

from __future__ import annotations

import socket

import pytest

from app.ai.kllm_cloud_client import KllmCloudClient, validate_relay_url
from app.core import config as config_module
from app.services.kllm_cloud_errors import KllmCloudNotConfiguredError


def _production(monkeypatch) -> None:
    monkeypatch.setattr(config_module.settings, "APP_ENV", "production", raising=False)
    monkeypatch.setattr(config_module.settings, "KLLM_CLOUD_ALLOW_HTTP", False, raising=False)


@pytest.mark.parametrize("suffix", ["127.0.0.1", "127.0.0.1:8443", "localhost", "localhost:8443"])
def test_trailing_dot_loopback_hosts_are_rejected(monkeypatch, suffix):
    _production(monkeypatch)
    with pytest.raises(KllmCloudNotConfiguredError) as exc:
        validate_relay_url(f"https://{suffix}.")
    assert exc.value.reason_code == "private_destination"


def test_trailing_dot_metadata_suffix_is_rejected(monkeypatch):
    _production(monkeypatch)
    for value in (
        "https://metadata.google.internal.",
        "https://relay.local.",
        "https://printer.lan.",
    ):
        with pytest.raises(KllmCloudNotConfiguredError) as exc:
            validate_relay_url(value)
        assert exc.value.reason_code == "private_destination"


def test_single_label_hosts_are_treated_as_lan(monkeypatch):
    _production(monkeypatch)
    for value in ("https://metadata", "https://intranet-relay"):
        with pytest.raises(KllmCloudNotConfiguredError) as exc:
            validate_relay_url(value)
        assert exc.value.reason_code == "private_destination"


def test_public_https_origin_is_accepted_and_normalized(monkeypatch):
    _production(monkeypatch)
    assert validate_relay_url("https://relay.example.com/") == "https://relay.example.com"
    assert validate_relay_url("https://relay.example.com:8443") == "https://relay.example.com:8443"


def test_validation_never_resolves_dns(monkeypatch):
    _production(monkeypatch)

    def forbidden_resolution(*_args, **_kwargs):
        raise AssertionError("relay validation must not resolve DNS")

    monkeypatch.setattr(socket, "getaddrinfo", forbidden_resolution)
    # Validation is purely syntactic; a public name is accepted without any
    # lookup (which is also why DNS rebinding is a documented limitation).
    assert validate_relay_url("https://relay.example.com") == "https://relay.example.com"


def test_plain_http_is_dev_only_even_for_normalized_hosts(monkeypatch):
    _production(monkeypatch)
    with pytest.raises(KllmCloudNotConfiguredError) as exc:
        validate_relay_url("http://localhost.:8080")
    assert exc.value.reason_code == "insecure_transport"

    monkeypatch.setattr(config_module.settings, "APP_ENV", "testing", raising=False)
    monkeypatch.setattr(config_module.settings, "KLLM_CLOUD_ALLOW_HTTP", True, raising=False)
    assert validate_relay_url("http://localhost.:8080") == "http://localhost.:8080"

    monkeypatch.setattr(config_module.settings, "KLLM_CLOUD_ALLOW_HTTP", False, raising=False)
    with pytest.raises(KllmCloudNotConfiguredError) as exc:
        validate_relay_url("http://localhost.:8080")
    assert exc.value.reason_code == "insecure_transport"


def test_paths_and_credentials_stay_rejected(monkeypatch):
    _production(monkeypatch)
    for value in (
        "https://relay.example.com/v1/models",
        "https://relay.example.com/?x=1",
        "https://user:pw@relay.example.com",
    ):
        with pytest.raises(KllmCloudNotConfiguredError):
            validate_relay_url(value)


async def test_http_client_never_follows_redirects():
    client = KllmCloudClient()
    http = client._client(read_timeout=5.0)
    try:
        assert http.follow_redirects is False
    finally:
        await http.aclose()

