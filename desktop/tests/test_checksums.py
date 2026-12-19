"""Checksum generation and verification, including names with spaces."""
from __future__ import annotations


def test_generate_and_verify(generate_checksums, tmp_path):
    artifacts = tmp_path / "artifacts"
    artifacts.mkdir()
    (artifacts / "Revora Cloud.msi").write_bytes(b"msi-bytes")
    (artifacts / "revora-cloud.deb").write_bytes(b"deb-bytes")
    (artifacts / ".gitkeep").write_bytes(b"")
    output = tmp_path / "checksums" / "SHA256SUMS.txt"

    assert generate_checksums.main(
        ["--dir", str(artifacts), "--output", str(output), "--per-file-dir", str(tmp_path / "checksums")]
    ) == 0

    text = output.read_text(encoding="ascii")
    assert "Revora Cloud.msi" in text
    assert "revora-cloud.deb" in text
    assert ".gitkeep" not in text
    assert (tmp_path / "checksums" / "Revora Cloud.msi.sha256").is_file()

    assert generate_checksums.main(["--dir", str(artifacts), "--output", str(output), "--verify"]) == 0


def test_tampered_artifact_fails_verification(generate_checksums, tmp_path):
    artifacts = tmp_path / "artifacts"
    artifacts.mkdir()
    artifact = artifacts / "app.dmg"
    artifact.write_bytes(b"original")
    output = tmp_path / "SHA256SUMS.txt"
    assert generate_checksums.main(["--dir", str(artifacts), "--output", str(output)]) == 0

    artifact.write_bytes(b"tampered")
    assert generate_checksums.main(["--dir", str(artifacts), "--output", str(output), "--verify"]) == 1


def test_missing_artifact_fails_verification(generate_checksums, tmp_path):
    artifacts = tmp_path / "artifacts"
    artifacts.mkdir()
    artifact = artifacts / "app.dmg"
    artifact.write_bytes(b"original")
    output = tmp_path / "SHA256SUMS.txt"
    assert generate_checksums.main(["--dir", str(artifacts), "--output", str(output)]) == 0

    artifact.unlink()
    assert generate_checksums.main(["--dir", str(artifacts), "--output", str(output), "--verify"]) == 1


def test_empty_directory_is_an_error(generate_checksums, tmp_path):
    artifacts = tmp_path / "artifacts"
    artifacts.mkdir()
    (artifacts / ".gitkeep").write_bytes(b"")
    assert generate_checksums.main(["--dir", str(artifacts), "--output", str(tmp_path / "sums.txt")]) == 1


def test_missing_directory_is_a_usage_error(generate_checksums, tmp_path):
    assert generate_checksums.main(["--dir", str(tmp_path / "nope"), "--output", str(tmp_path / "sums.txt")]) == 2
