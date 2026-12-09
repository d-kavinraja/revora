"""Zero-sign-in local workspace session and GitHub route isolation."""

from __future__ import annotations

import uuid

import pytest

from app.core.auth import SESSION_COOKIE_NAME, create_access_token
from app.core.config import settings
from app.middleware.rate_limit import limiter
from app.services.local_workspace import (
    LOCAL_WORKSPACE_EMAIL,
    LOCAL_WORKSPACE_ID,
    LOCAL_WORKSPACE_USERNAME,
)


@pytest.fixture(autouse=True)
def _reset_limiter():
    """Keep the per-IP limiter from bleeding across tests (as elsewhere)."""
    limiter.reset()
    yield
    limiter.reset()


def _enable_local_mode(monkeypatch, tmp_path, *, no_auth: bool = True, mode: str = "self_hosted"):
    root = tmp_path / "root"
    root.mkdir(exist_ok=True)
    monkeypatch.setattr(settings, "DEPLOYMENT_MODE", mode)
    monkeypatch.setattr(settings, "ALLOW_LOCAL_REPOSITORIES", True)
    monkeypatch.setattr(settings, "LOCAL_NO_AUTH_MODE", no_auth)
    monkeypatch.setattr(settings, "LOCAL_REPO_ROOTS", str(root))
    monkeypatch.setattr(settings, "LOCAL_REPO_ALLOW_UNC", False)
    return root


def test_local_session_signs_in_the_deterministic_workspace_user(
    anon_client, monkeypatch, tmp_path
):
    _enable_local_mode(monkeypatch, tmp_path)

    response = anon_client.post("/api/v1/auth/local-session")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["is_local_mode"] is True
    assert body["access_token"]
    assert body["user"]["id"] == str(LOCAL_WORKSPACE_ID)
    assert body["user"]["name"] == "Local Developer"
    assert body["user"]["github_username"] == LOCAL_WORKSPACE_USERNAME
    assert body["user"]["email"] == LOCAL_WORKSPACE_EMAIL
    # The HttpOnly cookie is what makes the workspace usable without a header.
    assert anon_client.cookies.get(SESSION_COOKIE_NAME)

    me = anon_client.get("/api/v1/auth/me")
    assert me.status_code == 200, me.text
    assert me.json()["id"] == str(LOCAL_WORKSPACE_ID)


def test_local_session_is_idempotent(anon_client, monkeypatch, tmp_path, test_db):
    _enable_local_mode(monkeypatch, tmp_path)

    first = anon_client.post("/api/v1/auth/local-session")
    second = anon_client.post("/api/v1/auth/local-session")

    assert first.status_code == 200 and second.status_code == 200
    assert first.json()["user"]["id"] == second.json()["user"]["id"]


def test_local_session_refused_when_the_flag_is_off(anon_client, monkeypatch, tmp_path):
    _enable_local_mode(monkeypatch, tmp_path, no_auth=False)

    response = anon_client.post("/api/v1/auth/local-session")

    assert response.status_code == 403, response.text
    assert "not available" in response.json()["detail"]


def test_local_session_refused_in_cloud(anon_client, monkeypatch, tmp_path):
    _enable_local_mode(monkeypatch, tmp_path, mode="cloud")

    response = anon_client.post("/api/v1/auth/local-session")

    assert response.status_code == 403, response.text


def test_local_session_refused_when_local_repositories_are_disabled(
    anon_client, monkeypatch, tmp_path
):
    _enable_local_mode(monkeypatch, tmp_path)
    monkeypatch.setattr(settings, "ALLOW_LOCAL_REPOSITORIES", False)

    response = anon_client.post("/api/v1/auth/local-session")

    assert response.status_code == 403, response.text


def test_local_session_can_browse_and_connect_without_github(
    anon_client, monkeypatch, tmp_path
):
    root = _enable_local_mode(monkeypatch, tmp_path)
    checkout = root / "checkout"
    checkout.mkdir()
    (checkout / ".git").mkdir()
    (checkout / "app.py").write_text("print(1)\n", encoding="utf-8")

    assert anon_client.post("/api/v1/auth/local-session").status_code == 200

    browse = anon_client.get("/api/v1/repositories/local/browse", params={"path": str(root)})
    assert browse.status_code == 200, browse.text
    assert [entry["name"] for entry in browse.json()["entries"]] == ["checkout"]

    connect = anon_client.post(
        "/api/v1/repositories/local", json={"path": str(checkout), "label": "Local checkout"}
    )
    assert connect.status_code == 201, connect.text
    repo_id = connect.json()["id"]

    listed = anon_client.get("/api/v1/repositories/local")
    assert listed.status_code == 200, listed.text
    assert [repo["id"] for repo in listed.json()] == [repo_id]

    git = anon_client.get(f"/api/v1/repositories/local/{repo_id}/git")
    assert git.status_code == 200, git.text


def test_github_routes_reject_the_local_session(anon_client, monkeypatch, tmp_path):
    _enable_local_mode(monkeypatch, tmp_path)
    assert anon_client.post("/api/v1/auth/local-session").status_code == 200

    # Only GitHub-backed operations are refused. The repository list and the
    # AI configuration routes are open, because a local session owns its own
    # repositories, providers, keys and model mappings. The review routes are
    # deliberately open too: a local session must reach its own Local Review
    # resources, and each review endpoint authorizes per source instead of the
    # whole prefix being blocked.
    for path in (
        "/api/v1/repositories/sync-all",
        "/api/v1/webhooks/github",
    ):
        response = anon_client.get(path)
        assert response.status_code == 403, (path, response.text)
        body = response.json()
        assert body["code"] == "GITHUB_AUTH_REQUIRED", path
        assert body["detail"] == "Sign in with GitHub to use cloud repository features."


def test_github_session_is_unaffected_by_the_guard(anon_client, monkeypatch):
    """A normal session must never see the local-only refusal."""
    anon_client.cookies.clear()
    token = create_access_token(subject=str(uuid.uuid4()))
    anon_client.cookies.set(SESSION_COOKIE_NAME, token)

    for path in ("/api/v1/repositories", "/api/v1/reviews"):
        response = anon_client.get(path)
        # The guard passes the request through, so it fails later on its own
        # terms (unknown user -> 401) instead of being refused up front.
        assert response.status_code != 403, (path, response.text)
        assert "GITHUB_AUTH_REQUIRED" not in response.text


def test_scope_claim_is_optional_and_only_added_for_local_sessions():
    from app.core.auth import decode_access_token

    plain = decode_access_token(create_access_token(subject="someone"))
    assert "scope" not in plain or plain.get("scope") is None

    local = decode_access_token(create_access_token(subject=LOCAL_WORKSPACE_ID, scope="local"))
    assert local["scope"] == "local"


def test_local_workspace_availability_rules(monkeypatch):
    from app.services.local_workspace import local_workspace_enabled

    monkeypatch.setattr(settings, "DEPLOYMENT_MODE", "cloud")
    monkeypatch.setattr(settings, "ALLOW_LOCAL_REPOSITORIES", True)
    monkeypatch.setattr(settings, "LOCAL_NO_AUTH_MODE", True)
    assert local_workspace_enabled() is False

    monkeypatch.setattr(settings, "DEPLOYMENT_MODE", "self_hosted")
    assert local_workspace_enabled() is True

    monkeypatch.setattr(settings, "LOCAL_NO_AUTH_MODE", False)
    assert local_workspace_enabled() is False

    monkeypatch.setattr(settings, "LOCAL_NO_AUTH_MODE", True)
    monkeypatch.setattr(settings, "ALLOW_LOCAL_REPOSITORIES", False)
    assert local_workspace_enabled() is False


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("/api/v1/repositories", False),
        ("/api/v1/repositories/sync", True),
        ("/api/v1/repositories/sync-all", True),
        ("/api/v1/repositories/local", False),
        ("/api/v1/repositories/local/browse", False),
        ("/api/v1/repositories/local/123/analysis", False),
        # Review routes are source-authorized per endpoint, so the gate no
        # longer blocks the whole prefix.
        ("/api/v1/reviews", False),
        ("/api/v1/reviews/123", False),
        ("/api/v1/webhooks/github", True),
        ("/api/v1/dashboard", False),
        ("/api/v1/auth/me", False),
    ],
)
def test_github_only_path_classification(path, expected):
    from app.middleware.github_gate import is_github_only_path

    assert is_github_only_path(path) is expected


@pytest.mark.asyncio
async def test_mode_switch_replaces_the_session_without_hybrid_state(
    anon_client, monkeypatch, tmp_path, test_db, mock_user
):
    """Switching modes swaps the cookie; nothing local survives a GitHub login."""
    _enable_local_mode(monkeypatch, tmp_path)

    assert anon_client.post("/api/v1/auth/local-session").status_code == 200
    local_me = anon_client.get("/api/v1/auth/me")
    assert local_me.status_code == 200, local_me.text
    assert local_me.json()["is_local_mode"] is True
    assert local_me.json()["id"] == str(LOCAL_WORKSPACE_ID)

    # A subsequent GitHub-authenticated login writes the same cookie name, so
    # the local scope is gone rather than layered on top of it.
    github_user = mock_user
    anon_client.cookies.clear()
    anon_client.cookies.set(
        SESSION_COOKIE_NAME, create_access_token(subject=str(github_user.id))
    )

    switched = anon_client.get("/api/v1/auth/me")
    assert switched.status_code == 200, switched.text
    assert switched.json()["is_local_mode"] is False
    assert switched.json()["id"] == str(github_user.id)
