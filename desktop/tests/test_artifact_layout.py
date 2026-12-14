"""Staged user-facing artifact tree: one installers/ folder, exact contents,
checksums, overlap safety and failure modes."""
from __future__ import annotations

import hashlib

import pytest

PLATFORM_FILES = {
    "windows": {"Revora Cloud.msi": b"msi-bytes"},
    "macos": {"Revora Cloud.dmg": b"dmg-bytes", "Revora Cloud.app.zip": b"app-zip-bytes"},
    "linux": {
        "revora-cloud.deb": b"deb-bytes",
        "revora-cloud.rpm": b"rpm-bytes",
        "revora-cloud.AppImage": b"appimage-bytes",
    },
}


def make_sources(tmp_path, platform, files=None):
    source_dir = tmp_path / "sources" / platform
    source_dir.mkdir(parents=True)
    for name, content in (files or PLATFORM_FILES[platform]).items():
        (source_dir / name).write_bytes(content)
    return source_dir


def stage(stage_artifacts, tmp_path, platform, source_dir, names=None):
    names = names or list(PLATFORM_FILES[platform])
    argv = ["--platform", platform, "--stage-dir", str(tmp_path / "artifacts" / platform)]
    for name in names:
        argv += ["--output", str(source_dir / name)]
    return stage_artifacts.main(argv)


def stage_root(tmp_path, platform):
    return tmp_path / "artifacts" / platform


def installer_dir(tmp_path, platform):
    return stage_root(tmp_path, platform) / "installers"


@pytest.mark.parametrize("platform", sorted(PLATFORM_FILES))
def test_staged_tree_is_exactly_one_installers_folder(stage_artifacts, tmp_path, platform):
    source_dir = make_sources(tmp_path, platform)
    assert stage(stage_artifacts, tmp_path, platform, source_dir) == 0
    root = stage_root(tmp_path, platform)
    assert {path.name for path in root.iterdir()} == {"installers"}
    assert (root / "installers").is_dir()
    assert {path.name for path in installer_dir(tmp_path, platform).iterdir()} == set(
        PLATFORM_FILES[platform]
    ) | {"SHA256SUMS.txt"}
    assert not any(path.is_dir() for path in installer_dir(tmp_path, platform).iterdir())


@pytest.mark.parametrize("platform", sorted(PLATFORM_FILES))
def test_no_root_level_files_or_repository_folders(stage_artifacts, tmp_path, platform):
    source_dir = make_sources(tmp_path, platform)
    assert stage(stage_artifacts, tmp_path, platform, source_dir) == 0
    root = stage_root(tmp_path, platform)
    assert not any(path.is_file() for path in root.iterdir())
    for forbidden in ("desktop", "backend", "frontend"):
        assert not (root / forbidden).exists()


@pytest.mark.parametrize("platform", sorted(PLATFORM_FILES))
def test_checksum_manifest_matches_and_excludes_itself(stage_artifacts, tmp_path, platform):
    source_dir = make_sources(tmp_path, platform)
    assert stage(stage_artifacts, tmp_path, platform, source_dir) == 0
    directory = installer_dir(tmp_path, platform)
    recorded = (directory / "SHA256SUMS.txt").read_text(encoding="ascii").splitlines()
    names = [line.split(None, 1)[1] for line in recorded]
    assert names == sorted(PLATFORM_FILES[platform])
    assert "SHA256SUMS.txt" not in names
    for line in recorded:
        digest, name = line.split(None, 1)
        assert "/" not in name  # filenames only, never repository-relative paths
        assert digest == hashlib.sha256((directory / name).read_bytes()).hexdigest()


@pytest.mark.parametrize("platform", sorted(PLATFORM_FILES))
def test_verify_passes_for_fresh_tree(stage_artifacts, tmp_path, platform):
    source_dir = make_sources(tmp_path, platform)
    assert stage(stage_artifacts, tmp_path, platform, source_dir) == 0
    assert stage_artifacts.main(
        ["--platform", platform, "--stage-dir", str(stage_root(tmp_path, platform)), "--verify"]
    ) == 0


def test_verify_detects_tampering(stage_artifacts, tmp_path):
    source_dir = make_sources(tmp_path, "linux")
    assert stage(stage_artifacts, tmp_path, "linux", source_dir) == 0
    (installer_dir(tmp_path, "linux") / "revora-cloud.deb").write_bytes(b"tampered")
    assert stage_artifacts.main(
        ["--platform", "linux", "--stage-dir", str(stage_root(tmp_path, "linux")), "--verify"]
    ) == 1


def test_verify_detects_extra_file_inside_installers(stage_artifacts, tmp_path):
    source_dir = make_sources(tmp_path, "windows")
    assert stage(stage_artifacts, tmp_path, "windows", source_dir) == 0
    (installer_dir(tmp_path, "windows") / "build.log").write_text("diagnostics", encoding="utf-8")
    assert stage_artifacts.main(
        ["--platform", "windows", "--stage-dir", str(stage_root(tmp_path, "windows")), "--verify"]
    ) == 1


def test_verify_detects_extra_top_level_entry(stage_artifacts, tmp_path):
    source_dir = make_sources(tmp_path, "windows")
    assert stage(stage_artifacts, tmp_path, "windows", source_dir) == 0
    (stage_root(tmp_path, "windows") / "desktop").mkdir()
    assert stage_artifacts.main(
        ["--platform", "windows", "--stage-dir", str(stage_root(tmp_path, "windows")), "--verify"]
    ) == 1


def test_verify_detects_missing_manifest(stage_artifacts, tmp_path):
    source_dir = make_sources(tmp_path, "windows")
    assert stage(stage_artifacts, tmp_path, "windows", source_dir) == 0
    (installer_dir(tmp_path, "windows") / "SHA256SUMS.txt").unlink()
    assert stage_artifacts.main(
        ["--platform", "windows", "--stage-dir", str(stage_root(tmp_path, "windows")), "--verify"]
    ) == 1


def test_missing_required_installer_fails(stage_artifacts, tmp_path):
    source_dir = make_sources(tmp_path, "linux", {"revora-cloud.deb": b"deb"})
    assert stage(stage_artifacts, tmp_path, "linux", source_dir, ["revora-cloud.deb"]) == 1


def test_empty_installer_fails(stage_artifacts, tmp_path):
    source_dir = make_sources(tmp_path, "windows", {"Revora Cloud.msi": b""})
    assert stage(stage_artifacts, tmp_path, "windows", source_dir) == 1


def test_duplicate_output_fails(stage_artifacts, tmp_path):
    source_dir = make_sources(tmp_path, "windows")
    msi = source_dir / "Revora Cloud.msi"
    assert stage_artifacts.main(
        [
            "--platform", "windows",
            "--stage-dir", str(stage_root(tmp_path, "windows")),
            "--output", str(msi), "--output", str(msi),
        ]
    ) == 1


def test_unexpected_artifact_name_fails(stage_artifacts, tmp_path):
    # An older/versioned MSI can never be silently substituted for the canonical one.
    source_dir = make_sources(tmp_path, "windows", {"Revora Cloud_1.0.0_x64_en-US.msi": b"old"})
    assert stage(
        stage_artifacts, tmp_path, "windows", source_dir, ["Revora Cloud_1.0.0_x64_en-US.msi"]
    ) == 1


def test_diagnostics_are_never_staged(stage_artifacts, tmp_path):
    source_dir = make_sources(tmp_path, "windows")
    (source_dir / "build.log").write_text("log", encoding="utf-8")
    (source_dir / "Revora Cloud.msi.sha256").write_text("deadbeef", encoding="ascii")
    assert stage(stage_artifacts, tmp_path, "windows", source_dir) == 0
    staged = {path.name for path in installer_dir(tmp_path, "windows").iterdir()}
    assert staged == {"Revora Cloud.msi", "SHA256SUMS.txt"}


def test_previous_layout_and_stale_files_are_removed(stage_artifacts, tmp_path):
    root = stage_root(tmp_path, "windows")
    root.mkdir(parents=True)
    (root / "Revora Cloud.msi").write_bytes(b"old flat layout")
    (root / "desktop").mkdir()
    (root / "desktop" / "build.log").write_text("old", encoding="utf-8")
    source_dir = make_sources(tmp_path, "windows")
    assert stage(stage_artifacts, tmp_path, "windows", source_dir) == 0
    assert {path.name for path in root.iterdir()} == {"installers"}
    assert {path.name for path in installer_dir(tmp_path, "windows").iterdir()} == {
        "Revora Cloud.msi",
        "SHA256SUMS.txt",
    }


def test_overlap_with_source_directory_is_rejected_without_deleting_sources(stage_artifacts, tmp_path):
    source_dir = make_sources(tmp_path, "linux")
    rc = stage_artifacts.main(
        [
            "--platform", "linux",
            "--stage-dir", str(source_dir),
            "--output", str(source_dir / "revora-cloud.deb"),
            "--output", str(source_dir / "revora-cloud.rpm"),
            "--output", str(source_dir / "revora-cloud.AppImage"),
        ]
    )
    assert rc == 1
    assert {path.name for path in source_dir.iterdir()} == set(PLATFORM_FILES["linux"])


def test_overlap_with_source_file_is_rejected_without_deleting_it(stage_artifacts, tmp_path):
    source_dir = make_sources(tmp_path, "windows")
    source = source_dir / "Revora Cloud.msi"
    assert stage_artifacts.main(
        ["--platform", "windows", "--stage-dir", str(source), "--output", str(source)]
    ) == 1
    assert source.is_file()


def test_verify_reports_missing_root(stage_artifacts, tmp_path):
    assert stage_artifacts.main(
        ["--platform", "windows", "--stage-dir", str(tmp_path / "nope"), "--verify"]
    ) == 1
