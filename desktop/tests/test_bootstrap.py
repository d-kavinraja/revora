"""Bootstrap reproducibility: the pin is the single source of truth and the
scripts are syntactically valid."""
from __future__ import annotations

import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

DESKTOP_DIR = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = DESKTOP_DIR / "scripts"
REVISION_FILE = DESKTOP_DIR / "config" / "pake-revision.txt"
PIN_KEYS = {
    "repository",
    "revision",
    "pake_cli_version",
    "rust_toolchain",
    "pnpm_version",
    "node_min_version",
}


def revision_values() -> dict[str, str]:
    values = {}
    for line in REVISION_FILE.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip()
    return values


def test_revision_file_has_every_pin():
    values = revision_values()
    assert PIN_KEYS <= set(values), f"missing pins: {PIN_KEYS - set(values)}"
    assert re.fullmatch(r"[0-9a-f]{40}", values["revision"]), values["revision"]
    assert values["repository"] == "https://github.com/tw93/Pake.git"
    assert re.fullmatch(r"\d+\.\d+\.\d+", values["pake_cli_version"])
    assert re.fullmatch(r"\d+\.\d+\.\d+", values["rust_toolchain"])
    assert re.fullmatch(r"\d+\.\d+\.\d+", values["pnpm_version"])
    assert re.fullmatch(r"\d+\.\d+\.\d+", values["node_min_version"])


@pytest.mark.parametrize("filename", ["bootstrap-pake.sh", "bootstrap-pake.ps1", "build-windows.ps1", "build-macos.sh", "build-linux.sh"])
def test_scripts_read_the_pin_instead_of_hardcoding_it(filename):
    text = (SCRIPTS_DIR / filename).read_text(encoding="utf-8")
    assert "pake-revision.txt" in text
    assert not re.search(r"\b[0-9a-f]{40}\b", text, re.IGNORECASE), f"{filename} hardcodes a commit SHA"


def test_bootstrap_never_clobbers_a_dirty_checkout():
    shell = (SCRIPTS_DIR / "bootstrap-pake.sh").read_text(encoding="utf-8")
    powershell = (SCRIPTS_DIR / "bootstrap-pake.ps1").read_text(encoding="utf-8")
    for text in (shell, powershell):
        assert "status --porcelain" in text
        assert "refusing to move" in text


def test_shell_scripts_pass_bash_syntax_check():
    bash = find_usable_bash()
    if not bash:
        pytest.skip("no usable bash on this host")
    for script in sorted(SCRIPTS_DIR.glob("*.sh")):
        result = subprocess.run([bash, "-n", str(script)], text=True, capture_output=True, check=False)
        assert result.returncode == 0, f"{script.name}: {result.stderr}"


def find_usable_bash():
    candidates = [shutil.which("bash")]
    if sys.platform == "win32":
        candidates += [
            r"C:\Program Files\Git\bin\bash.exe",
            r"C:\Program Files\Git\usr\bin\bash.exe",
        ]
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            probe = subprocess.run([candidate, "-c", "true"], capture_output=True, check=False)
            if probe.returncode == 0:
                return candidate
    return None


def test_powershell_scripts_parse():
    powershell = shutil.which("powershell") or shutil.which("pwsh")
    if not powershell:
        pytest.skip("PowerShell is not available on this host")
    for script in sorted(SCRIPTS_DIR.glob("*.ps1")):
        command = (
            "$errors = $null; "
            f"[System.Management.Automation.Language.Parser]::ParseFile('{script}', [ref]$null, [ref]$errors) | Out-Null; "
            "if ($errors) { $errors | ForEach-Object { Write-Error $_ }; exit 1 }"
        )
        result = subprocess.run([powershell, "-NoProfile", "-Command", command], text=True, capture_output=True, check=False)
        assert result.returncode == 0, f"{script.name}: {result.stderr}"
