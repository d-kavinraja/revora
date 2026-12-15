"""Assemble the public release assets from the three platform artifacts.

The desktop workflows upload exactly one artifact per platform whose only
top-level folder is ``installers/``::

    revora-cloud-windows-x64/installers/Revora Cloud.msi, SHA256SUMS.txt
    revora-cloud-macos-universal/installers/Revora Cloud.dmg, Revora Cloud.app.zip, SHA256SUMS.txt
    revora-cloud-linux-x64/installers/revora-cloud.deb, revora-cloud.rpm, revora-cloud.AppImage, SHA256SUMS.txt

This script is the release gate before a GitHub Release is created:

- every expected artifact folder must exist and contain exactly the canonical
  installers plus its platform manifest (nothing else, no subdirectories);
- every platform manifest must list exactly that platform's installers, must
  not list itself, and every recorded SHA-256 must match the file;
- the canonical installers are copied to one output directory under the names
  GitHub stores for release assets (spaces become dots) and a combined
  ``SHA256SUMS.txt`` is written with exactly one entry per installer (never an
  entry for the manifest itself) and verified immediately;
- with ``--changelog``/``--tag``/``--notes-output`` the release notes are
  extracted from the tag's CHANGELOG section and a fixed verification and
  limitations footer is appended.

Any problem exits non-zero so the workflow never reaches the publish step.
"""

from __future__ import annotations

import argparse
import hashlib
import re
import shutil
import sys
from pathlib import Path

# Artifact name -> installers it must contain. Keep in sync with
# desktop/scripts/stage-artifacts.py, which writes the artifact contents.
ARTIFACTS = {
    "revora-cloud-windows-x64": ("Revora Cloud.msi",),
    "revora-cloud-macos-universal": ("Revora Cloud.dmg", "Revora Cloud.app.zip"),
    "revora-cloud-linux-x64": ("revora-cloud.deb", "revora-cloud.rpm", "revora-cloud.AppImage"),
}

INSTALLERS_DIR = "installers"
CHECKSUM_NAME = "SHA256SUMS.txt"
MANIFEST_LINE = re.compile(r"^([0-9a-f]{64}) [ *](.+)$")
TAG_FORMAT = re.compile(r"^v(\d+)\.(\d+)\.(\d+)$")
UNSAFE_ASSET_CHARS = re.compile(r"[^A-Za-z0-9._-]+")


def release_asset_name(source_name: str) -> str:
    """The name GitHub stores for an uploaded release asset.

    GitHub sanitizes asset names: every run of characters outside
    ``[A-Za-z0-9._-]`` becomes one dot. The v1.4.0 release proved it -
    ``Revora Cloud.msi`` was published as ``Revora.Cloud.msi`` - and the
    release workflow compares against the stored names, so the manifest must
    be written with them too.
    """
    normalized = UNSAFE_ASSET_CHARS.sub(".", source_name).strip(".")
    if not normalized:
        raise ValueError(f"asset name {source_name!r} normalizes to nothing")
    return normalized

NOTES_FOOTER = """
---

## Download verification

Every release asset is listed in `SHA256SUMS.txt` (the manifest does not list
itself). Compare the SHA-256 hash of the file you downloaded with the matching
line before installing:

```bash
# Linux
sha256sum -c SHA256SUMS.txt
# macOS
shasum -a 256 "Revora.Cloud.dmg"
# Windows (PowerShell)
Get-FileHash ".\\Revora.Cloud.msi" -Algorithm SHA256
```

## Supported platforms

| Platform | Assets |
|---|---|
| Windows (64-bit) | `Revora.Cloud.msi` |
| macOS (universal: Apple silicon and Intel) | `Revora.Cloud.dmg`, `Revora.Cloud.app.zip` |
| Linux (64-bit) | `revora-cloud.deb`, `revora-cloud.rpm`, `revora-cloud.AppImage` |

Installation and uninstallation guides: <https://github.com/d-kavinraja/revora/blob/main/frontend/src/content/docs/desktop-overview.md>

## Known limitations

- The Windows MSI is **unsigned**, so SmartScreen may warn before installation.
- The macOS build is **ad-hoc signed only and not notarized**, so Gatekeeper
  may block the first launch (right-click -> Open, or Privacy & Security ->
  Open Anyway).
- Revora Cloud Desktop is a window around the deployed Revora Cloud website at
  <https://revora-pr.vercel.app/>; it is not a local backend.
- Revora Local is a separate product under planning and development and is not
  part of these installers.
"""


def fail(message: str) -> None:
    print(f"RELEASE PREPARATION FAILED: {message}", file=sys.stderr)
    raise SystemExit(1)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def parse_manifest(path: Path) -> dict[str, str]:
    if not path.is_file():
        fail(f"{path} is missing")
    recorded: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line:
            continue
        match = MANIFEST_LINE.match(line)
        if not match:
            fail(f"{path}: malformed manifest line {raw!r}")
        digest, name = match.groups()
        if name in recorded:
            fail(f"{path}: duplicate entry for {name}")
        recorded[name] = digest
    return recorded


def verify_platform(input_dir: Path, artifact: str, expected: tuple[str, ...]) -> Path:
    """Verify one artifact tree and its manifest; return the installers dir."""
    installers = input_dir / artifact / INSTALLERS_DIR
    if not installers.is_dir():
        fail(f"{installers} is missing (artifact {artifact} was not downloaded)")

    entries = sorted(installers.iterdir())
    directories = [entry.name for entry in entries if not entry.is_file()]
    if directories:
        fail(f"{installers}: unexpected directories {directories}")
    names = {entry.name for entry in entries}
    wanted = set(expected) | {CHECKSUM_NAME}
    if names != wanted:
        missing = sorted(wanted - names)
        extra = sorted(names - wanted)
        fail(f"{installers}: missing={missing} unexpected={extra}")

    for name in expected:
        if (installers / name).stat().st_size == 0:
            fail(f"{installers / name} is empty")

    recorded = parse_manifest(installers / CHECKSUM_NAME)
    if set(recorded) != set(expected):
        fail(
            f"{installers / CHECKSUM_NAME}: lists {sorted(recorded)} "
            f"but the artifact contains {sorted(expected)}"
        )
    for name, digest in recorded.items():
        actual = sha256(installers / name)
        if actual != digest:
            fail(f"{installers / name}: checksum mismatch (manifest {digest}, actual {actual})")
    return installers


def changelog_section(changelog: Path, tag: str) -> str:
    match = TAG_FORMAT.match(tag)
    if not match:
        fail(f"tag {tag!r} is not vX.Y.Z")
    version = ".".join(match.groups())
    lines = changelog.read_text(encoding="utf-8").splitlines()
    start = None
    for index, line in enumerate(lines):
        if line.startswith(f"## [{version}]"):
            start = index
            break
    if start is None:
        fail(f"{changelog} has no '## [{version}]' section")
    end = len(lines)
    for index in range(start + 1, len(lines)):
        if lines[index].startswith("## ["):
            end = index
            break
    body = "\n".join(lines[start + 1 : end]).strip()
    if not body:
        fail(f"{changelog}: the [{version}] section is empty")
    return body


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--input-dir", required=True, type=Path, help="root of the downloaded artifacts")
    parser.add_argument("--output-dir", required=True, type=Path, help="where the release assets are written")
    parser.add_argument("--changelog", type=Path, help="CHANGELOG.md used for the release notes")
    parser.add_argument("--tag", help="release tag, e.g. v1.4.0")
    parser.add_argument("--notes-output", type=Path, help="write the release notes here")
    args = parser.parse_args(argv)

    if bool(args.changelog) != bool(args.notes_output) or (args.notes_output and not args.tag):
        fail("--changelog, --tag and --notes-output must be used together")

    build_files: dict[str, Path] = {}
    for artifact, expected in ARTIFACTS.items():
        for name in expected:
            if name in build_files:
                fail(f"{name} appears in more than one artifact")
            build_files[name] = verify_platform(args.input_dir, artifact, expected) / name

    # The release stores the sanitized names (spaces become dots), so the
    # copied assets and the combined manifest use exactly those names.
    sources: dict[str, Path] = {}
    for name, path in build_files.items():
        release_name = release_asset_name(name)
        if release_name in sources:
            fail(f"{name} and another asset both normalize to {release_name}")
        sources[release_name] = path

    output = args.output_dir
    if output.exists():
        for stale in output.iterdir():
            if stale.is_dir():
                shutil.rmtree(stale)
            else:
                stale.unlink()
    output.mkdir(parents=True, exist_ok=True)

    for name, source in sorted(sources.items()):
        shutil.copy2(source, output / name)

    manifest_lines = [f"{sha256(output / name)}  {name}" for name in sorted(sources)]
    manifest = output / CHECKSUM_NAME
    # LF only: sha256sum -c treats a trailing carriage return as part of the
    # file name, so a Windows-generated manifest would fail on every line.
    manifest.write_text("\n".join(manifest_lines) + "\n", encoding="utf-8", newline="\n")

    recorded = parse_manifest(manifest)
    if set(recorded) != set(sources):
        fail(f"{manifest}: does not list exactly the six installers")
    for name, digest in recorded.items():
        if sha256(output / name) != digest:
            fail(f"{manifest}: {name} does not verify against the combined manifest")

    if args.notes_output:
        notes = changelog_section(args.changelog, args.tag)
        args.notes_output.write_text(
            f"# Revora Cloud Desktop {args.tag}\n\n{notes}\n{NOTES_FOOTER}",
            encoding="utf-8",
            newline="\n",
        )

    print(f"Release assets ready in {output}: {len(sources)} installers + {CHECKSUM_NAME}")
    for line in manifest_lines:
        print(f"  {line}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
