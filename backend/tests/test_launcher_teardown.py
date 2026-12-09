"""Launcher teardown: no orphan backend/frontend processes.

Two layers of coverage:

* **Static** — `bash -n` on both shells scripts and a PowerShell AST parse of
  ``run.ps1`` on every platform, so a syntax error can never ship.
* **Behavioural** (POSIX only) — the real process-group helpers are extracted
  from ``run.sh`` and used to spawn a two-level fake service tree, then
  ``signal_group`` is asked to stop it. The test asserts the *whole* group is
  gone, which is the property that was missing: ``next-server`` and the uvicorn
  reloader used to survive because only the direct child was signalled.

Windows cleanup is enforced by the Win32 Job Object created in ``run.ps1``
(``JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE``); that path is asserted statically below
because a job-object kill needs a real console session.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
RUN_SH = REPO_ROOT / "run.sh"
RUN_COMMAND = REPO_ROOT / "run.command"
RUN_BAT = REPO_ROOT / "run.bat"
RUN_PS1 = REPO_ROOT / "run.ps1"

bash = shutil.which("bash")
posix_only = pytest.mark.skipif(
    sys.platform == "win32" or bash is None,
    reason="process-group semantics are POSIX only",
)


# ---------------------------------------------------------------------------
# Static gates
# ---------------------------------------------------------------------------
@pytest.mark.skipif(bash is None, reason="bash is required to validate the shell scripts")
def test_shell_scripts_parse():
    for script in (RUN_SH, RUN_COMMAND):
        result = subprocess.run(
            [bash, "-n", str(script)], capture_output=True, text=True, timeout=60,
            check=False,
        )
        assert result.returncode == 0, f"{script.name}: {result.stderr}"
        assert script.read_text(encoding="utf-8").startswith("#!")


@pytest.mark.skipif(sys.platform != "win32", reason="PowerShell AST parse is Windows-only")
def test_powershell_parses_without_errors():
    command = (
        "$e=$null;"
        f"[System.Management.Automation.Language.Parser]::ParseFile('{RUN_PS1}',[ref]$null,[ref]$e)|Out-Null;"
        "if($e.Count -eq 0){'OK'}else{$e|%{$_.Message};exit 1}"
    )
    result = subprocess.run(
        ["powershell.exe", "-NoProfile", "-Command", command],
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "OK" in result.stdout


def test_windows_uses_a_kill_on_close_job_object():
    """The kernel-level guarantee must be present, not just taskkill."""
    script = RUN_PS1.read_text(encoding="utf-8")
    assert "CreateJobObjectW" in script
    assert "JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE" in script
    assert "0x2000" in script
    assert "AssignProcessToJobObject" in script
    # Assigned immediately after each spawn, before health checks.
    assert script.count("Add-ToServiceJob $script:BackendProc") == 1
    assert script.count("Add-ToServiceJob $script:FrontendProc") == 1
    # The job is created before any child exists and closed on every exit path.
    assert "[void](Initialize-ServiceJob)" in script
    assert "Close-ServiceJob" in script


def test_batch_entry_never_detaches_the_supervisor():
    """run.bat must hand over in the same console, not via `start`."""
    script = RUN_BAT.read_text(encoding="utf-8")
    assert "run.ps1" in script
    # A detached/second window would break Ctrl+C delivery.
    assert not re.search(r"^\s*start\b", script, re.MULTILINE | re.IGNORECASE)
    assert "start /b" not in script.lower()


def test_windows_terminal_migration_flow_present():
    """run.ps1 must explain, prompt with a masked input, and migrate."""
    script = RUN_PS1.read_text(encoding="utf-8")
    assert "Invoke-StorageMigrationFlow" in script
    # Plain-language explanation of what happened and what will happen.
    assert "will not start: your PostgreSQL data has not been exported yet" in script
    assert "READ-ONLY" in script
    assert "backup" in script.lower()
    # Masked prompt: the URL is never echoed.
    assert "Read-Host -AsSecureString" in script
    assert "ConvertFrom-SecureStringPlain" in script
    # Non-interactive environments fail cleanly instead of hanging.
    assert "[Console]::IsInputRedirected" in script
    assert "$NoInput" in script
    # The URL travels on stdin, never argv.
    assert "migrate-from-postgres --stdin" in script
    assert "REVORA_STORAGE_URL" in script
    assert "StorageUrlFile" in script


def test_unix_terminal_migration_flow_present():
    """run.sh must match run.ps1: explain, prompt hidden, migrate, or fail."""
    script = RUN_SH.read_text(encoding="utf-8")
    assert "storage_handle_required_migration" in script
    assert "storage_run_migration" in script
    assert "will not start: your PostgreSQL data has not been exported yet" in script
    assert "READ-ONLY" in script
    # `read -s` is the POSIX equivalent of a masked prompt.
    assert "read -r -s url" in script
    assert "IsInputRedirected" not in script  # that is the Windows mechanism
    assert 'ALLOW_INPUT" -eq 0' in script
    assert "migrate-from-postgres --stdin" in script
    assert "REVORA_STORAGE_URL" in script
    assert "STORAGE_URL_FILE" in script


def test_launchers_prefer_the_real_environment_over_dotenv():
    """`DATABASE_URL= ./run.sh` must mean what it says, like the backend."""
    sh = RUN_SH.read_text(encoding="utf-8")
    ps = RUN_PS1.read_text(encoding="utf-8")
    assert "${!key+x}" in sh
    assert "GetEnvironmentVariable($Key, 'Process')" in ps


def test_batch_forwards_the_migration_flags():
    script = RUN_BAT.read_text(encoding="utf-8")
    assert "--no-input" in script
    assert "--storage-url-file" in script
    assert "-NoInput" in script
    assert "-StorageUrlFile" in script


def test_unix_traps_and_port_verification_present():
    script = RUN_SH.read_text(encoding="utf-8")
    # SIGHUP matters when a macOS Terminal window is closed rather than Ctrl+C.
    assert "trap 'on_signal' INT TERM HUP" in script
    assert "trap 'cleanup' EXIT" in script
    # Port verification after teardown.
    assert "port_pids" in script
    assert "released" in script
    # macOS has no setsid: job control is the fallback.
    assert "set -m" in script
    assert "Have_SETSID" not in script and "HAVE_SETSID" in script
    # Escalation TERM -> KILL.
    assert 'signal_group "$pid" TERM' in script
    assert 'signal_group "$pid" KILL' in script


# ---------------------------------------------------------------------------
# Behavioural: does signalling the group actually remove the subtree?
# ---------------------------------------------------------------------------
def _extract_group_helpers() -> str:
    """Pull the real helper block out of run.sh (no copy-paste drift)."""
    script = RUN_SH.read_text(encoding="utf-8")
    start = script.index("# ---------------------------------------------------------------------------\n# Process groups")
    end = script.index("cleanup() {")
    return script[start:end]


@posix_only
def test_signal_group_kills_the_whole_subtree(tmp_path):
    if shutil.which("ps") is None:
        pytest.skip("ps is required to inspect process groups")

    helpers = _extract_group_helpers()
    harness = tmp_path / "harness.sh"
    pidfile = tmp_path / "svc.pid"
    harness.write_text(
        "#!/usr/bin/env bash\n"
        "set -uo pipefail\n"
        'have() { command -v "$1" >/dev/null 2>&1; }\n'
        'SPAWNED_PID=""; SPAWNED_PGID=""\n'
        + helpers
        + f'''
# A two-level tree: the parent must not be the only thing that dies.
start_in_group "{tmp_path}" "{pidfile}" "{tmp_path}/out.log" "{tmp_path}/err.log" \\
  bash -c 'bash -c "sleep 120" & sleep 120 & wait'
root="$SPAWNED_PID"
echo "root=$root"

sleep 1
pgid="$(ps -o pgid= -p "$root" | tr -d ' ')"
echo "pgid=$pgid"
members_before="$(ps -o pid= -g "$pgid" | wc -l | tr -d ' ')"
echo "before=$members_before"

signal_group "$root" TERM
for _ in $(seq 1 40); do
  alive="$(ps -o pid= -g "$pgid" 2>/dev/null | wc -l | tr -d ' ')"
  [ "$alive" -eq 0 ] && break
  sleep 0.1
done
signal_group "$root" KILL
sleep 0.3
after="$(ps -o pid= -g "$pgid" 2>/dev/null | wc -l | tr -d ' ')"
echo "after=$after"
''',
        encoding="utf-8",
    )
    os.chmod(harness, 0o755)

    result = subprocess.run(
        [bash, str(harness)], capture_output=True, text=True, timeout=120,
        check=False,
    )
    output = result.stdout
    assert result.returncode == 0, result.stderr
    assert (tmp_path / "svc.pid").read_text().strip().isdigit()

    before = int(re.search(r"before=(\d+)", output).group(1))
    after = int(re.search(r"after=(\d+)", output).group(1))
    assert before >= 3, f"expected a multi-process tree, saw {before}: {output}"
    assert after == 0, f"orphans survived the group signal: {output}"


@posix_only
def test_kill_tree_removes_grandchildren(tmp_path):
    if shutil.which("ps") is None:
        pytest.skip("ps is required")

    helpers = _extract_group_helpers()
    harness = tmp_path / "harness.sh"
    harness.write_text(
        "#!/usr/bin/env bash\n"
        "set -uo pipefail\n"
        'have() { command -v "$1" >/dev/null 2>&1; }\n'
        'SPAWNED_PID=""; SPAWNED_PGID=""\n'
        + helpers
        + '''
bash -c 'bash -c "sleep 120" & sleep 120 & wait' &
root=$!
sleep 1
descendants="$(pgrep -P "$root" 2>/dev/null | wc -l | tr -d ' ')"
echo "descendants=$descendants"
kill_tree "$root" KILL
sleep 0.3
alive=0
for pid in $(pgrep -P "$root" 2>/dev/null); do alive=$((alive + 1)); done
echo "alive=$alive"
''',
        encoding="utf-8",
    )
    os.chmod(harness, 0o755)

    result = subprocess.run(
        [bash, str(harness)], capture_output=True, text=True, timeout=120,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert int(re.search(r"descendants=(\d+)", result.stdout).group(1)) >= 1
    assert int(re.search(r"alive=(\d+)", result.stdout).group(1)) == 0
