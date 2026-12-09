"""Owner-scoped local repository source tests."""

from __future__ import annotations

import uuid

import pytest

from app.core.config import settings
from app.models.user import User
from app.services.local_repository_service import local_repository_service


def _make_checkout(root):
    repo = root / "checkout"
    repo.mkdir()
    (repo / ".git").mkdir()
    (repo / "app.py").write_text("print(1)\n", encoding="utf-8")
    return repo


def test_register_local_repository_returns_metadata_without_path(client, test_db, monkeypatch, tmp_path):
    repo_path = _make_checkout(tmp_path)
    monkeypatch.setattr(settings, "DEPLOYMENT_MODE", "self_hosted")
    monkeypatch.setattr(settings, "ALLOW_LOCAL_REPOSITORIES", True)
    monkeypatch.setattr(settings, "LOCAL_REPO_ROOTS", str(tmp_path))

    response = client.post(
        "/api/v1/repositories/local",
        json={"path": str(repo_path), "label": "My checkout"},
    )

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["source_kind"] == "local_fs"
    assert body["name"] == "My checkout"
    assert body["is_git"] is True
    assert body["file_count"] >= 1
    assert str(repo_path) not in response.text

    listed = client.get("/api/v1/repositories/local")
    assert listed.status_code == 200
    assert len(listed.json()) == 1
    assert str(repo_path) not in listed.text

    combined = client.get("/api/v1/repositories")
    assert combined.status_code == 200
    combined_row = next(item for item in combined.json() if item["id"] == body["id"])
    assert combined_row["file_count"] == body["file_count"]
    assert combined_row["total_bytes"] == body["total_bytes"]
    assert combined_row["analysis_status"] == body["analysis_status"]
    assert str(repo_path) not in combined.text

    duplicate = client.post(
        "/api/v1/repositories/local",
        json={"path": str(repo_path)},
    )
    assert duplicate.status_code == 409


def test_local_repository_disconnect_soft_removes(client, monkeypatch, tmp_path):
    repo_path = _make_checkout(tmp_path)
    monkeypatch.setattr(settings, "DEPLOYMENT_MODE", "self_hosted")
    monkeypatch.setattr(settings, "ALLOW_LOCAL_REPOSITORIES", True)
    monkeypatch.setattr(settings, "LOCAL_REPO_ROOTS", str(tmp_path))

    created = client.post(
        "/api/v1/repositories/local",
        json={"path": str(repo_path)},
    )
    assert created.status_code == 201, created.text
    repo_id = created.json()["id"]

    removed = client.delete(f"/api/v1/repositories/local/{repo_id}")
    assert removed.status_code == 204, removed.text

    assert client.get("/api/v1/repositories/local").json() == []
    removed_list = client.get("/api/v1/repositories?include_removed=true")
    assert removed_list.status_code == 200
    assert any(row["id"] == repo_id for row in removed_list.json())

    restored = client.post(
        "/api/v1/repositories/local",
        json={"path": str(repo_path), "label": "Reconnected"},
    )
    assert restored.status_code == 201, restored.text
    assert restored.json()["id"] == repo_id
    assert restored.json()["name"] == "Reconnected"


@pytest.mark.asyncio
async def test_local_repository_is_owner_scoped(client, test_db, monkeypatch, tmp_path, mock_user):
    repo_path = _make_checkout(tmp_path)
    monkeypatch.setattr(settings, "DEPLOYMENT_MODE", "self_hosted")
    monkeypatch.setattr(settings, "ALLOW_LOCAL_REPOSITORIES", True)
    monkeypatch.setattr(settings, "LOCAL_REPO_ROOTS", str(tmp_path))

    response = client.post(
        "/api/v1/repositories/local",
        json={"path": str(repo_path)},
    )
    assert response.status_code == 201, response.text
    repo_id = uuid.UUID(response.json()["id"])

    other = User(
        id=uuid.uuid4(),
        name="Other User",
        email="other@example.com",
        role="user",
        is_verified=True,
    )
    test_db.add(other)
    await test_db.commit()

    owned = await local_repository_service.get_owned(test_db, mock_user, repo_id)
    assert owned is not None
    denied = await local_repository_service.get_owned(test_db, other, repo_id)
    assert denied is None


def test_local_repository_rejects_outside_root_and_unc(client, monkeypatch, tmp_path):
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    outside = _make_checkout(tmp_path)
    monkeypatch.setattr(settings, "DEPLOYMENT_MODE", "local")
    monkeypatch.setattr(settings, "ALLOW_LOCAL_REPOSITORIES", True)
    monkeypatch.setattr(settings, "LOCAL_REPO_ROOTS", str(allowed))
    monkeypatch.setattr(settings, "LOCAL_REPO_ALLOW_UNC", False)

    outside_response = client.post(
        "/api/v1/repositories/local",
        json={"path": str(outside)},
    )
    assert outside_response.status_code == 422

    unc_response = client.post(
        "/api/v1/repositories/local",
        json={"path": r"\\server\share\repo"},
    )
    assert unc_response.status_code == 422


def test_local_repository_is_disabled_in_cloud(client, monkeypatch, tmp_path):
    repo_path = _make_checkout(tmp_path)
    monkeypatch.setattr(settings, "DEPLOYMENT_MODE", "cloud")
    monkeypatch.setattr(settings, "ALLOW_LOCAL_REPOSITORIES", True)
    monkeypatch.setattr(settings, "LOCAL_REPO_ROOTS", str(tmp_path))

    response = client.post(
        "/api/v1/repositories/local",
        json={"path": str(repo_path)},
    )
    assert response.status_code == 403


def test_local_repository_rejects_symlink_escape(client, monkeypatch, tmp_path):
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    outside = _make_checkout(tmp_path)
    link = allowed / "linked"
    try:
        link.symlink_to(outside, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks unavailable on this host")

    monkeypatch.setattr(settings, "DEPLOYMENT_MODE", "self_hosted")
    monkeypatch.setattr(settings, "ALLOW_LOCAL_REPOSITORIES", True)
    monkeypatch.setattr(settings, "LOCAL_REPO_ROOTS", str(allowed))
    monkeypatch.setattr(settings, "LOCAL_REPO_FOLLOW_SYMLINKS", False)

    response = client.post(
        "/api/v1/repositories/local",
        json={"path": str(link)},
    )
    assert response.status_code == 422
