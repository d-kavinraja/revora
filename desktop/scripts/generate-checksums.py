#!/usr/bin/env python3
"""Generate or verify SHA-256 checksums for desktop build artifacts.

Usage:
  generate-checksums.py --dir installers/windows --output desktop/checksums/SHA256SUMS-windows-x64.txt \
      [--per-file-dir desktop/checksums]
  generate-checksums.py --dir installers/windows --output ... --verify

Only regular files are hashed; .gitkeep/.gitignore/.DS_Store are skipped.
Exit codes: 0 success, 1 verification failure or empty input, 2 usage error.
"""
from __future__ import annotations

import argparse
import hashlib
import re
import sys
from pathlib import Path

SKIP_NAMES = {".gitkeep", ".gitignore", ".DS_Store"}
CHUNK = 1024 * 1024


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(CHUNK), b""):
            digest.update(chunk)
    return digest.hexdigest()


def artifact_files(directory: Path) -> list[Path]:
    return sorted(
        path
        for path in directory.iterdir()
        if path.is_file()
        and path.name not in SKIP_NAMES
        and not path.name.endswith(".sha256")
        and not path.name.startswith("SHA256SUMS")
    )


def parse_sums(path: Path) -> dict[str, str]:
    recorded: dict[str, str] = {}
    for line in path.read_text(encoding="ascii", errors="replace").splitlines():
        match = re.match(r"^([0-9a-fA-F]{64})\s+\*?(.+?)\s*$", line)
        if match:
            recorded[match.group(2)] = match.group(1).lower()
    return recorded


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dir", required=True, help="Directory containing build artifacts")
    parser.add_argument("--output", required=True, help="Combined SHA256SUMS file")
    parser.add_argument("--per-file-dir", default=None, help="Also write <artifact>.sha256 here")
    parser.add_argument("--verify", action="store_true", help="Verify --output instead of writing it")
    args = parser.parse_args(argv)

    directory = Path(args.dir)
    output = Path(args.output)
    if not directory.is_dir():
        print(f"CHECKSUM ERROR: artifact directory not found: {directory}", file=sys.stderr)
        return 2
    files = artifact_files(directory)
    if not files:
        print(f"CHECKSUM ERROR: no artifacts in {directory}", file=sys.stderr)
        return 1

    actual = {path.name: sha256_of(path) for path in files}

    if args.verify:
        if not output.is_file():
            print(f"CHECKSUM ERROR: checksum file not found: {output}", file=sys.stderr)
            return 1
        recorded = parse_sums(output)
        problems = []
        for name, digest in actual.items():
            if name not in recorded:
                problems.append(f"{name}: no recorded checksum")
            elif recorded[name] != digest:
                problems.append(f"{name}: recorded {recorded[name]}, actual {digest}")
        for name in sorted(set(recorded) - set(actual)):
            problems.append(f"{name}: recorded but missing from {directory}")
        if problems:
            print("CHECKSUM VERIFICATION FAILED:", file=sys.stderr)
            for problem in problems:
                print(f"  - {problem}", file=sys.stderr)
            return 1
        print(f"CHECKSUM VERIFICATION PASSED: {len(actual)} artifact(s) in {directory}")
        return 0

    output.parent.mkdir(parents=True, exist_ok=True)
    lines = [f"{digest}  {name}" for name, digest in sorted(actual.items())]
    output.write_text("\n".join(lines) + "\n", encoding="ascii")
    print(f"wrote {output}")
    if args.per_file_dir:
        per_file = Path(args.per_file_dir)
        per_file.mkdir(parents=True, exist_ok=True)
        for name, digest in sorted(actual.items()):
            (per_file / f"{name}.sha256").write_text(f"{digest}  {name}\n", encoding="ascii")
        print(f"wrote {len(actual)} per-file checksum(s) to {per_file}")
    for name, digest in sorted(actual.items()):
        print(f"  {digest}  {name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
