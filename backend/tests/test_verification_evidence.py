import os
import subprocess

import pytest

from app.verification.evidence import EvidenceEngine


def _link_outside(link, target) -> bool:
    """Point *link* at *target*, which lives outside the repository.

    POSIX (and Windows with Developer Mode) uses a real symbolic link. A
    stock Windows install denies symlink creation without
    SeCreateSymbolicLinkPrivilege (WinError 1314), so fall back to a
    directory junction: it needs no privilege and, like a symlink, is a
    reparse point that os.path.realpath resolves to the outside target.
    Either form exercises the same containment check in safe_join.
    """
    try:
        link.symlink_to(target, target_is_directory=True)
        return True
    except (OSError, NotImplementedError):
        if os.name != 'nt':
            return False
    result = subprocess.run(
        ['cmd', '/c', 'mklink', '/J', str(link), str(target)],
        capture_output=True,
        text=True,
        check=False,
    )
    return result.returncode == 0


@pytest.mark.asyncio
async def test_generate_rejects_paths_outside_repository(tmp_path):
    repo_path = tmp_path / "repo"
    repo_path.mkdir()
    outside_file = tmp_path / "secret.txt"
    outside_file.write_text("must not be exposed", encoding="utf-8")

    evidence = await EvidenceEngine().generate(
        {"file_path": "../secret.txt", "line_number": 1},
        str(repo_path),
    )

    assert evidence is None


@pytest.mark.asyncio
async def test_generate_rejects_symlinks_outside_repository(tmp_path):
    repo_path = tmp_path / "repo"
    repo_path.mkdir()
    outside_dir = tmp_path / "outside"
    outside_dir.mkdir()
    (outside_dir / "secret.txt").write_text("must not be exposed", encoding="utf-8")
    if not _link_outside(repo_path / "linked", outside_dir):
        pytest.skip("filesystem cannot create a symlink or junction")
    # The link must really resolve outside the repository, otherwise the
    # assertion below could pass without exercising the containment check.
    assert os.path.normcase(os.path.realpath(repo_path / "linked")) == os.path.normcase(
        os.path.realpath(outside_dir)
    )

    evidence = await EvidenceEngine().generate(
        {"file_path": "linked/secret.txt", "line_number": 1},
        str(repo_path),
    )

    assert evidence is None


@pytest.mark.asyncio
async def test_generate_still_returns_snippets_for_repository_files(tmp_path):
    repo_path = tmp_path / "repo"
    repo_path.mkdir()
    source_file = repo_path / "module.py"
    source_file.write_text("first line\nsecond line\nthird line\n", encoding="utf-8")

    evidence = await EvidenceEngine().generate(
        {"file_path": "module.py", "line_number": 2},
        str(repo_path),
    )

    assert evidence is not None
    assert evidence["evidence_type"] == "SNIPPET"
    assert "module.py:2" in evidence["content"]
    assert "second line" in evidence["content"]
