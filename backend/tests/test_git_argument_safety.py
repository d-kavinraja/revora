"""Git argument safety (P1-T5).

Every ref, commit id and path that reaches git is validated first: commit ids
are hex only, refs follow check-ref-format, paths are repo-relative and passed
after `--`. `_run_git` refuses code-executing or file-writing options even if a
caller forgets, so a crafted ref cannot become `--output` or `-c`.
"""

from __future__ import annotations

import asyncio
import subprocess
import uuid

import pytest

from app.core.config import settings
from app.services.local_repo_git import (
    _run_git,
    is_safe_git_path,
    is_safe_git_ref,
    validate_git_sha,
)


@pytest.mark.parametrize(
    "value",
    ["abc1234", "deadbeef" * 5, "ABCDEF0", "1234"],
)
def test_valid_commit_ids_are_accepted(value):
    assert validate_git_sha(value) == value


@pytest.mark.parametrize(
    "value",
    [
        "--output=/tmp/x",
        "-c",
        "HEAD",
        "main",
        "abc",
        "abc123g",
        "abc1234..deadbeef",
        "abc1234;rm -rf /",
        "abc1234 --output=/tmp/x",
        "abc1234\n",
        "../../etc/passwd",
        "",
        None,
        1234,
    ],
)
def test_unsafe_commit_ids_are_rejected(value):
    assert validate_git_sha(value) is None


@pytest.mark.parametrize(
    "value",
    [
        "HEAD",
        "main",
        "origin/main",
        "feature/login-2",
        "refs/heads/main",
        "refs/tags/v1.0.0",
    ],
)
def test_legal_refs_are_accepted(value):
    assert is_safe_git_ref(value) is True


@pytest.mark.parametrize(
    "value",
    [
        "--output=/tmp/x",
        "-c",
        "-",
        "main..evil",
        "main@{1}",
        "main~1",
        "main^",
        "main:",
        "main?",
        "main*",
        "main[",
        "main\\x",
        "a b",
        "refs/heads/x.lock",
        "refs/heads/.hidden",
        "../x",
        "/abs",
        "a//b",
        "main/",
        "main.",
        "@",
        "main\n--output=/tmp/x",
        "x" * 300,
        "",
        None,
    ],
)
def test_unsafe_refs_are_rejected(value):
    assert is_safe_git_ref(value) is False


@pytest.mark.parametrize(
    "value",
    ["src/app.py", "dir with space/file.txt", "a.txt", "src/feature-v2/x_y.py"],
)
def test_legal_paths_are_accepted(value):
    assert is_safe_git_path(value) is True


@pytest.mark.parametrize(
    "value",
    [
        "../etc/passwd",
        "a/../../b",
        "/etc/passwd",
        "C:\\Windows\\system32",
        "C:/Windows/system32",
        "//server/share",
        "a//b",
        "-x",
        "--output=/tmp/x",
        "a\x00b",
        "a\nb",
        "",
        None,
    ],
)
def test_unsafe_paths_are_rejected(value):
    assert is_safe_git_path(value) is False


@pytest.mark.asyncio
async def test_run_git_refuses_dangerous_options(monkeypatch, tmp_path):
    spawned = []

    async def _spawn(*args, **kwargs):
        spawned.append(args)
        raise AssertionError("git was spawned")

    monkeypatch.setattr(
        "app.services.local_repo_git.asyncio.create_subprocess_exec", _spawn
    )
    for arg in ("--output=/tmp/x", "-c", "--upload-pack=touch /tmp/x", "--git-dir=/tmp/x"):
        assert await _run_git([arg, "status"], str(tmp_path)) is None
    assert await _run_git(["status\n--output=/tmp/x"], str(tmp_path)) is None
    assert spawned == []


def _git(repo_path, *args):
    subprocess.run(
        ["git", "-C", str(repo_path), *args],
        check=True,
        capture_output=True,
    )


def _init_git_repo(path):
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-b", "main", str(path)], check=True, capture_output=True)
    (path / "a.txt").write_text("a\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(path), "add", "."], check=True, capture_output=True)
    subprocess.run(
        [
            "git", "-C", str(path),
            "-c", "user.email=t@example.com",
            "-c", "user.name=t",
            "commit", "-m", "init",
        ],
        check=True,
        capture_output=True,
    )


def _local_repo(client, monkeypatch, tmp_path) -> str:
    repo_path = tmp_path / "checkout"
    _init_git_repo(repo_path)
    monkeypatch.setattr(settings, "DEPLOYMENT_MODE", "self_hosted")
    monkeypatch.setattr(settings, "ALLOW_LOCAL_REPOSITORIES", True)
    monkeypatch.setattr(settings, "LOCAL_REPO_ROOTS", str(tmp_path))
    created = client.post(
        "/api/v1/repositories/local", json={"path": str(repo_path)}
    )
    assert created.status_code == 201, created.text
    return created.json()["id"]


def test_commits_route_rejects_flag_shaped_branch(client, monkeypatch, tmp_path):
    repo_id = _local_repo(client, monkeypatch, tmp_path)
    response = client.get(
        f"/api/v1/repositories/local/{repo_id}/git/commits",
        params={"branch": "--output=/tmp/x"},
    )
    assert response.status_code == 422, response.text
    assert response.json()["detail"] == "Invalid branch reference."


def test_commits_route_rejects_revision_expression(client, monkeypatch, tmp_path):
    repo_id = _local_repo(client, monkeypatch, tmp_path)
    response = client.get(
        f"/api/v1/repositories/local/{repo_id}/git/commits",
        params={"branch": "main..evil"},
    )
    assert response.status_code == 422, response.text


def test_commit_route_rejects_non_hex_sha(client, monkeypatch, tmp_path):
    repo_id = _local_repo(client, monkeypatch, tmp_path)
    response = client.get(
        f"/api/v1/repositories/local/{repo_id}/git/commits/-c"
    )
    assert response.status_code == 422, response.text
    assert response.json()["detail"] == "Invalid commit reference."


def test_diff_route_rejects_flag_shaped_sha(client, monkeypatch, tmp_path):
    repo_id = _local_repo(client, monkeypatch, tmp_path)
    response = client.get(
        f"/api/v1/repositories/local/{repo_id}/git/diff",
        params={"sha": "--output=/tmp/x"},
    )
    assert response.status_code == 422, response.text


def test_diff_route_rejects_traversal_and_absolute_paths(client, monkeypatch, tmp_path):
    repo_id = _local_repo(client, monkeypatch, tmp_path)
    for bad in ("../etc/passwd", "/etc/passwd", "..\\secret"):
        response = client.get(
            f"/api/v1/repositories/local/{repo_id}/git/diff",
            params={"path": bad},
        )
        assert response.status_code == 422, (bad, response.text)


def test_invalid_arguments_are_rejected_before_touching_the_repository(client):
    """A nonexistent repo still yields 422 for a bad argument, not 404."""
    response = client.get(
        f"/api/v1/repositories/local/{uuid.uuid4()}/git/commits",
        params={"branch": "-c"},
    )
    assert response.status_code == 422, response.text


@pytest.mark.asyncio
async def test_commit_detail_refuses_injected_sha(tmp_path):
    from app.services.local_repo_git import commit_detail

    repo_path = tmp_path / "checkout"
    _init_git_repo(repo_path)
    assert await commit_detail(str(repo_path), "--output=/tmp/x") is None
    assert await commit_detail(str(repo_path), "HEAD") is None


def test_valid_hex_after_validation_reaches_git(tmp_path):
    from app.services.local_repo_git import commit_detail

    repo_path = tmp_path / "checkout"
    _init_git_repo(repo_path)
    full = subprocess.run(
        ["git", "-C", str(repo_path), "rev-parse", "HEAD"],
        check=True, capture_output=True, text=True,
    ).stdout.strip()
    detail = asyncio.run(commit_detail(str(repo_path), full[:7]))
    assert detail is not None
    assert detail["sha"] == full
