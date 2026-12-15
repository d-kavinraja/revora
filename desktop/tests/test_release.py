"""Release assembly: every platform artifact verified before anything publishes."""
from __future__ import annotations

import hashlib

import pytest

ARTIFACTS = {
    "revora-cloud-windows-x64": ("Revora Cloud.msi",),
    "revora-cloud-macos-universal": ("Revora Cloud.dmg", "Revora Cloud.app.zip"),
    "revora-cloud-linux-x64": ("revora-cloud.deb", "revora-cloud.rpm", "revora-cloud.AppImage"),
}


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def build_tree(root, *, manifest_override=None):
    """Create a valid downloaded-artifact tree; return {filename: bytes}."""
    payloads = {}
    for artifact, files in ARTIFACTS.items():
        installers = root / artifact / "installers"
        installers.mkdir(parents=True)
        lines = []
        for name in files:
            data = f"{artifact}:{name}".encode() * 3
            payloads[name] = data
            (installers / name).write_bytes(data)
            lines.append(f"{digest(data)}  {name}")
        manifest = manifest_override(artifact, lines) if manifest_override else lines
        (installers / "SHA256SUMS.txt").write_text("\n".join(manifest) + "\n", encoding="utf-8")
    return payloads


def changelog(tmp_path, version="1.4.0"):
    path = tmp_path / "CHANGELOG.md"
    path.write_text(
        "# Changelog\n\n## [Unreleased]\n\n- later work\n\n"
        f"## [{version}] - Unreleased\n\n### Added\n\n- Revora Cloud Desktop installers.\n\n"
        "## [1.3.0] - 2026-11-17\n\n- older\n",
        encoding="utf-8",
    )
    return path


def test_valid_artifacts_produce_the_release_manifest(prepare_release, tmp_path):
    payloads = build_tree(tmp_path / "release")
    output = tmp_path / "assets"
    notes = tmp_path / "notes.md"

    assert (
        prepare_release.main(
            [
                "--input-dir",
                str(tmp_path / "release"),
                "--output-dir",
                str(output),
                "--changelog",
                str(changelog(tmp_path)),
                "--tag",
                "v1.4.0",
                "--notes-output",
                str(notes),
            ]
        )
        == 0
    )

    # GitHub stores sanitized asset names, so the release copies use them.
    released = {name.replace(" ", "."): data for name, data in payloads.items()}
    expected = set(released) | {"SHA256SUMS.txt"}
    assert {p.name for p in output.iterdir()} == expected
    for name, data in released.items():
        assert (output / name).read_bytes() == data

    raw_manifest = (output / "SHA256SUMS.txt").read_bytes()
    assert b"\r" not in raw_manifest, "sha256sum -c rejects CRLF manifests"
    lines = raw_manifest.decode("utf-8").splitlines()
    assert len(lines) == 6
    recorded = dict(reversed(line.split("  ", 1)) for line in lines)
    assert set(recorded) == set(released)
    assert "SHA256SUMS.txt" not in recorded
    for name, value in recorded.items():
        assert value == digest(released[name])

    text = notes.read_text(encoding="utf-8")
    assert "Revora Cloud Desktop v1.4.0" in text
    assert "Revora Cloud Desktop installers." in text
    assert "Revora.Cloud.msi" in text
    assert "Known limitations" in text
    assert "unsigned" in text and "not notarized" in text
    assert "Revora Local" in text


@pytest.mark.parametrize(
    "source,expected",
    [
        ("Revora Cloud.msi", "Revora.Cloud.msi"),
        ("Revora Cloud.dmg", "Revora.Cloud.dmg"),
        ("Revora Cloud.app.zip", "Revora.Cloud.app.zip"),
        ("revora-cloud.deb", "revora-cloud.deb"),
        ("revora-cloud.rpm", "revora-cloud.rpm"),
        ("revora-cloud.AppImage", "revora-cloud.AppImage"),
        ("SHA256SUMS.txt", "SHA256SUMS.txt"),
    ],
)
def test_release_asset_names_match_github_normalization(prepare_release, source, expected):
    """GitHub replaces unsafe characters (spaces) with dots on upload."""
    assert prepare_release.release_asset_name(source) == expected


def test_colliding_normalized_asset_names_fail(prepare_release, tmp_path, monkeypatch):
    monkeypatch.setattr(
        prepare_release,
        "ARTIFACTS",
        {"revora-cloud-windows-x64": ("Revora Cloud.msi", "Revora.Cloud.msi")},
    )
    installers = tmp_path / "release" / "revora-cloud-windows-x64" / "installers"
    installers.mkdir(parents=True)
    lines = []
    for name in ("Revora Cloud.msi", "Revora.Cloud.msi"):
        data = name.encode()
        (installers / name).write_bytes(data)
        lines.append(f"{digest(data)}  {name}")
    (installers / "SHA256SUMS.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")

    with pytest.raises(SystemExit) as excinfo:
        prepare_release.main(["--input-dir", str(tmp_path / "release"), "--output-dir", str(tmp_path / "assets")])
    assert excinfo.value.code == 1


def test_rerun_cleans_the_output_directory(prepare_release, tmp_path):
    build_tree(tmp_path / "release")
    output = tmp_path / "assets"
    output.mkdir()
    (output / "stale.txt").write_text("old", encoding="utf-8")
    assert prepare_release.main(["--input-dir", str(tmp_path / "release"), "--output-dir", str(output)]) == 0
    assert not (output / "stale.txt").exists()


@pytest.mark.parametrize(
    "mutation",
    ["missing-artifact", "extra-file", "tampered-installer", "manifest-missing-entry", "manifest-lists-itself", "empty-installer"],
)
def test_invalid_artifacts_fail_before_publishing(prepare_release, tmp_path, mutation):
    release = tmp_path / "release"
    manifest_override = None
    if mutation == "manifest-missing-entry":
        manifest_override = lambda artifact, lines: lines[:-1] if artifact == "revora-cloud-linux-x64" else lines
    if mutation == "manifest-lists-itself":
        manifest_override = lambda artifact, lines: lines + [f"{'0' * 64}  SHA256SUMS.txt"]
    build_tree(release, manifest_override=manifest_override)

    if mutation == "missing-artifact":
        import shutil

        shutil.rmtree(release / "revora-cloud-macos-universal")
    elif mutation == "extra-file":
        (release / "revora-cloud-windows-x64" / "installers" / "diagnostics.zip").write_bytes(b"x")
    elif mutation == "tampered-installer":
        target = release / "revora-cloud-linux-x64" / "installers" / "revora-cloud.rpm"
        target.write_bytes(target.read_bytes() + b"tampered")
    elif mutation == "empty-installer":
        (release / "revora-cloud-windows-x64" / "installers" / "Revora Cloud.msi").write_bytes(b"")

    with pytest.raises(SystemExit) as excinfo:
        prepare_release.main(["--input-dir", str(release), "--output-dir", str(tmp_path / "assets")])
    assert excinfo.value.code == 1


def test_unknown_changelog_version_fails(prepare_release, tmp_path):
    build_tree(tmp_path / "release")
    with pytest.raises(SystemExit) as excinfo:
        prepare_release.main(
            [
                "--input-dir",
                str(tmp_path / "release"),
                "--output-dir",
                str(tmp_path / "assets"),
                "--changelog",
                str(changelog(tmp_path)),
                "--tag",
                "v9.9.9",
                "--notes-output",
                str(tmp_path / "notes.md"),
            ]
        )
    assert excinfo.value.code == 1
