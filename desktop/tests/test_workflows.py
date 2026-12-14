"""Workflow configuration: manual-only, least privilege, reproducible bootstrap."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

yaml = pytest.importorskip("yaml")

REPO_ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS_DIR = REPO_ROOT / ".github" / "workflows"

WORKFLOWS = {
    "desktop-windows.yml": ("windows-latest", "build-windows.ps1", "revora-cloud-windows-x64", "windows"),
    "desktop-macos.yml": ("macos-latest", "build-macos.sh", "revora-cloud-macos-universal", "macos"),
    "desktop-linux.yml": ("ubuntu-24.04", "build-linux.sh", "revora-cloud-linux-x64", "linux"),
}


def load(filename: str) -> dict:
    with (WORKFLOWS_DIR / filename).open(encoding="utf-8") as handle:
        document = yaml.safe_load(handle)
    assert isinstance(document, dict)
    return document


def triggers(document: dict) -> dict:
    # YAML 1.1 parses the bare key `on` as boolean True.
    value = document.get("on")
    if value is None:
        value = document.get(True)
    return value or {}


@pytest.mark.parametrize("filename", sorted(WORKFLOWS))
def test_workflow_is_manual_or_branch_scoped_push(filename):
    """The temporary push trigger is allowed only on the desktop branch.

    Restore the manual-only assertion together with removing that trigger.
    """
    trigger_map = triggers(load(filename))
    assert "workflow_dispatch" in trigger_map
    if "push" in trigger_map:
        assert trigger_map["push"] == {"branches": ["feat/revora-cloud-desktop-app"]}
    assert "pull_request" not in trigger_map
    assert "release" not in trigger_map


@pytest.mark.parametrize("filename", sorted(WORKFLOWS))
def test_workflow_is_least_privilege_and_bounded(filename):
    document = load(filename)
    assert document["permissions"] == {"contents": "read"}
    assert "concurrency" in document
    for job in document["jobs"].values():
        assert job.get("timeout-minutes"), "every job must be bounded by timeout-minutes"


def find_job(document: dict, needle: str) -> dict:
    for job in document["jobs"].values():
        if needle in json.dumps(job):
            return job
    raise AssertionError(f"no job runs {needle}")


@pytest.mark.parametrize("filename,expected", sorted(WORKFLOWS.items()))
def test_workflow_builds_on_the_required_runner(filename, expected):
    runner, build_script, artifact_name, platform = expected
    document = load(filename)
    job = find_job(document, build_script)
    assert job["runs-on"] == runner
    text = json.dumps(job)
    assert "actions/checkout@v4" in text
    assert "bootstrap-pake" in text
    assert build_script in text
    assert "verify-build.py" in text
    assert artifact_name in text
    assert f"installers/{platform}" in text
    assert "checksums" in text
    assert "logs" in text


@pytest.mark.parametrize("filename", sorted(WORKFLOWS))
def test_workflow_never_requires_committed_vendor_source(filename):
    document = load(filename)
    text = json.dumps(document)
    assert "desktop/config/pake-revision.txt" in text
    assert "vendor/Pake/src-tauri/Cargo.lock" not in text
    assert "bootstrap-pake" in text


@pytest.mark.parametrize("filename", sorted(WORKFLOWS))
def test_workflow_uploads_artifacts_and_never_releases_or_uses_secrets(filename):
    document = load(filename)
    text = json.dumps(document)
    assert "actions/upload-artifact@v4" in text
    assert "if-no-files-found" in text
    assert "secrets." not in text
    assert "softprops" not in text
    assert "gh release" not in text
    assert "action-gh-release" not in text


def test_all_three_workflows_exist_independently():
    assert {path.name for path in WORKFLOWS_DIR.glob("desktop-*.yml")} == set(WORKFLOWS)
