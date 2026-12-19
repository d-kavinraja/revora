#!/usr/bin/env python3
"""Verify built Revora Cloud desktop artifacts for one platform.

Generic checks (always):
  - desktop/config/revora-app.json passes validate-config.py
  - every required artifact extension exists in installers/<platform>/
  - every artifact is a non-empty regular file
  - every artifact matches its recorded SHA-256 checksum

Native metadata checks (when run on the matching OS, unless --skip-native):
  - windows: inspect-msi.ps1 (Windows Installer COM API, read-only)
  - macos:   inspect-macos.sh (hdiutil, plutil, lipo, codesign)
  - linux:   inspect-linux.sh (dpkg-deb, rpm, AppImage extraction)

Staged layout (--staged-dir): the staging root contains exactly one
top-level `installers/` folder holding the canonical installers for the
platform plus SHA256SUMS.txt, with valid checksums and no diagnostics.

Exit codes: 0 verified, 1 verification failure, 2 usage/config error.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import re
import subprocess
import sys
from pathlib import Path

EXPECTED = {
    "windows": {"required": (".msi",), "optional": (".exe",)},
    "macos": {"required": (".dmg", ".app.zip"), "optional": ()},
    "linux": {"required": (".deb", ".rpm", ".appimage"), "optional": (".pkg.tar.zst",)},
}
SKIP_NAMES = {".gitkeep", ".gitignore", ".DS_Store"}
CHUNK = 1024 * 1024


def current_platform() -> str:
    if sys.platform.startswith("win"):
        return "windows"
    if sys.platform == "darwin":
        return "macos"
    return "linux"


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(CHUNK), b""):
            digest.update(chunk)
    return digest.hexdigest()


def artifact_kind(name: str) -> str:
    lower = name.lower()
    if lower.endswith(".app.zip"):
        return ".app.zip"
    return os.path.splitext(lower)[1]


def load_module(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def load_checksums(checksum_dir: Path) -> dict[str, list[str]]:
    recorded: dict[str, list[str]] = {}
    if not checksum_dir.is_dir():
        return recorded
    for path in sorted(checksum_dir.iterdir()):
        if not path.is_file():
            continue
        if not (path.name.endswith(".sha256") or path.name.startswith("SHA256SUMS")):
            continue
        for line in path.read_text(encoding="ascii", errors="replace").splitlines():
            match = re.match(r"^([0-9a-fA-F]{64})\s+\*?(.+?)\s*$", line)
            if match:
                recorded.setdefault(match.group(2), []).append(match.group(1).lower())
    return recorded


def native_inspection(platform: str, out_dir: Path, scripts_dir: Path, problems: list[str]) -> str:
    if platform != current_platform():
        return f"skipped (host is {current_platform()}, artifacts are {platform})"

    if platform == "windows":
        msi = next((p for p in out_dir.iterdir() if artifact_kind(p.name) == ".msi"), None)
        if msi is None:
            problems.append("native: no MSI to inspect")
            return "failed"
        command = [
            "powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
            "-File", str(scripts_dir / "inspect-msi.ps1"),
            "-MsiPath", str(msi),
        ]
    elif platform == "macos":
        command = ["bash", str(scripts_dir / "inspect-macos.sh"), "--dir", str(out_dir)]
    else:
        command = ["bash", str(scripts_dir / "inspect-linux.sh"), "--dir", str(out_dir)]

    print(f"==> native inspection: {' '.join(command)}")
    result = subprocess.run(command, text=True, errors="replace", check=False)
    if result.returncode != 0:
        problems.append(f"native inspection failed with exit code {result.returncode}")
        return "failed"
    return "passed"


def main(argv: list[str] | None = None) -> int:
    here = Path(__file__).resolve().parent
    desktop_dir = here.parent
    repo_root = desktop_dir.parent

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("platform", nargs="?", choices=sorted(EXPECTED), default=current_platform())
    parser.add_argument("--installers-root", default=str(repo_root / "installers"))
    parser.add_argument("--checksums-dir", default=str(desktop_dir / "checksums"))
    parser.add_argument("--config", default=str(desktop_dir / "config" / "revora-app.json"))
    parser.add_argument("--schema", default=str(desktop_dir / "config" / "pake.schema.json"))
    parser.add_argument("--skip-native", action="store_true")
    parser.add_argument("--staged-dir", default=None, help="Verify a staging root containing installers/")
    parser.add_argument("--report", default=None, help="Write a JSON verification report here")
    args = parser.parse_args(argv)

    platform = args.platform
    out_dir = Path(args.installers_root) / platform
    checksum_dir = Path(args.checksums_dir)
    problems: list[str] = []
    report: dict = {"platform": platform, "artifacts": [], "checks": {}}

    # ---- 1. Config identity -------------------------------------------------
    try:
        validator = load_module(here / "validate-config.py", "revora_validate_config")
        config = validator.load_json(args.config)
        schema = validator.load_json(args.schema)
        config_problems = validator.validate(config, schema)
    except Exception as exc:  # noqa: BLE001 - report, never crash the verifier
        config_problems = [f"config could not be validated: {exc}"]
    problems.extend(config_problems)
    report["checks"]["config"] = "failed" if config_problems else "passed"

    # ---- 2. Artifacts -------------------------------------------------------
    if not out_dir.is_dir():
        problems.append(f"installer directory missing: {out_dir}")
        files: list[Path] = []
    else:
        files = [
            path for path in sorted(out_dir.iterdir())
            if path.is_file() and path.name not in SKIP_NAMES
        ]
    kinds = {artifact_kind(path.name): path for path in files}
    for extension in EXPECTED[platform]["required"]:
        if extension not in kinds:
            problems.append(
                f"required {platform} artifact {extension} missing in {out_dir}; "
                f"found: {[p.name for p in files] or 'none'}"
            )

    recorded = load_checksums(checksum_dir)
    for path in files:
        kind = artifact_kind(path.name)
        if kind not in EXPECTED[platform]["required"] and kind not in EXPECTED[platform]["optional"]:
            print(f"WARNING: unexpected artifact extension {kind!r}: {path.name}")
        size = path.stat().st_size
        digest = sha256_of(path)
        entry = {"name": path.name, "size": size, "sha256": digest}
        if size == 0:
            problems.append(f"{path.name}: empty file")
            entry["status"] = "empty"
        elif path.name not in recorded:
            problems.append(f"{path.name}: no recorded checksum in {checksum_dir}")
            entry["status"] = "unchecksummed"
        elif digest not in recorded[path.name]:
            problems.append(
                f"{path.name}: checksum mismatch (recorded {recorded[path.name]}, actual {digest})"
            )
            entry["status"] = "checksum-mismatch"
        else:
            entry["status"] = "ok"
        report["artifacts"].append(entry)

    # ---- 3. Native metadata -------------------------------------------------
    if args.skip_native:
        report["checks"]["native"] = "skipped"
    else:
        report["checks"]["native"] = native_inspection(platform, out_dir, here, problems)

    # ---- 4. Staged user-facing layout ---------------------------------------
    if args.staged_dir:
        try:
            stager = load_module(here / "stage-artifacts.py", "revora_stage_artifacts")
            staged_problems = stager.verify_layout(Path(args.staged_dir), platform)
        except Exception as exc:  # noqa: BLE001 - report, never crash the verifier
            staged_problems = [f"staged layout could not be verified: {exc}"]
        problems.extend(staged_problems)
        report["checks"]["staged"] = "failed" if staged_problems else "passed"
        report["stagedDir"] = str(args.staged_dir)

    report["problems"] = problems
    report["result"] = "failed" if problems else "passed"
    if args.report:
        report_path = Path(args.report)
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        print(f"report: {report_path}")

    print()
    for artifact in report["artifacts"]:
        print(
            f"{artifact['status'].upper():>18}  {artifact['name']} "
            f"({artifact['size']} bytes) sha256={artifact['sha256']}"
        )
    if problems:
        print("VERIFICATION FAILED:")
        for problem in problems:
            print(f"  - {problem}")
        return 1
    print(f"VERIFICATION PASSED for {platform}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
