#!/usr/bin/env python3
"""Stage user-facing desktop installer artifacts and generate SHA256SUMS.txt.

The GitHub Actions artifacts are always ZIP downloads; this script controls
what goes inside the user-facing ZIP. It builds exactly one top-level folder:

    <stage-root>/
    └── installers/
        ├── <canonical installer files>
        └── SHA256SUMS.txt

Canonical installers:
  windows  Revora Cloud.msi
  macos    Revora Cloud.dmg, Revora Cloud.app.zip
  linux    revora-cloud.deb, revora-cloud.rpm, revora-cloud.AppImage

Logs, reports, JSON metadata and per-file .sha256 files never enter this tree
and are never uploaded: the installers and their manifest are the only
published files. Source installers and anything outside the staging root are
never deleted.

Usage:
  stage-artifacts.py --platform linux --stage-dir artifacts/linux \
      --output installers/linux/revora-cloud.deb \
      --output installers/linux/revora-cloud.rpm \
      --output installers/linux/revora-cloud.AppImage
  stage-artifacts.py --platform linux --stage-dir artifacts/linux --verify

Exit codes: 0 success, 1 validation failure, 2 usage error.
"""
from __future__ import annotations

import argparse
import hashlib
import shutil
import sys
from pathlib import Path

CANONICAL = {
    "windows": ("Revora Cloud.msi",),
    "macos": ("Revora Cloud.dmg", "Revora Cloud.app.zip"),
    "linux": ("revora-cloud.deb", "revora-cloud.rpm", "revora-cloud.AppImage"),
}
CHECKSUM_NAME = "SHA256SUMS.txt"
STAGE_SUBDIR = "installers"
CHUNK = 1024 * 1024


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(CHUNK), b""):
            digest.update(chunk)
    return digest.hexdigest()


def parse_sums(path: Path) -> dict[str, str]:
    recorded: dict[str, str] = {}
    for line in path.read_text(encoding="ascii", errors="replace").splitlines():
        parts = line.split(None, 1)
        if len(parts) == 2 and len(parts[0]) == 64:
            recorded[parts[1].strip().lstrip("*")] = parts[0].lower()
    return recorded


def overlap_problems(stage_dir: Path, outputs: list[Path]) -> list[str]:
    """Reject destinations whose cleanup could delete an installer source."""
    problems = []
    stage = stage_dir.resolve()
    if stage.exists() and stage.is_file():
        problems.append(f"staging destination is a file, not a directory: {stage}")
    for output in outputs:
        source = output.resolve()
        if stage == source:
            problems.append(f"staging directory equals installer source: {stage}")
        elif stage in source.parents:
            problems.append(
                f"staging directory contains installer source: {source} is inside {stage}"
            )
    return problems


def verify_layout(stage_root: Path, platform: str) -> list[str]:
    """Return every problem with a staged tree (empty list = valid)."""
    problems: list[str] = []
    if platform not in CANONICAL:
        return [f"unknown platform {platform!r}"]
    if not stage_root.is_dir():
        return [f"staging root not found: {stage_root}"]

    top = {entry.name for entry in stage_root.iterdir()}
    expected_top = {STAGE_SUBDIR}
    if top - expected_top:
        problems.append(f"unexpected entries in staging root: {sorted(top - expected_top)}")
    if expected_top - top:
        problems.append(f"missing entries in staging root: {sorted(expected_top - top)}")

    installers = stage_root / STAGE_SUBDIR
    if not installers.is_dir():
        problems.append(f"installers directory not found: {installers}")
        return problems

    entries = list(installers.iterdir())
    directories = [entry.name for entry in entries if entry.is_dir()]
    if directories:
        problems.append(f"installers directory contains subdirectories: {sorted(directories)}")
    files = {entry.name for entry in entries if entry.is_file()}
    expected = set(CANONICAL[platform]) | {CHECKSUM_NAME}
    missing = expected - files
    unexpected = files - expected
    if missing:
        problems.append(f"missing staged files: {sorted(missing)}")
    if unexpected:
        problems.append(f"unexpected staged files: {sorted(unexpected)}")

    sums_path = installers / CHECKSUM_NAME
    if sums_path.is_file():
        recorded = parse_sums(sums_path)
        installers_expected = set(CANONICAL[platform])
        if set(recorded) != installers_expected:
            problems.append(
                f"{CHECKSUM_NAME} entries {sorted(recorded)} do not match installers {sorted(installers_expected)}"
            )
        for name in sorted(installers_expected & set(recorded)):
            path = installers / name
            if not path.is_file():
                continue
            if path.stat().st_size == 0:
                problems.append(f"staged file is empty: {name}")
                continue
            actual = sha256_of(path)
            if actual != recorded[name]:
                problems.append(f"{name}: recorded {recorded[name]}, actual {actual}")
    return problems


def stage(platform: str, stage_root: Path, outputs: list[Path]) -> list[str]:
    """Build <stage-root>/installers/ and write its checksum manifest."""
    if platform not in CANONICAL:
        raise ValueError(f"unknown platform {platform!r}")
    if not outputs:
        raise ValueError("at least one --output is required")

    expected = CANONICAL[platform]
    names = [path.name for path in outputs]
    if len(set(names)) != len(names):
        raise ValueError(f"duplicate --output names: {sorted(names)}")
    missing = set(expected) - set(names)
    unexpected = set(names) - set(expected)
    if missing:
        raise ValueError(f"missing required installer(s) for {platform}: {sorted(missing)}")
    if unexpected:
        raise ValueError(f"unexpected installer name(s) for {platform}: {sorted(unexpected)}")

    problems = []
    for path in outputs:
        if not path.is_file():
            problems.append(f"installer not found: {path}")
        elif path.stat().st_size == 0:
            problems.append(f"installer is empty: {path}")
    if problems:
        raise ValueError("; ".join(problems))

    # Resolve and validate overlap BEFORE touching the destination.
    problems = overlap_problems(stage_root, outputs)
    if problems:
        raise ValueError("; ".join(problems))

    # Clean only the intended staging destination.
    if stage_root.exists():
        for child in stage_root.iterdir():
            if child.is_dir() and not child.is_symlink():
                shutil.rmtree(child)
            else:
                child.unlink()
    else:
        stage_root.mkdir(parents=True)

    installers = stage_root / STAGE_SUBDIR
    installers.mkdir()
    for path in outputs:
        shutil.copy2(path, installers / path.name)

    lines = [f"{sha256_of(installers / name)}  {name}" for name in sorted(expected)]
    (installers / CHECKSUM_NAME).write_text("\n".join(lines) + "\n", encoding="ascii")
    return lines


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--platform", required=True, choices=sorted(CANONICAL))
    parser.add_argument("--stage-dir", required=True, help="Staging root (will contain installers/)")
    parser.add_argument(
        "--output",
        action="append",
        default=[],
        help="Generated installer path (repeat once per canonical artifact)",
    )
    parser.add_argument("--verify", action="store_true", help="Verify an existing staged tree")
    args = parser.parse_args(argv)

    stage_root = Path(args.stage_dir)
    if args.verify:
        if args.output:
            print("STAGE ERROR: --verify does not accept --output", file=sys.stderr)
            return 2
        problems = verify_layout(stage_root, args.platform)
        if problems:
            print("STAGED ARTIFACT VERIFICATION FAILED:", file=sys.stderr)
            for problem in problems:
                print(f"  - {problem}", file=sys.stderr)
            return 1
        print(f"STAGED ARTIFACT VERIFICATION PASSED: {stage_root} ({args.platform})")
        for line in (stage_root / STAGE_SUBDIR / CHECKSUM_NAME).read_text(encoding="ascii").splitlines():
            print(f"  installers/{line}")
        return 0

    try:
        lines = stage(args.platform, stage_root, [Path(output) for output in args.output])
    except ValueError as exc:
        print(f"STAGE ERROR: {exc}", file=sys.stderr)
        return 1
    print(f"staged {len(lines)} installer(s) for {args.platform} in {stage_root / STAGE_SUBDIR}")
    for line in lines:
        print(f"  {line}")
    print(f"  wrote {stage_root / STAGE_SUBDIR / CHECKSUM_NAME}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
