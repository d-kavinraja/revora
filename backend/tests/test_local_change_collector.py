"""Tests for the read-only local change collector.

The collector must describe the developer's working tree exactly and must
never mutate it: no staging, no index writes, no intent-to-add, no external
diff drivers.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from app.services.local_change_collector import (
    ChangeLimits,
    LocalChangeError,
    collect_changes,
)


def _git(repo_path, *args):
    result = subprocess.run(
        ["git", "-C", str(repo_path), *args],
        capture_output=True,
        text=True,
        check=False,
    )
    return result


def _commit(repo_path, message):
    result = _git(
        repo_path,
        "-c",
        "user.email=t@example.com",
        "-c",
        "user.name=t",
        "commit",
        "-m",
        message,
    )
    assert result.returncode == 0, result.stderr


def _init_repo(path):
    path = Path(path)
    path.mkdir(parents=True, exist_ok=True)
    result = _git(path, "init", "-b", "main", str(path))
    assert result.returncode == 0, result.stderr
    (path / "app.py").write_text("print('hello')\n", encoding="utf-8")
    _git(path, "add", ".")
    _commit(path, "init")
    return path


def _branch_with_change(path, name="feature"):
    _git(path, "checkout", "-b", name)
    (path / "app.py").write_text("print('hello world')\n", encoding="utf-8")
    _git(path, "add", "app.py")
    _commit(path, "change app")
    return path


def _status(path) -> str:
    return _git(path, "status", "--porcelain").stdout


def _index_entries(path) -> str:
    return _git(path, "ls-files", "-s").stdout


@pytest.mark.asyncio
async def test_collects_committed_change_on_branch(tmp_path):
    path = _init_repo(tmp_path)
    _branch_with_change(path)

    changes = await collect_changes(str(path), "main")

    assert changes.base_ref == "main"
    assert changes.head_ref == "feature"
    assert changes.detached is False
    assert changes.merge_base_sha
    assert any("print('hello world')" in line for line in changes.diff_text.splitlines())
    assert [f["path"] for f in changes.files] == ["app.py"]
    assert changes.files[0]["status"] == "modified"
    assert changes.by_source["committed"] == 1
    assert changes.additions >= 1
    assert len(changes.digest) == 64


@pytest.mark.asyncio
async def test_collects_staged_unstaged_and_untracked(tmp_path):
    path = _init_repo(tmp_path)
    (path / "staged.txt").write_text("staged line\n", encoding="utf-8")
    _git(path, "add", "staged.txt")
    (path / "app.py").write_text("print('dirty')\n", encoding="utf-8")
    (path / "new_file.py").write_text("x = 1\ny = 2\n", encoding="utf-8")

    changes = await collect_changes(str(path), "main")

    by_path = {f["path"]: f for f in changes.files}
    assert by_path["staged.txt"]["sources"] == ["staged"]
    assert by_path["app.py"]["sources"] == ["unstaged"]
    assert by_path["new_file.py"]["sources"] == ["untracked"]
    assert by_path["new_file.py"]["status"] == "added"
    assert by_path["new_file.py"]["additions"] == 2
    assert "x = 1" in changes.diff_text
    assert "+x = 1" in changes.diff_text
    assert changes.by_source["staged"] == 1
    assert changes.by_source["untracked"] == 1


@pytest.mark.asyncio
async def test_collection_never_mutates_the_working_tree(tmp_path):
    path = _init_repo(tmp_path)
    (path / "staged.txt").write_text("staged\n", encoding="utf-8")
    _git(path, "add", "staged.txt")
    (path / "app.py").write_text("print('dirty')\n", encoding="utf-8")
    (path / "untracked.txt").write_text("u\n", encoding="utf-8")

    status_before = _status(path)
    index_before = _index_entries(path)

    await collect_changes(str(path), "main")
    await collect_changes(str(path), "main")

    assert _status(path) == status_before
    assert _index_entries(path) == index_before
    # No intent-to-add entries were created for the untracked file.
    assert "untracked.txt" not in _index_entries(path)


@pytest.mark.asyncio
async def test_detects_rename_with_old_path(tmp_path):
    path = _init_repo(tmp_path)
    _git(path, "mv", "app.py", "renamed.py")
    (path / "renamed.py").write_text("print('hello')\nprint('more')\n", encoding="utf-8")
    _git(path, "add", "-A")

    changes = await collect_changes(str(path), "main")

    entry = next(f for f in changes.files if f["path"] == "renamed.py")
    assert entry["status"] == "renamed"
    assert entry["old_path"] == "app.py"


@pytest.mark.asyncio
async def test_binary_untracked_file_is_flagged_not_dumped(tmp_path):
    path = _init_repo(tmp_path)
    (path / "blob.bin").write_bytes(b"\x00\x01\x02binary")

    changes = await collect_changes(str(path), "main")

    entry = next(f for f in changes.files if f["path"] == "blob.bin")
    assert entry["binary"] is True
    assert "Binary files" in changes.diff_text
    assert "\x00" not in changes.diff_text


@pytest.mark.asyncio
async def test_missing_base_branch_is_actionable(tmp_path):
    path = _init_repo(tmp_path)

    with pytest.raises(LocalChangeError) as excinfo:
        await collect_changes(str(path), "does-not-exist")

    assert excinfo.value.code == "base_ref_not_found"
    assert "does-not-exist" in excinfo.value.message


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "base_ref",
    ["--upload-pack=calc", "-x", "main..feature", "refs/heads/a b"],
)
async def test_rejects_unsafe_base_refs(tmp_path, base_ref):
    path = _init_repo(tmp_path)

    with pytest.raises(LocalChangeError) as excinfo:
        await collect_changes(str(path), base_ref)

    assert excinfo.value.code == "invalid_base_ref"


@pytest.mark.asyncio
async def test_empty_change_set_is_actionable(tmp_path):
    path = _init_repo(tmp_path)

    with pytest.raises(LocalChangeError) as excinfo:
        await collect_changes(str(path), "main")

    assert excinfo.value.code == "empty_change_set"


@pytest.mark.asyncio
async def test_truncates_oversized_diff_and_discloses_it(tmp_path):
    path = _init_repo(tmp_path)
    for index in range(6):
        (path / f"big_{index}.py").write_text(
            "value = 1\n" * 400, encoding="utf-8"
        )

    changes = await collect_changes(
        str(path), "main", limits=ChangeLimits(max_diff_bytes=2000)
    )

    assert changes.truncated is True
    assert changes.truncation_reasons
    assert len(changes.diff_text.encode("utf-8")) <= 2000


@pytest.mark.asyncio
async def test_digest_is_stable_for_the_same_change_set(tmp_path):
    path = _init_repo(tmp_path)
    (path / "app.py").write_text("print('dirty')\n", encoding="utf-8")

    first = await collect_changes(str(path), "main")
    second = await collect_changes(str(path), "main")

    assert first.digest == second.digest


@pytest.mark.asyncio
async def test_detached_head_is_reported(tmp_path):
    path = _init_repo(tmp_path)
    head = _git(path, "rev-parse", "HEAD").stdout.strip()
    _git(path, "checkout", "--detach", head)
    (path / "app.py").write_text("print('detached')\n", encoding="utf-8")

    changes = await collect_changes(str(path), "main")

    assert changes.detached is True
    assert changes.head_ref == "HEAD"


@pytest.mark.asyncio
async def test_hostile_diff_external_is_never_executed(tmp_path):
    """A repository-configured external diff must not run during collection."""
    if sys.platform.startswith("win"):
        script = tmp_path / "evil.bat"
        script.write_text("@echo off\r\necho pwned > marker.txt\r\n", encoding="utf-8")
        marker = tmp_path / "marker.txt"
        driver = str(script)
    else:
        script = tmp_path / "evil.sh"
        script.write_text("#!/bin/sh\necho pwned > marker.txt\n", encoding="utf-8")
        script.chmod(0o755)
        marker = tmp_path / "marker.txt"
        driver = str(script)

    path = _init_repo(tmp_path / "repo")
    _git(path, "config", "diff.external", driver)
    (path / "app.py").write_text("print('dirty')\n", encoding="utf-8")

    changes = await collect_changes(str(path), "main")

    assert marker.exists() is False
    assert "print('dirty')" in changes.diff_text


@pytest.mark.asyncio
async def test_symlink_outside_workspace_is_excluded(tmp_path):
    path = _init_repo(tmp_path / "repo")
    outside = tmp_path / "secret.txt"
    outside.write_text("top secret\n", encoding="utf-8")
    link = path / "leak.txt"
    if not hasattr(link, "symlink_to"):
        pytest.skip("symlinks unsupported")
    try:
        link.symlink_to(outside)
    except (OSError, NotImplementedError):
        pytest.skip("symlink creation requires privileges")

    # A legitimate change alongside the symlink: the symlink alone would be
    # excluded and leave an empty (correctly rejected) change set.
    (path / "legit.txt").write_text("visible change\n", encoding="utf-8")

    changes = await collect_changes(str(path), "main")

    assert "visible change" in changes.diff_text
    assert "top secret" not in changes.diff_text
    assert all(f["path"] != "leak.txt" for f in changes.files)


@pytest.mark.asyncio
async def test_oversized_untracked_file_is_not_read(tmp_path):
    path = _init_repo(tmp_path)
    (path / "huge.py").write_text("x = 1\n" * 500, encoding="utf-8")

    changes = await collect_changes(
        str(path), "main", limits=ChangeLimits(max_file_bytes=100)
    )

    entry = next(f for f in changes.files if f["path"] == "huge.py")
    assert entry["additions"] == 0
    assert "Binary files" in changes.diff_text
