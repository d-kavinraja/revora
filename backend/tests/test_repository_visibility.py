"""Visibility is the single source of truth for repositories.

The boolean ``is_private`` used to be defaulted (``true`` for local checkouts,
then ``false``), which asserted a fact nobody had verified. These tests pin the
replacement contract:

* ``visibility`` in {public, private, internal, unknown} is authoritative;
* ``is_private`` is derived from it and is ``None`` while unverified;
* a verified value is cached on the repository row and re-used by the list and
  git endpoints, so listing repositories never costs one GitHub call per card;
* an explicit refresh re-verifies, and a failed lookup never downgrades a
  previously verified value.
"""

from __future__ import annotations

import subprocess
import uuid
from datetime import UTC, datetime, timedelta

import pytest

from app.core.config import settings
from app.github.visibility import (
    github_visibility,
    is_private_for_visibility,
    repository_privacy_payload,
)
from app.models.github import Repository
from app.services import local_repository_visibility as visibility_service
from app.services.local_repo_git import fetch_github_identity


def _make_checkout(root, origin: str | None = None):
    repo = root / "checkout"
    repo.mkdir()
    # A real git checkout: origin resolution must go through the git CLI.
    subprocess.run(
        ["git", "init", "-b", "main", str(repo)], check=True, capture_output=True
    )
    (repo / "app.py").write_text("print(1)\n", encoding="utf-8")
    if origin is not None:
        subprocess.run(
            ["git", "-C", str(repo), "remote", "add", "origin", origin],
            check=True,
            capture_output=True,
        )
    return repo


def _enable_local(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "DEPLOYMENT_MODE", "self_hosted")
    monkeypatch.setattr(settings, "ALLOW_LOCAL_REPOSITORIES", True)
    monkeypatch.setattr(settings, "LOCAL_REPO_ROOTS", str(tmp_path))


def _no_network(monkeypatch, result=None):
    """Replace the GitHub call and record every invocation."""

    calls: list[dict] = []

    async def _fake(owner, name, *, token=None):
        calls.append({"owner": owner, "name": name, "token": token})
        return result

    monkeypatch.setattr(
        "app.services.local_repository_visibility.fetch_github_identity", _fake
    )
    return calls


# ---------------------------------------------------------------------------
# Pure helpers
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        ({"visibility": "internal", "private": True}, "internal"),
        ({"visibility": "public", "private": False}, "public"),
        ({"visibility": "private"}, "private"),
        ({"private": True}, "private"),
        ({"private": False}, "public"),
        ({"visibility": "nonsense", "private": True}, "private"),
        ({}, "unknown"),
        (None, "unknown"),
    ],
)
def test_github_visibility_never_guesses(payload, expected):
    assert github_visibility(payload) == expected


@pytest.mark.parametrize(
    ("visibility", "expected"),
    [
        ("private", True),
        ("public", False),
        ("internal", False),
        ("unknown", None),
        (None, None),
        ("", None),
    ],
)
def test_is_private_is_derived_from_visibility(visibility, expected):
    assert is_private_for_visibility(visibility) is expected


# ---------------------------------------------------------------------------
# Repository creation and read shape
# ---------------------------------------------------------------------------


def test_new_local_repository_has_unknown_visibility_not_a_default(
    client, monkeypatch, tmp_path
):
    _no_network(monkeypatch)
    repo_path = _make_checkout(tmp_path)
    _enable_local(monkeypatch, tmp_path)

    created = client.post("/api/v1/repositories/local", json={"path": str(repo_path)})
    assert created.status_code == 201, created.text
    body = created.json()
    # No remote was verified: the row must not claim either visibility.
    assert body["visibility"] == "unknown"
    assert body["is_private"] is None
    assert str(repo_path) not in created.text


@pytest.mark.asyncio
async def test_git_endpoint_uses_the_cached_visibility_without_calling_github(
    client, test_db, monkeypatch, tmp_path
):
    """A cached value is authoritative: opening must not hit GitHub again."""
    calls = _no_network(monkeypatch)
    repo_path = _make_checkout(tmp_path, origin="https://github.com/octo/demo.git")
    _enable_local(monkeypatch, tmp_path)

    created = client.post("/api/v1/repositories/local", json={"path": str(repo_path)})
    assert created.status_code == 201, created.text
    repo_id = created.json()["id"]

    # Pretend a previous verification stored the answer on the row.
    from sqlalchemy import select

    repo = (
        await test_db.execute(
            select(Repository).where(Repository.id == uuid.UUID(repo_id))
        )
    ).scalars().first()
    assert repo is not None
    repo.visibility = "private"
    repo.is_private = True
    repo.visibility_fetched_at = datetime.now(UTC)
    repo.source_metadata = {
        **(repo.source_metadata or {}),
        "github_identity": {
            "owner": "octo",
            "repo": "demo",
            "avatar_url": "https://avatars.githubusercontent.com/u/1",
            "visibility": "private",
            "is_private": True,
        },
    }
    test_db.add(repo)
    await test_db.commit()

    listed = client.get("/api/v1/repositories/local")
    assert listed.status_code == 200, listed.text
    row = next(item for item in listed.json() if item["id"] == repo_id)
    assert row["visibility"] == "private"
    assert row["is_private"] is True

    git_info = client.get(f"/api/v1/repositories/local/{repo_id}/git")
    assert git_info.status_code == 200, git_info.text
    assert git_info.json()["visibility"] == "private"
    assert git_info.json()["is_private"] is True
    assert git_info.json()["github"]["avatar_url"].startswith("https://avatars.")
    assert calls == [], "a fresh cached visibility must not be re-fetched"
    assert str(repo_path) not in git_info.text


def test_refresh_re_verifies_and_caches_a_private_repository(
    client, monkeypatch, tmp_path
):
    calls = _no_network(
        monkeypatch,
        result={
            "owner": "octo",
            "repo": "demo",
            "avatar_url": "https://avatars.githubusercontent.com/u/1",
            "visibility": "private",
            "is_private": True,
        },
    )
    repo_path = _make_checkout(tmp_path, origin="https://github.com/octo/demo.git")
    _enable_local(monkeypatch, tmp_path)

    created = client.post("/api/v1/repositories/local", json={"path": str(repo_path)})
    assert created.status_code == 201, created.text
    repo_id = created.json()["id"]

    refreshed = client.get(f"/api/v1/repositories/local/{repo_id}/git?refresh=true")
    assert refreshed.status_code == 200, refreshed.text
    body = refreshed.json()
    assert body["visibility"] == "private"
    assert body["is_private"] is True
    assert body["github"]["visibility"] == "private"
    assert len(calls) == 1
    assert calls[0]["owner"] == "octo"
    assert str(repo_path) not in refreshed.text

    # Cached afterwards: the next read makes no network call.
    listed = client.get("/api/v1/repositories/local")
    row = next(item for item in listed.json() if item["id"] == repo_id)
    assert row["visibility"] == "private"
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_failed_lookup_does_not_downgrade_a_verified_visibility(
    client, test_db, monkeypatch, tmp_path
):
    _no_network(monkeypatch, result=None)
    repo_path = _make_checkout(tmp_path, origin="https://github.com/octo/demo.git")
    _enable_local(monkeypatch, tmp_path)

    created = client.post("/api/v1/repositories/local", json={"path": str(repo_path)})
    assert created.status_code == 201, created.text
    repo_id = created.json()["id"]

    from sqlalchemy import select

    repo = (
        await test_db.execute(
            select(Repository).where(Repository.id == uuid.UUID(repo_id))
        )
    ).scalars().first()
    repo.visibility = "public"
    repo.is_private = False
    repo.visibility_fetched_at = datetime.now(UTC) - timedelta(days=2)
    test_db.add(repo)
    await test_db.commit()

    # Stale cache + refresh, but GitHub is unreachable: keep the known value.
    refreshed = client.get(f"/api/v1/repositories/local/{repo_id}/git?refresh=true")
    assert refreshed.status_code == 200, refreshed.text
    assert refreshed.json()["visibility"] == "public"
    assert refreshed.json()["is_private"] is False


def test_cache_freshness_window():
    now = datetime.now(UTC)
    fresh = Repository(
        name="demo",
        full_name="local/abcdef12-demo",
        source_kind="local_fs",
        visibility="public",
        is_private=False,
        visibility_fetched_at=now - timedelta(hours=1),
    )
    stale = Repository(
        name="demo",
        full_name="local/abcdef12-demo",
        source_kind="local_fs",
        visibility="public",
        is_private=False,
        visibility_fetched_at=now - timedelta(days=2),
    )
    unknown = Repository(
        name="demo",
        full_name="local/abcdef12-demo",
        source_kind="local_fs",
        visibility="unknown",
        is_private=None,
        visibility_fetched_at=None,
    )
    assert visibility_service._is_cache_fresh(fresh, now) is True
    assert visibility_service._is_cache_fresh(stale, now) is False
    assert visibility_service._is_cache_fresh(unknown, now) is False

    # An unverified row is retried after UNKNOWN_RETRY, not pinned for a day.
    unknown_recent = Repository(
        name="demo",
        full_name="local/abcdef12-demo",
        source_kind="local_fs",
        visibility="unknown",
        is_private=None,
        visibility_fetched_at=now - timedelta(minutes=1),
    )
    unknown_old = Repository(
        name="demo",
        full_name="local/abcdef12-demo",
        source_kind="local_fs",
        visibility="unknown",
        is_private=None,
        visibility_fetched_at=now - timedelta(hours=1),
    )
    assert visibility_service._is_cache_fresh(unknown_recent, now) is True
    assert visibility_service._is_cache_fresh(unknown_old, now) is False


@pytest.mark.asyncio
async def test_stale_unknown_is_reverified_on_a_plain_read(
    client, test_db, monkeypatch, tmp_path
):
    """A failed lookup used to pin Unknown for 24h; a normal card read must retry."""
    calls = _no_network(
        monkeypatch,
        result={
            "owner": "d-kavinraja",
            "repo": "test-revora",
            "avatar_url": None,
            "visibility": "private",
            "is_private": True,
        },
    )
    repo_path = _make_checkout(
        tmp_path, origin="https://github.com/d-kavinraja/test-revora.git"
    )
    _enable_local(monkeypatch, tmp_path)
    created = client.post("/api/v1/repositories/local", json={"path": str(repo_path)})
    assert created.status_code == 201, created.text
    repo_id = uuid.UUID(created.json()["id"])

    from sqlalchemy import select

    repo = (
        await test_db.execute(select(Repository).where(Repository.id == repo_id))
    ).scalars().first()
    assert repo is not None
    # The state left behind by a failed lookup an hour ago.
    repo.visibility = "unknown"
    repo.is_private = None
    repo.visibility_fetched_at = datetime.now(UTC) - timedelta(hours=1)
    test_db.add(repo)
    await test_db.commit()

    # No ?refresh: the ordinary git read the card performs.
    git_info = client.get(f"/api/v1/repositories/local/{repo_id}/git")
    assert git_info.status_code == 200, git_info.text
    assert git_info.json()["visibility"] == "private"
    assert git_info.json()["is_private"] is True
    assert len(calls) == 1

    # A verified value is authoritative again: no further GitHub call.
    again = client.get(f"/api/v1/repositories/local/{repo_id}/git")
    assert again.status_code == 200, again.text
    assert again.json()["visibility"] == "private"
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_fetch_github_identity_sends_no_token_by_default(monkeypatch):
    """Unauthenticated calls stay anonymous; authenticated ones carry the token."""
    seen: list[dict] = []

    class _Response:
        status_code = 200

        @staticmethod
        def json():
            # Real GitHub repo payloads carry the avatar on `owner`, not at
            # the top level; reading the top level silently yielded None.
            return {
                "owner": {"avatar_url": "https://avatars.githubusercontent.com/u/1?v=4"},
                "visibility": "public",
                "private": False,
            }

    class _Client:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url, headers=None):
            seen.append({"url": url, "headers": headers or {}})
            return _Response()

    monkeypatch.setattr("app.services.local_repo_git.httpx.AsyncClient", _Client)
    monkeypatch.setattr("app.services.local_repo_git._GITHUB_IDENTITY_CACHE", {})

    anon = await fetch_github_identity("octo", "demo")
    assert anon is not None and anon["visibility"] == "public"
    assert anon["avatar_url"] == "https://avatars.githubusercontent.com/u/1?v=4"
    assert "Authorization" not in seen[0]["headers"]

    authed = await fetch_github_identity("octo", "demo", token="tok-123")
    assert authed is not None
    assert seen[1]["headers"]["Authorization"] == "Bearer tok-123"


@pytest.mark.asyncio
async def test_fetch_github_identity_reads_a_private_404_as_private(monkeypatch):
    """Anonymous GitHub hides private repositories behind 404.

    The remote came from a local checkout, so a 404 for an anonymous call
    means the repository exists but is not public. With a token the same
    status only means "no access" and must stay unknown.
    """
    class _Response:
        status_code = 404

        @staticmethod
        def json():
            return {"message": "Not Found"}

    class _Client:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url, headers=None):
            return _Response()

    monkeypatch.setattr("app.services.local_repo_git.httpx.AsyncClient", _Client)
    monkeypatch.setattr("app.services.local_repo_git._GITHUB_IDENTITY_CACHE", {})

    anon = await fetch_github_identity("d-kavinraja", "test-revora")
    assert anon is not None
    assert anon["visibility"] == "private"
    assert anon["is_private"] is True
    assert anon["visibility_source"] == "anonymous_not_found"
    assert anon["owner"] == "d-kavinraja"

    # A token that cannot see the repository proves nothing.
    monkeypatch.setattr("app.services.local_repo_git._GITHUB_IDENTITY_CACHE", {})
    authed = await fetch_github_identity("d-kavinraja", "test-revora", token="tok-123")
    assert authed is None

@pytest.mark.parametrize(
    ("visibility", "expected"),
    [
        ("public", {"visibility": "public", "private": False}),
        ("private", {"visibility": "private", "private": True}),
        ("internal", {"visibility": "internal", "private": False}),
        ("unknown", {"visibility": "unknown"}),
        (None, {"visibility": "unknown"}),
        ("bogus", {"visibility": "unknown"}),
    ],
)
def test_privacy_payload_never_asserts_public_when_unknown(visibility, expected):
    """A model-facing repository payload must not turn unknown into public."""
    payload = repository_privacy_payload(visibility)
    assert payload == expected


def test_privacy_payload_keeps_json_types_stable_for_known_values():
    for visibility in ("public", "private", "internal"):
        payload = repository_privacy_payload(visibility)
        assert isinstance(payload["visibility"], str)
        assert isinstance(payload["private"], bool)


def test_visibility_error_code_strips_token_url_and_absolute_path():
    detail = (
        "GET https://api.github.com/repos/octo/demo failed: "
        "token=ghp_a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8 "
        "at C:\\Users\\sec\\checkout\\demo"
    )
    code = visibility_service.visibility_error_code(detail)
    assert "ghp_a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8" not in code
    assert "api.github.com" not in code
    assert "C:\\Users" not in code
    assert "/Users/" not in code
    assert len(code) <= 120


def test_visibility_error_code_defaults_to_a_stable_code():
    assert visibility_service.visibility_error_code() == "github_identity_unavailable"
    assert visibility_service.visibility_error_code("") == "github_identity_unavailable"


@pytest.mark.asyncio
async def test_failed_lookup_stores_a_safe_error_code(
    client, test_db, monkeypatch, tmp_path, mock_user
):
    _no_network(monkeypatch)
    repo_path = _make_checkout(tmp_path, origin="https://github.com/octo/demo.git")
    _enable_local(monkeypatch, tmp_path)
    created = client.post("/api/v1/repositories/local", json={"path": str(repo_path)})
    assert created.status_code == 201, created.text
    repo_id = uuid.UUID(created.json()["id"])

    from sqlalchemy import select

    repo = (
        await test_db.execute(select(Repository).where(Repository.id == repo_id))
    ).scalars().first()
    assert repo is not None
    await visibility_service.resolve_local_visibility(
        test_db,
        mock_user,
        repo,
        origin="https://github.com/octo/demo.git",
        refresh=True,
    )
    assert repo.visibility == "unknown"
    assert repr(repo.source_metadata).find("C:\\Users") == -1
    assert (repo.source_metadata or {}).get("visibility_error") == (
        "github_identity_unavailable"
    )


@pytest.mark.asyncio
async def test_failed_lookup_falls_back_to_the_synced_github_row(
    client, test_db, monkeypatch, tmp_path, mock_user
):
    """A private repo the live lookup cannot see still resolves via sync."""
    _no_network(monkeypatch, result=None)
    repo_path = _make_checkout(tmp_path, origin="https://github.com/octo/demo.git")
    _enable_local(monkeypatch, tmp_path)
    created = client.post("/api/v1/repositories/local", json={"path": str(repo_path)})
    assert created.status_code == 201, created.text
    repo_id = uuid.UUID(created.json()["id"])

    # The same remote already synced from GitHub for this account.
    synced = Repository(
        owner_id=mock_user.id,
        github_id=987654321,
        source_kind="github",
        full_name="octo/demo",
        name="demo",
        visibility="private",
        is_private=True,
        source_metadata={
            "github_identity": {
                "owner": "octo",
                "repo": "demo",
                "avatar_url": "https://avatars.githubusercontent.com/u/1",
                "visibility": "private",
                "is_private": True,
            }
        },
    )
    test_db.add(synced)
    await test_db.commit()

    from sqlalchemy import select

    repo = (
        await test_db.execute(
            select(Repository).where(Repository.id == repo_id)
        )
    ).scalars().first()
    assert repo is not None
    identity = await visibility_service.resolve_local_visibility(
        test_db,
        mock_user,
        repo,
        origin="https://github.com/octo/demo.git",
        refresh=True,
    )
    assert identity is not None
    assert identity["visibility"] == "private"
    assert identity["avatar_url"] == "https://avatars.githubusercontent.com/u/1"
    assert repo.visibility == "private"
    assert repo.is_private is True
