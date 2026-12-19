"""GitHub OAuth configuration awareness.

When the administrator has not configured the GitHub OAuth settings, the
sign-in flow must fail with an explicit, structured "not configured" response
(names of the missing settings only) — never a generic 500 — on both the
authorize-url start endpoint and the code-exchange login endpoint.
"""

from __future__ import annotations

import pytest

from app.core.config import settings

NOT_CONFIGURED_CODE = "github_oauth_not_configured"


@pytest.fixture
def oauth_settings(monkeypatch):
    """Force deterministic GitHub OAuth settings for the settings singleton."""

    def set_(client_id: str, client_secret: str) -> None:
        monkeypatch.setattr(settings, "GITHUB_CLIENT_ID", client_id, raising=False)
        monkeypatch.setattr(
            settings, "GITHUB_CLIENT_SECRET", client_secret, raising=False
        )

    return set_


def test_oauth_start_reports_missing_configuration_names_only(anon_client, oauth_settings):
    oauth_settings("", "")
    response = anon_client.get("/api/v1/auth/oauth/start")
    assert response.status_code == 409
    body = response.json()
    assert body["code"] == NOT_CONFIGURED_CODE
    assert "GITHUB_CLIENT_ID" in body["missing_settings"]
    # Names only — never a value, and no authorize URL for a half-configured flow.
    assert "github.com/login" not in response.text
    assert "state" not in body


def test_oauth_start_reports_secret_missing_before_redirecting(anon_client, oauth_settings):
    """A client id without its secret cannot complete the exchange: the start
    endpoint must refuse (409) instead of sending the user to GitHub to fail
    there."""
    oauth_settings("config-test-client-id", "")
    response = anon_client.get("/api/v1/auth/oauth/start")
    assert response.status_code == 409
    body = response.json()
    assert body["code"] == NOT_CONFIGURED_CODE
    assert body["missing_settings"] == ["GITHUB_CLIENT_SECRET"]


def test_oauth_start_works_when_fully_configured(anon_client, oauth_settings):
    oauth_settings("config-test-client-id", "config-test-client-secret")
    response = anon_client.get("/api/v1/auth/oauth/start")
    assert response.status_code == 200
    body = response.json()
    assert body["state"]
    assert response.cookies.get("oauth_state")


def test_github_exchange_reports_not_configured(anon_client, oauth_settings):
    oauth_settings("", "")
    response = anon_client.post(
        "/api/v1/auth/github",
        json={"code": "unused-because-unconfigured", "state": "irrelevant"},
    )
    assert response.status_code == 409
    body = response.json()
    assert body["code"] == NOT_CONFIGURED_CODE
    assert "GITHUB_CLIENT_ID" in body["missing_settings"]
    # No token is minted and no GitHub URL is echoed back.
    assert "access_token" not in body
    assert "github.com/login" not in response.text


def test_not_configured_error_never_echoes_values(anon_client, oauth_settings):
    """Even with a realistic-looking client id configured, the refusal must
    contain setting NAMES only."""
    oauth_settings("Iv1.realisticclientid123", "")
    response = anon_client.get("/api/v1/auth/oauth/start")
    assert response.status_code == 409
    assert "Iv1.realisticclientid123" not in response.text
