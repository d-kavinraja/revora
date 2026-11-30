"""Fail on new Ruff findings while grandfathering the pre-existing set.

The backend predates its lint gate, so ``ruff check .`` currently reports
findings in files unrelated to this change. Rewriting all of them would create
a large, risky diff. Instead, ``ruff-baseline.json`` records the existing
findings by file, rule and message, with a count.

CI fails when Ruff reports *more* occurrences than the baseline. A legacy file
can still be edited without line-number-only false positives, while a genuinely
new violation fails the gate. Fixing a finding is always welcome: run
``python scripts/check_ruff_baseline.py --update`` afterwards to tighten the
baseline. Review that diff - entries should only disappear.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASELINE = ROOT / "ruff-baseline.json"


def _ruff_version() -> str:
    result = subprocess.run(
        [sys.executable, "-m", "ruff", "--version"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise SystemExit(result.stderr.strip() or "ruff is not installed")
    return result.stdout.strip().split()[-1]


def _run_ruff() -> list[dict]:
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "ruff",
            "check",
            ".",
            "--no-cache",
            "--output-format",
            "json",
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    # Ruff exits 1 when it finds violations; 2 means the run itself failed.
    if result.returncode not in (0, 1):
        raise SystemExit(result.stderr.strip() or "ruff check failed to run")
    try:
        return json.loads(result.stdout or "[]")
    except json.JSONDecodeError as exc:
        raise SystemExit(f"could not parse ruff JSON output: {exc}") from exc


def _key(finding: dict) -> str:
    path = Path(finding["filename"]).resolve()
    try:
        relative = path.relative_to(ROOT).as_posix()
    except ValueError:
        relative = path.as_posix()
    return f"{relative}|{finding['code']}|{finding['message']}"


def _load() -> dict:
    if not BASELINE.exists():
        raise SystemExit(
            "ruff-baseline.json is missing; generate it with "
            "python scripts/check_ruff_baseline.py --update"
        )
    return json.loads(BASELINE.read_text(encoding="utf-8"))


def _write(findings: Counter[str], version: str) -> None:
    payload = {
        "ruff_version": version,
        "comment": (
            "Pre-existing Ruff findings accepted at baseline. New occurrences "
            "fail CI. Regenerate with --update after intentionally fixing a "
            "legacy finding."
        ),
        "findings": dict(sorted(findings.items())),
    }
    BASELINE.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--update",
        action="store_true",
        help="rewrite the baseline from the current Ruff output",
    )
    args = parser.parse_args()

    version = _ruff_version()
    findings = _run_ruff()
    actual = Counter(_key(finding) for finding in findings)

    if args.update:
        _write(actual, version)
        print(
            f"Recorded {sum(actual.values())} findings "
            f"({len(actual)} unique) with Ruff {version}."
        )
        return 0

    baseline = _load()
    expected = Counter(baseline.get("findings", {}))
    recorded_version = str(baseline.get("ruff_version", "unknown"))
    if recorded_version != version:
        print(
            f"warning: baseline was generated with Ruff {recorded_version}, "
            f"running {version}",
            file=sys.stderr,
        )

    new = actual - expected
    resolved = expected - actual

    if new:
        print(f"New Ruff findings ({sum(new.values())}):", file=sys.stderr)
        for key, count in sorted(new.items()):
            path, code, message = key.split("|", 2)
            print(f"  {path}: {code} {message} (x{count})", file=sys.stderr)
        print(
            "Fix the new findings, or update the baseline only if the change "
            "is intentional.",
            file=sys.stderr,
        )
        return 1

    if resolved:
        print(
            f"{sum(resolved.values())} baseline findings no longer occur. "
            "Run with --update to tighten the baseline."
        )
    print(
        f"Ruff baseline OK: {sum(actual.values())} pre-existing findings, "
        f"0 new."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
