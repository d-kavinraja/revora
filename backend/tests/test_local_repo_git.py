"""Tests for read-only local repository git introspection."""

from __future__ import annotations

import asyncio
import subprocess

from app.core.config import settings
from app.services import local_repo_git as local_repo_git_module
from app.services.local_repo_git import (
    _detect_primary_language,
    commit_detail,
    get_local_git_info,
    github_avatar_for_email,
    is_safe_health_url,
    list_branches,
    list_commits,
    parse_github_remote,
    repo_about,
)


def _git(repo_path, *args):
    subprocess.run(
        ["git", "-C", str(repo_path), *args],
        check=True,
        capture_output=True,
    )


def _init_git_repo(path):
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        ["git", "init", "-b", "main", str(path)],
        check=True,
        capture_output=True,
    )
    (path / "a.txt").write_text("a\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(path), "add", "."], check=True, capture_output=True)
    subprocess.run(
        [
            "git",
            "-C",
            str(path),
            "-c",
            "user.email=t@example.com",
            "-c",
            "user.name=t",
            "commit",
            "-m",
            "init",
        ],
        check=True,
        capture_output=True,
    )


def test_parse_github_remote_supported():
    assert parse_github_remote("https://github.com/owner/repo.git") == ("owner", "repo")
    assert parse_github_remote("https://github.com/owner/repo") == ("owner", "repo")
    assert parse_github_remote("git@github.com:owner/repo.git") == ("owner", "repo")
    assert parse_github_remote("ssh://git@github.com/owner/repo.git") == ("owner", "repo")


def test_parse_github_remote_unsupported():
    assert parse_github_remote("https://gitlab.com/owner/repo") is None
    assert parse_github_remote(None) is None
    assert parse_github_remote("https://github.com/owner") is None


def test_is_safe_health_url():
    assert is_safe_health_url("http://localhost:3000/health")
    assert is_safe_health_url("https://example.com/hc")
    assert not is_safe_health_url("javascript:alert(1)")
    assert not is_safe_health_url("http://user:pass@example.com/hc")
    assert not is_safe_health_url("http://example.com/hc#frag")
    assert not is_safe_health_url("")


def test_get_local_git_info_clean_repo(tmp_path):
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    info = asyncio.run(get_local_git_info(str(repo)))
    assert info["has_remote"] is False
    assert info["status"] == "clean"
    assert info["branch"] == "main"
    assert info["latest_commit"]


def test_get_local_git_info_non_git_dir(tmp_path):
    plain = tmp_path / "plain"
    plain.mkdir()
    info = asyncio.run(get_local_git_info(str(plain)))
    assert info["has_remote"] is False
    assert info["status"] == "unknown"
    assert info["branch"] is None
    assert info["latest_commit"] is None


def test_local_repository_git_endpoint(client, test_db, monkeypatch, tmp_path):
    repo_path = tmp_path / "checkout"
    _init_git_repo(repo_path)
    monkeypatch.setattr(settings, "DEPLOYMENT_MODE", "self_hosted")
    monkeypatch.setattr(settings, "ALLOW_LOCAL_REPOSITORIES", True)
    monkeypatch.setattr(settings, "LOCAL_REPO_ROOTS", str(tmp_path))

    response = client.post(
        "/api/v1/repositories/local",
        json={"path": str(repo_path), "label": "Git checkout"},
    )
    assert response.status_code == 201, response.text
    repo_id = response.json()["id"]

    git_response = client.get(f"/api/v1/repositories/local/{repo_id}/git")
    assert git_response.status_code == 200, git_response.text
    body = git_response.json()
    assert body["has_remote"] is False
    assert body["status"] == "clean"
    assert body["branch"] == "main"
    assert body["latest_commit"]
    assert str(repo_path) not in git_response.text


def test_list_branches_and_commits(tmp_path):
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    branches = asyncio.run(list_branches(str(repo)))
    assert branches["current_branch"] == "main"
    assert any(b["name"] == "main" and b["is_current"] for b in branches["branches"])

    commits = asyncio.run(list_commits(str(repo), limit=10))
    assert commits["branch"] == "HEAD"
    assert commits["total"] == 1
    assert len(commits["commits"]) == 1
    assert commits["commits"][0]["subject"] == "init"


def test_commit_detail_and_about(tmp_path):
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    commits = asyncio.run(list_commits(str(repo)))
    sha = commits["commits"][0]["sha"]

    detail = asyncio.run(commit_detail(str(repo), sha))
    assert detail is not None
    assert detail["sha"] == sha
    assert detail["files_changed"] == 1
    assert detail["files"][0]["path"] == "a.txt"

    about = asyncio.run(repo_about(str(repo)))
    assert about["current_branch"] == "main"
    assert about["total_commits"] == 1
    assert about["total_contributors"] >= 1


def _register_local_repo(client, monkeypatch, tmp_path, repo_path):
    monkeypatch.setattr(settings, "DEPLOYMENT_MODE", "self_hosted")
    monkeypatch.setattr(settings, "ALLOW_LOCAL_REPOSITORIES", True)
    monkeypatch.setattr(settings, "LOCAL_REPO_ROOTS", str(tmp_path))
    response = client.post(
        "/api/v1/repositories/local",
        json={"path": str(repo_path), "label": "Git checkout"},
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def test_local_repository_git_explorer_endpoints(client, test_db, monkeypatch, tmp_path):
    repo_path = tmp_path / "checkout"
    _init_git_repo(repo_path)
    repo_id = _register_local_repo(client, monkeypatch, tmp_path, repo_path)
    base = f"/api/v1/repositories/local/{repo_id}/git"

    branches = client.get(f"{base}/branches")
    assert branches.status_code == 200, branches.text
    assert branches.json()["current_branch"] == "main"

    commits = client.get(f"{base}/commits", params={"limit": 10})
    assert commits.status_code == 200, commits.text
    commit = commits.json()["commits"][0]
    sha = commit["sha"]

    detail = client.get(f"{base}/commits/{sha}")
    assert detail.status_code == 200, detail.text
    assert detail.json()["files_changed"] == 1

    files = client.get(f"{base}/commits/{sha}/files")
    assert files.status_code == 200, files.text
    assert files.json()["files"][0]["path"] == "a.txt"

    about = client.get(f"{base}/about")
    assert about.status_code == 200, about.text
    assert about.json()["current_branch"] == "main"

    # No local path leaks in any payload.
    assert str(repo_path) not in branches.text
    assert str(repo_path) not in commits.text
    assert str(repo_path) not in about.text


def test_local_repository_diff_endpoint(client, test_db, monkeypatch, tmp_path):
    repo_path = tmp_path / "checkout"
    _init_git_repo(repo_path)
    repo_id = _register_local_repo(client, monkeypatch, tmp_path, repo_path)
    base = f"/api/v1/repositories/local/{repo_id}/git"

    # Working-tree change -> non-empty structured diff.
    (repo_path / "a.txt").write_text("a\nb\n", encoding="utf-8")
    diff = client.get(f"{base}/diff")
    assert diff.status_code == 200, diff.text
    body = diff.json()
    assert body["files"], body
    assert body["files"][0]["path"] == "a.txt"
    assert body["files"][0]["insertions"] >= 1
    assert str(repo_path) not in diff.text

    # Commit diff via sha.
    commits = client.get(f"{base}/commits", params={"limit": 1}).json()["commits"]
    sha = commits[0]["sha"]
    commit_diff = client.get(f"{base}/diff", params={"sha": sha})
    assert commit_diff.status_code == 200, commit_diff.text
    assert commit_diff.json()["files"][0]["path"] == "a.txt"

    # Path filter that escapes the repo is rejected.
    bad = client.get(f"{base}/diff", params={"path": "../secrets.txt"})
    assert bad.status_code == 422


def _commit(repo_path, message, *extra_args):
    subprocess.run(
        [
            "git",
            "-C",
            str(repo_path),
            "-c",
            "user.name=t",
            "-c",
            "user.email=t@example.com",
            "commit",
            "-m",
            message,
            *extra_args,
        ],
        check=True,
        capture_output=True,
    )


def test_github_avatar_for_email():
    assert (
        github_avatar_for_email("49699333+dependabot[bot]@users.noreply.github.com")
        == "https://github.com/dependabot.png?size=80"
    )
    assert (
        github_avatar_for_email("octocat@users.noreply.github.com")
        == "https://github.com/octocat.png?size=80"
    )
    assert github_avatar_for_email("person@example.com") is None
    assert github_avatar_for_email(None) is None
    assert github_avatar_for_email("-bad@users.noreply.github.com") is None


def test_detect_primary_language():
    assert _detect_primary_language("a.py\nb.py\nc.js\n") == "Python"
    assert _detect_primary_language("Dockerfile\nmain.go\n") in {"Dockerfile", "Go"}
    assert _detect_primary_language("") is None
    assert _detect_primary_language("README\nLICENSE") is None


def test_repo_about_primary_language_and_avatar(tmp_path):
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    (repo / "b.py").write_text("print(1)\n", encoding="utf-8")
    (repo / "c.py").write_text("print(2)\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True, capture_output=True)
    _commit(repo, "python files")

    about = asyncio.run(repo_about(str(repo)))
    assert about["primary_language"] == "Python"
    assert about["total_commits"] == 2

    commits = asyncio.run(list_commits(str(repo)))
    assert commits["commits"][0]["author_avatar"] is None
    detail = asyncio.run(commit_detail(str(repo), commits["commits"][0]["sha"]))
    assert detail is not None
    assert detail["author_avatar"] is None


def test_empty_repository_is_reportable(tmp_path):
    repo = tmp_path / "empty"
    repo.mkdir()
    subprocess.run(["git", "init", "-b", "main", str(repo)], check=True, capture_output=True)

    commits = asyncio.run(list_commits(str(repo)))
    assert commits["commits"] == []
    assert commits["total"] is None

    branches = asyncio.run(list_branches(str(repo)))
    assert branches["branches"] == []

    about = asyncio.run(repo_about(str(repo)))
    assert about["total_commits"] is None
    assert about["total_branches"] == 0
    assert about["total_contributors"] == 0
    assert about["first_commit_date"] is None

    assert asyncio.run(commit_detail(str(repo), "0" * 40)) is None


def test_detached_head_is_reportable(tmp_path):
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    (repo / "b.txt").write_text("b\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True, capture_output=True)
    _commit(repo, "second")
    subprocess.run(["git", "-C", str(repo), "checkout", "--detach", "HEAD"], check=True, capture_output=True)

    about = asyncio.run(repo_about(str(repo)))
    assert about["current_branch"] == "HEAD"
    branches = asyncio.run(list_branches(str(repo)))
    assert branches["current_branch"] == "HEAD"
    assert all(not branch["is_current"] for branch in branches["branches"])


def test_branches_without_upstream_report_no_ahead_or_behind(tmp_path):
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    branches = asyncio.run(list_branches(str(repo)))
    main = next(branch for branch in branches["branches"] if branch["name"] == "main")
    assert main["upstream"] is None
    assert main["ahead"] is None
    assert main["behind"] is None


def test_folder_that_is_no_longer_a_git_repository(tmp_path):
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    (repo / ".git").rename(repo / "git-disabled")

    assert asyncio.run(list_commits(str(repo)))["commits"] == []
    assert asyncio.run(list_branches(str(repo)))["branches"] == []
    about = asyncio.run(repo_about(str(repo)))
    assert about["current_branch"] is None
    assert about["total_commits"] is None
    assert asyncio.run(commit_detail(str(repo), "0" * 40)) is None


def test_merge_commit_exposes_both_parents(tmp_path):
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    subprocess.run(["git", "-C", str(repo), "checkout", "-b", "feature"], check=True, capture_output=True)
    (repo / "feature.txt").write_text("feature\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True, capture_output=True)
    _commit(repo, "feature work")
    subprocess.run(["git", "-C", str(repo), "checkout", "main"], check=True, capture_output=True)
    (repo / "main.txt").write_text("main\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True, capture_output=True)
    _commit(repo, "main work")
    subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.com", "merge", "--no-ff", "feature", "-m", "merge feature"],
        check=True,
        capture_output=True,
    )

    commits = asyncio.run(list_commits(str(repo)))
    merge = commits["commits"][0]
    assert len(merge["parents"]) == 2
    detail = asyncio.run(commit_detail(str(repo), merge["sha"]))
    assert detail is not None
    assert len(detail["parents"]) == 2


def test_renamed_file_in_commit_detail(tmp_path):
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    subprocess.run(["git", "-C", str(repo), "mv", "a.txt", "b.txt"], check=True, capture_output=True)
    _commit(repo, "rename a to b")

    commits = asyncio.run(list_commits(str(repo)))
    detail = asyncio.run(commit_detail(str(repo), commits["commits"][0]["sha"]))
    assert detail is not None
    renamed = detail["files"][0]
    assert renamed["status"] == "renamed"
    assert renamed["old_path"] == "a.txt"
    assert renamed["new_path"] == "b.txt"


def test_long_commit_message_is_not_truncated(tmp_path):
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    message = "x" * 5000
    (repo / "b.txt").write_text("b\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True, capture_output=True)
    _commit(repo, message)

    commits = asyncio.run(list_commits(str(repo)))
    assert commits["commits"][0]["subject"] == message
    detail = asyncio.run(commit_detail(str(repo), commits["commits"][0]["sha"]))
    assert detail is not None
    assert detail["message"] == message
    assert len(detail["message"]) == 5000


def test_non_utf8_author_name_is_replaced_not_crashing(tmp_path):
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    tree = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD^{tree}"],
        check=True,
        capture_output=True,
    ).stdout.strip()
    parent = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"],
        check=True,
        capture_output=True,
    ).stdout.strip()
    raw_commit = (
        b"tree " + tree + b"\n"
        b"parent " + parent + b"\n"
        b"author Caf\xe9 <cafe@example.com> 1700000000 +0000\n"
        b"committer Caf\xe9 <cafe@example.com> 1700000000 +0000\n"
        b"\n"
        b"raw author bytes\n"
    )
    sha = subprocess.run(
        ["git", "-C", str(repo), "hash-object", "-t", "commit", "-w", "--stdin"],
        input=raw_commit,
        check=True,
        capture_output=True,
    ).stdout.decode().strip()
    subprocess.run(["git", "-C", str(repo), "update-ref", "refs/heads/main", sha], check=True, capture_output=True)

    commits = asyncio.run(list_commits(str(repo)))
    assert commits["commits"][0]["sha"] == sha
    author_name = commits["commits"][0]["author_name"]
    assert isinstance(author_name, str)
    assert "Caf" in author_name

    detail = asyncio.run(commit_detail(str(repo), sha))
    assert detail is not None
    assert isinstance(detail["author_name"], str)


def test_git_timeout_returns_none(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    monkeypatch.setattr(local_repo_git_module, "GIT_TIMEOUT_SECONDS", 0.0)
    assert asyncio.run(local_repo_git_module._run_git(["rev-parse", "HEAD"], str(repo))) is None
