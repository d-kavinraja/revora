"""Workflow configuration: PR, manual and reusable triggers, least privilege, reproducible bootstrap."""
from __future__ import annotations

import json
import re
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

RELEASE_WORKFLOW = "desktop-release.yml"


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
def test_workflow_triggers_are_pr_dispatch_and_reusable(filename):
    """Desktop builds run for PRs, on demand and from the release workflow.

    No push trigger: production builds belong to the separately approved
    release workflow, never to an ordinary branch push.
    """
    trigger_map = triggers(load(filename))
    assert "workflow_dispatch" in trigger_map
    assert "workflow_call" in trigger_map
    assert trigger_map["pull_request"] == {
        "paths": ["desktop/**", f".github/workflows/{filename}"]
    }
    assert "push" not in trigger_map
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
    assert "stage-artifacts.py" in text
    assert "actions/upload-artifact@v4" in text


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
    assert {path.name for path in WORKFLOWS_DIR.glob("desktop-*.yml")} == set(WORKFLOWS) | {RELEASE_WORKFLOW}


# ---- Exactly one published artifact per platform --------------------------


def all_steps(document: dict) -> list[dict]:
    return [step for job in document["jobs"].values() for step in job.get("steps", [])]


def upload_steps(document: dict) -> dict[str, dict]:
    return {
        step["with"]["name"]: step
        for step in all_steps(document)
        if step.get("uses") == "actions/upload-artifact@v4"
    }


@pytest.mark.parametrize("filename", sorted(WORKFLOWS))
def test_user_artifact_uploads_the_staging_root(filename):
    _, _, artifact_name, platform = WORKFLOWS[filename]
    uploads = upload_steps(load(filename))
    assert artifact_name in uploads
    path = uploads[artifact_name]["with"]["path"]
    assert path.strip().splitlines() == [f"artifacts/{platform}"]


@pytest.mark.parametrize("filename", sorted(WORKFLOWS))
def test_user_artifact_preserves_the_installers_folder(filename):
    _, _, artifact_name, platform = WORKFLOWS[filename]
    path = upload_steps(load(filename))[artifact_name]["with"]["path"].strip()
    assert path == f"artifacts/{platform}"
    assert not path.endswith("/*")
    assert "installers" not in path


def test_deb_removal_reports_actual_dpkg_status():
    text = json.dumps(load("desktop-linux.yml"))
    assert "dpkg-query -W" in text
    assert "install ok installed" in text
    assert "config-files" in text
    assert "if dpkg -s" not in text


def test_linux_inspector_extracts_the_rpm_payload_without_member_globs():
    """cpio member matching is version dependent, so read the extracted tree.

    GNU cpio also exits 1 on these RPM payloads even when every member is
    written, so the extraction status must not decide the check.
    """
    script = (REPO_ROOT / "desktop" / "scripts" / "inspect-linux.sh").read_text(encoding="utf-8")
    assert "cpio -idm --quiet ) || true" in script
    assert 'TMP_DESKTOP="$TMP_DIR/${DESKTOP_PATH#/}"' in script
    assert "MEMBER_GLOB" not in script


@pytest.mark.parametrize("filename", sorted(WORKFLOWS))
def test_diagnostics_upload_steps_are_removed(filename):
    """Only the installer artifact may be published; nothing else is uploaded.

    Logs, reports and per-file checksums still exist on the runner and in the
    job log, but they must never become a downloadable artifact.
    """
    document = load(filename)
    assert "diagnostics" not in json.dumps(document).lower()
    for step in all_steps(document):
        if step.get("uses") != "actions/upload-artifact@v4":
            continue
        text = json.dumps(step)
        for forbidden in ("desktop/logs", "desktop/reports", "desktop/checksums", ".sha256"):
            assert forbidden not in text


def test_each_workflow_uploads_exactly_one_artifact():
    expected = {
        "desktop-windows.yml": ["revora-cloud-windows-x64"],
        "desktop-macos.yml": ["revora-cloud-macos-universal"],
        "desktop-linux.yml": ["revora-cloud-linux-x64"],
    }
    assert {filename: list(upload_steps(load(filename))) for filename in WORKFLOWS} == expected


def test_artifact_names_are_canonical_and_unique():
    names = [WORKFLOWS[filename][2] for filename in WORKFLOWS]
    assert sorted(names) == [
        "revora-cloud-linux-x64",
        "revora-cloud-macos-universal",
        "revora-cloud-windows-x64",
    ]
    assert len(set(names)) == 3


def test_linux_workflow_menu_checks_use_the_package_identity():
    """Pake/Tauri writes the kebab package name, not the display label."""
    text = (WORKFLOWS_DIR / "desktop-linux.yml").read_text(encoding="utf-8")
    assert 'grep -Fxq "Name=$pkg" "$desktop"' in text
    assert 'grep -Fxq "Name=$name" "$desktop"' in text
    assert "Name=Revora Cloud" not in text


def test_linux_inspector_expects_the_package_name_in_the_desktop_entry():
    script = (REPO_ROOT / "desktop" / "scripts" / "inspect-linux.sh").read_text(encoding="utf-8")
    assert '[ "$name" = "$expected" ]' in script
    assert 'check_desktop_file "$TMP_DESKTOP" "DEB" "$PKG"' in script
    assert 'check_desktop_file "$TMP_DESKTOP" "RPM" "$NAME"' in script
    assert 'check_desktop_file "$DESKTOP_FILE" "AppImage" "$APPIMAGE_NAME"' in script


def test_linux_inspector_validates_a_desktop_suffixed_temp_file():
    """desktop-file-validate rejects entries without a .desktop extension."""
    script = (REPO_ROOT / "desktop" / "scripts" / "inspect-linux.sh").read_text(encoding="utf-8")
    assert script.count('TMP_DESKTOP="$TMP_DIR/entry.desktop"') == 1
    assert "rm -rf \"$TMP_DIR\"" in script


@pytest.mark.parametrize("filename", sorted(WORKFLOWS))
def test_staging_runs_before_the_user_upload_and_is_verified(filename):
    _, _, artifact_name, _ = WORKFLOWS[filename]
    steps = all_steps(load(filename))
    stage_index = next(
        index for index, step in enumerate(steps) if "stage-artifacts.py" in json.dumps(step)
    )
    upload_index = next(
        index
        for index, step in enumerate(steps)
        if step.get("uses") == "actions/upload-artifact@v4"
        and step["with"]["name"] == artifact_name
    )
    assert stage_index < upload_index
    staged_step = json.dumps(steps[stage_index])
    assert "--staged-dir" in staged_step
    assert "verify-build.py" in staged_step


# ---- Release workflow ------------------------------------------------------


def release_text() -> str:
    return (WORKFLOWS_DIR / RELEASE_WORKFLOW).read_text(encoding="utf-8")


def release_document() -> dict:
    return load(RELEASE_WORKFLOW)


def test_release_workflow_triggers_on_version_tags_only():
    trigger_map = triggers(release_document())
    assert trigger_map["push"] == {"tags": ["v[0-9]*.[0-9]*.[0-9]*"]}
    assert "workflow_dispatch" in trigger_map
    assert "pull_request" not in trigger_map


def test_release_workflow_is_least_privilege_and_bounded():
    document = release_document()
    assert document["permissions"] == {"contents": "read"}
    jobs = document["jobs"]
    assert jobs["publish"]["permissions"] == {"contents": "write"}
    for name, job in jobs.items():
        if name != "publish":
            assert "permissions" not in job, f"{name} must inherit the read-only default"
        if "uses" not in job:
            assert job.get("timeout-minutes"), f"{name} must be bounded by timeout-minutes"
    assert "concurrency" in document


def test_release_workflow_reuses_the_three_platform_builds():
    jobs = release_document()["jobs"]
    builds = {
        "build-windows": "./.github/workflows/desktop-windows.yml",
        "build-macos": "./.github/workflows/desktop-macos.yml",
        "build-linux": "./.github/workflows/desktop-linux.yml",
    }
    for name, path in builds.items():
        assert jobs[name]["uses"] == path
        assert jobs[name]["needs"] == "validate"
    assert set(jobs["publish"]["needs"]) == {"validate", *builds}


def test_release_workflow_validates_tag_main_ancestry_and_changelog():
    text = release_text()
    assert 'if [ "$GITHUB_REF_TYPE" != "tag" ]' in text
    assert "=~ ^v[0-9]+\\.[0-9]+\\.[0-9]+$" in text
    assert 'git merge-base --is-ancestor "${TAG}^{commit}" FETCH_HEAD' in text
    assert 'grep -Eq "^## \\[$VERSION\\]" CHANGELOG.md' in text
    assert "validate-config.py" in text


def test_release_workflow_publishes_only_a_verified_draft():
    text = release_text()
    ordered = [
        "gh release create",
        "gh release upload",
        "gh release download",
        "sha256sum -c SHA256SUMS.txt",
        "gh release edit",
        "--draft=false",
    ]
    positions = [text.index(fragment) for fragment in ordered]
    assert positions == sorted(positions), "assets must be re-verified before publishing"
    assert "--draft " in text
    assert release_document()["jobs"]["publish"]["environment"] == "desktop-release"


def test_release_workflow_never_overwrites_a_published_release():
    text = release_text()
    assert "is already published; it is never overwritten" in text
    assert 'gh release delete "$TAG" --yes' in text
    assert "--clobber" in text
    # The guard reads the draft flag before anything is deleted or uploaded.
    assert text.index("isDraft") < text.index("gh release delete")


def release_asset_names() -> list[str]:
    script = (REPO_ROOT / "desktop" / "scripts" / "prepare-release.py").read_text(encoding="utf-8")
    canonical = script[script.index("ARTIFACTS = {") : script.index("}", script.index("ARTIFACTS = {"))]
    return re.findall(r'"([^"]+\.(?:msi|dmg|zip|deb|rpm|AppImage))"', canonical)


def test_release_assets_are_the_six_installers_and_one_manifest():
    names = release_asset_names()
    assert sorted(names) == [
        "Revora Cloud.app.zip",
        "Revora Cloud.dmg",
        "Revora Cloud.msi",
        "revora-cloud.AppImage",
        "revora-cloud.deb",
        "revora-cloud.rpm",
    ]
    text = release_text()
    # GitHub stores asset names with unsafe characters (spaces) as dots.
    normalized = [re.sub(r"[^A-Za-z0-9._-]+", ".", name).strip(".") for name in names]
    for name in normalized + ["SHA256SUMS.txt"]:
        assert name in text, name
    assert "Revora Cloud.msi" not in text
    script = (REPO_ROOT / "desktop" / "scripts" / "prepare-release.py").read_text(encoding="utf-8")
    assert 'CHECKSUM_NAME = "SHA256SUMS.txt"' in script
    # The combined manifest is built from the installer names only, so it can
    # never list itself.
    assert 'for name in sorted(sources)' in script


def test_release_workflow_uses_no_secrets_and_no_third_party_release_action():
    text = release_text()
    assert "secrets." not in text
    assert "softprops" not in text
    assert "action-gh-release" not in text
    assert "GH_TOKEN: ${{ github.token }}" in text
