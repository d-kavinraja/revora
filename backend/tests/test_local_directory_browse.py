"""Sandboxed host directory browser for the Connect Local Repository picker."""

from __future__ import annotations

import os

import pytest

from app.core.config import settings
from app.repositories.local_paths import LocalRepositoryError, browse_local_directory


def _checkout(root, name: str, *, git: bool = True):
    repo = root / name
    repo.mkdir()
    if git:
        (repo / ".git").mkdir()
    (repo / "app.py").write_text("print(1)\n", encoding="utf-8")
    return repo


def _enable(monkeypatch, roots):
    monkeypatch.setattr(settings, "DEPLOYMENT_MODE", "self_hosted")
    monkeypatch.setattr(settings, "ALLOW_LOCAL_REPOSITORIES", True)
    monkeypatch.setattr(settings, "LOCAL_REPO_ROOTS", ",".join(str(r) for r in roots))
    monkeypatch.setattr(settings, "LOCAL_REPO_ALLOW_UNC", False)
    monkeypatch.setattr(settings, "LOCAL_REPO_FOLLOW_SYMLINKS", False)


def test_browse_overview_lists_configured_roots(client, monkeypatch, tmp_path):
    first = tmp_path / "alpha-root"
    second = tmp_path / "beta-root"
    first.mkdir()
    second.mkdir()
    _checkout(first, "checkout")
    _enable(monkeypatch, [first, second])

    response = client.get("/api/v1/repositories/local/browse")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["current_path"] is None
    assert body["parent_path"] is None
    assert body["can_select"] is False
    assert [root["label"] for root in body["roots"]] == ["alpha-root", "beta-root"]
    assert {entry["name"] for entry in body["entries"]} == {"alpha-root", "beta-root"}


def test_browse_lists_git_first_and_skips_noise_dirs(client, monkeypatch, tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    _checkout(root, "zeta-repo")
    _checkout(root, "alpha-plain", git=False)
    for noise in ("node_modules", "__pycache__", ".venv", ".hidden-project"):
        (root / noise).mkdir()
    _enable(monkeypatch, [root])

    response = client.get("/api/v1/repositories/local/browse", params={"path": str(root)})

    assert response.status_code == 200, response.text
    body = response.json()
    names = [entry["name"] for entry in body["entries"]]
    # Git repositories first, then alphabetical; noise folders never listed.
    assert names == ["zeta-repo", "alpha-plain"]
    assert body["entries"][0]["is_git_repo"] is True
    assert body["entries"][1]["is_git_repo"] is False
    assert body["current_path"] == str(root.resolve())
    assert body["parent_path"] is None  # already at a root
    assert body["can_select"] is True
    assert {root["label"] for root in body["roots"]} == {"root"}


def test_browse_navigates_into_subdirectories_and_back(client, monkeypatch, tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    repo = _checkout(root, "repo")
    nested = repo / "packages"
    nested.mkdir()
    _enable(monkeypatch, [root])

    inside = client.get(
        "/api/v1/repositories/local/browse", params={"path": str(nested)}
    )
    assert inside.status_code == 200, inside.text
    body = inside.json()
    assert body["current_path"] == str(nested.resolve())
    # The flag describes this directory, not its parent checkout.
    assert body["is_git_repo"] is False
    assert body["parent_path"] == str(repo.resolve())

    up = client.get(
        "/api/v1/repositories/local/browse", params={"path": body["parent_path"]}
    )
    assert up.status_code == 200, up.text
    assert [entry["name"] for entry in up.json()["entries"]] == ["packages"]


def test_browse_rejects_paths_outside_the_roots(client, monkeypatch, tmp_path):
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    outside = _checkout(tmp_path, "outside")
    _enable(monkeypatch, [allowed])

    response = client.get(
        "/api/v1/repositories/local/browse", params={"path": str(outside)}
    )

    assert response.status_code == 403, response.text
    assert str(outside) not in response.text


def test_browse_blocks_parent_traversal(client, monkeypatch, tmp_path):
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    (allowed / "child").mkdir()
    outside = _checkout(tmp_path, "outside")
    _enable(monkeypatch, [allowed])

    traversal = client.get(
        "/api/v1/repositories/local/browse",
        params={"path": str(allowed / "child" / ".." / ".." / outside.name)},
    )

    assert traversal.status_code == 400, traversal.text
    assert "outside" not in traversal.text

    # A traversal segment is rejected even when it resolves back inside.
    sneaky = client.get(
        "/api/v1/repositories/local/browse",
        params={"path": f"{allowed}/nested/../child"},
    )
    assert sneaky.status_code == 400, sneaky.text


def test_browse_rejects_symlink_escape_and_hides_escaping_entries(
    client, monkeypatch, tmp_path
):
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    outside = _checkout(tmp_path, "outside")
    link = allowed / "linked"
    try:
        link.symlink_to(outside, target_is_directory=True)
    except (OSError, NotImplementedError):
        # Windows without developer mode: a directory junction needs no
        # privilege and exercises the same escape check.
        if not _make_junction(link, outside):
            pytest.skip("symlinks and junctions unavailable on this host")
    _enable(monkeypatch, [allowed])

    response = client.get(
        "/api/v1/repositories/local/browse", params={"path": str(link)}
    )
    assert response.status_code == 403, response.text

    # Listing the root must not offer the escaping symlink either.
    listing = client.get(
        "/api/v1/repositories/local/browse", params={"path": str(allowed)}
    )
    assert listing.status_code == 200, listing.text
    assert [entry["name"] for entry in listing.json()["entries"]] == []


def test_browse_rejects_relative_unc_and_missing_paths(client, monkeypatch, tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    _enable(monkeypatch, [root])

    relative = client.get(
        "/api/v1/repositories/local/browse", params={"path": "relative/dir"}
    )
    assert relative.status_code == 400, relative.text

    unc = client.get(
        "/api/v1/repositories/local/browse", params={"path": r"\\server\share\repo"}
    )
    assert unc.status_code == 400, unc.text

    missing = client.get(
        "/api/v1/repositories/local/browse",
        params={"path": str(root / "does-not-exist")},
    )
    assert missing.status_code == 404, missing.text


def test_browse_flags_already_connected_checkouts(client, monkeypatch, tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    linked = _checkout(root, "linked-repo")
    _checkout(root, "other-repo")
    _enable(monkeypatch, [root])

    created = client.post(
        "/api/v1/repositories/local", json={"path": str(linked)}
    )
    assert created.status_code == 201, created.text

    response = client.get("/api/v1/repositories/local/browse", params={"path": str(root)})

    assert response.status_code == 200, response.text
    rows = {entry["name"]: entry for entry in response.json()["entries"]}
    assert rows["linked-repo"]["is_already_connected"] is True
    assert rows["other-repo"]["is_already_connected"] is False


def test_browse_is_disabled_in_cloud(client, monkeypatch, tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    monkeypatch.setattr(settings, "DEPLOYMENT_MODE", "cloud")
    monkeypatch.setattr(settings, "ALLOW_LOCAL_REPOSITORIES", True)
    monkeypatch.setattr(settings, "LOCAL_REPO_ROOTS", str(root))

    response = client.get("/api/v1/repositories/local/browse")

    assert response.status_code == 403, response.text


def test_browse_helper_rejects_unc_directly(monkeypatch, tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    monkeypatch.setattr(settings, "LOCAL_REPO_ROOTS", str(root))
    monkeypatch.setattr(settings, "LOCAL_REPO_ALLOW_UNC", False)

    with pytest.raises(LocalRepositoryError) as raised:
        browse_local_directory(r"\\server\share")
    assert raised.value.code in {"unc_not_allowed", "not_a_local_path"}


def _make_junction(link, target) -> bool:
    """Link ``target`` at ``link``: a symlink on POSIX, a junction on Windows
    (where junctions need no privilege and exercise the same escape check)."""
    if os.name != "nt":
        try:
            link.symlink_to(target, target_is_directory=True)
        except (OSError, NotImplementedError):
            return False
        return True

    import shutil
    import subprocess

    if shutil.which("cmd") is None:
        return False
    made = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(link), str(target)],
        capture_output=True,
        text=True,
        check=False,
    )
    return made.returncode == 0


def test_browse_lists_one_row_per_real_directory(client, monkeypatch, tmp_path):
    """A junction and its target must not both become rows with one key."""
    root = tmp_path / "root"
    root.mkdir()
    target = root / "Documents"
    target.mkdir()
    alias = root / "My Documents"
    if not _make_junction(alias, target):
        pytest.skip("junctions unavailable on this host")
    _enable(monkeypatch, [root])

    response = client.get("/api/v1/repositories/local/browse", params={"path": str(root)})

    assert response.status_code == 200, response.text
    paths = [entry["path"] for entry in response.json()["entries"]]
    assert paths == [str(target.resolve())]
    assert len({path.lower() for path in paths}) == len(paths)


def test_browse_collapses_duplicate_targets_when_links_are_followed(
    client, monkeypatch, tmp_path
):
    root = tmp_path / "root"
    root.mkdir()
    target = root / "Documents"
    target.mkdir()
    alias = root / "My Documents"
    if not _make_junction(alias, target):
        pytest.skip("junctions unavailable on this host")
    _enable(monkeypatch, [root])
    monkeypatch.setattr(settings, "LOCAL_REPO_FOLLOW_SYMLINKS", True)

    response = client.get("/api/v1/repositories/local/browse", params={"path": str(root)})

    assert response.status_code == 200, response.text
    paths = [entry["path"].lower() for entry in response.json()["entries"]]
    assert len(paths) == len(set(paths))
