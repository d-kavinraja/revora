"""Artifact verification: required formats, non-empty files, matching checksums."""
from __future__ import annotations

import json

FILES = {
    "windows": {"Revora Cloud.msi": b"msi-bytes"},
    "macos": {"Revora Cloud.dmg": b"dmg-bytes", "Revora Cloud.app.zip": b"app-zip-bytes"},
    "linux": {
        "revora-cloud.deb": b"deb-bytes",
        "revora-cloud.rpm": b"rpm-bytes",
        "revora-cloud.AppImage": b"appimage-bytes",
    },
}


def run_verify(verify_build, generate_checksums, tmp_path, platform, files, checksums=True):
    out_dir = tmp_path / "installers" / platform
    out_dir.mkdir(parents=True)
    for name, content in files.items():
        (out_dir / name).write_bytes(content)
    checksum_dir = tmp_path / "checksums"
    if checksums:
        assert generate_checksums.main(
            [
                "--dir", str(out_dir),
                "--output", str(checksum_dir / f"SHA256SUMS-{platform}.txt"),
                "--per-file-dir", str(checksum_dir),
            ]
        ) == 0
    return verify_build.main(
        [
            platform,
            "--installers-root", str(tmp_path / "installers"),
            "--checksums-dir", str(checksum_dir),
            "--skip-native",
        ]
    )


def test_every_platform_passes_with_complete_artifacts(verify_build, generate_checksums, tmp_path):
    for index, (platform, files) in enumerate(FILES.items()):
        assert run_verify(verify_build, generate_checksums, tmp_path / str(index), platform, files) == 0


def test_missing_required_format_fails(verify_build, generate_checksums, tmp_path):
    assert run_verify(verify_build, generate_checksums, tmp_path, "linux", {"revora-cloud.deb": b"deb"}) == 1


def test_missing_app_zip_fails_on_macos(verify_build, generate_checksums, tmp_path):
    assert run_verify(verify_build, generate_checksums, tmp_path, "macos", {"Revora Cloud.dmg": b"dmg"}) == 1


def test_tampered_artifact_fails(verify_build, generate_checksums, tmp_path):
    platform = "windows"
    files = dict(FILES[platform])
    out_dir = tmp_path / "installers" / platform
    out_dir.mkdir(parents=True)
    for name, content in files.items():
        (out_dir / name).write_bytes(content)
    checksum_dir = tmp_path / "checksums"
    assert generate_checksums.main(
        ["--dir", str(out_dir), "--output", str(checksum_dir / "SHA256SUMS.txt"), "--per-file-dir", str(checksum_dir)]
    ) == 0
    (out_dir / "Revora Cloud.msi").write_bytes(b"tampered")
    assert verify_build.main(
        [platform, "--installers-root", str(tmp_path / "installers"), "--checksums-dir", str(checksum_dir), "--skip-native"]
    ) == 1


def test_missing_checksums_fail(verify_build, generate_checksums, tmp_path):
    assert run_verify(verify_build, generate_checksums, tmp_path, "windows", FILES["windows"], checksums=False) == 1


def test_empty_artifact_fails(verify_build, generate_checksums, tmp_path):
    assert run_verify(verify_build, generate_checksums, tmp_path, "windows", {"Revora Cloud.msi": b""}) == 1


def test_report_records_the_result(verify_build, generate_checksums, tmp_path):
    report = tmp_path / "report.json"
    assert verify_build.main(
        [
            "windows",
            "--installers-root", str(tmp_path / "installers"),
            "--checksums-dir", str(tmp_path / "checksums"),
            "--skip-native",
            "--report", str(report),
        ]
    ) == 1  # nothing was built in this fixture
    payload = json.loads(report.read_text(encoding="utf-8"))
    assert payload["platform"] == "windows"
    assert payload["result"] == "failed"
    assert payload["problems"]


def test_staged_dir_tree_is_verified(verify_build, stage_artifacts, generate_checksums, tmp_path):
    source_dir = tmp_path / "sources" / "windows"
    source_dir.mkdir(parents=True)
    msi = source_dir / "Revora Cloud.msi"
    msi.write_bytes(b"msi-bytes")
    installers = tmp_path / "installers" / "windows"
    installers.mkdir(parents=True)
    (installers / msi.name).write_bytes(msi.read_bytes())
    checksum_dir = tmp_path / "checksums"
    assert generate_checksums.main(
        ["--dir", str(installers), "--output", str(checksum_dir / "SHA256SUMS-windows-x64.txt")]
    ) == 0
    stage_root = tmp_path / "artifacts" / "windows"
    assert stage_artifacts.main(
        ["--platform", "windows", "--stage-dir", str(stage_root), "--output", str(msi)]
    ) == 0

    assert verify_build.main(
        [
            "windows",
            "--installers-root", str(tmp_path / "installers"),
            "--checksums-dir", str(checksum_dir),
            "--staged-dir", str(stage_root),
            "--skip-native",
        ]
    ) == 0


def test_staged_dir_extra_entry_fails(verify_build, stage_artifacts, generate_checksums, tmp_path):
    source_dir = tmp_path / "sources" / "windows"
    source_dir.mkdir(parents=True)
    msi = source_dir / "Revora Cloud.msi"
    msi.write_bytes(b"msi-bytes")
    installers = tmp_path / "installers" / "windows"
    installers.mkdir(parents=True)
    (installers / msi.name).write_bytes(msi.read_bytes())
    checksum_dir = tmp_path / "checksums"
    assert generate_checksums.main(
        ["--dir", str(installers), "--output", str(checksum_dir / "SHA256SUMS-windows-x64.txt")]
    ) == 0
    stage_root = tmp_path / "artifacts" / "windows"
    assert stage_artifacts.main(
        ["--platform", "windows", "--stage-dir", str(stage_root), "--output", str(msi)]
    ) == 0
    (stage_root / "desktop").mkdir()

    assert verify_build.main(
        [
            "windows",
            "--installers-root", str(tmp_path / "installers"),
            "--checksums-dir", str(checksum_dir),
            "--staged-dir", str(stage_root),
            "--skip-native",
        ]
    ) == 1
