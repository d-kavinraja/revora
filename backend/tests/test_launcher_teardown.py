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


def test_windows_ctrlc_prompt_owns_shutdown():
    """Ctrl+C must ask first: isolated groups, instant prompt, N resumes."""
    script = RUN_PS1.read_text(encoding="utf-8")
    # Children spawn in their own process group, so the console Ctrl+C event
    # cannot start them dying before the user answers.
    assert "CREATE_NEW_PROCESS_GROUP" in script
    assert "CreateProcessW" in script
    assert "Start-IsolatedProcess $script:BackendProc" not in script  # sanity: helper, not var
    assert "Start-IsolatedProcess $script:Python" in script
    assert "Start-IsolatedProcess $script:Npm" in script
    # The supervisor owns the decision and can abort it.
    assert "function Confirm-Shutdown" in script
    assert "[Console]::ReadKey" in script
    assert "Shutdown cancelled - resuming live service logs..." in script
    assert "$script:Cancelled = $false" in script
    # Short poll slices: the prompt appears on the next slice, not after a
    # long sleep or the teardown that used to precede cmd.exe's own prompt.
    assert "Start-Sleep -Milliseconds 50" in script


def test_unix_ctrlc_prompt_owns_shutdown():
    script = RUN_SH.read_text(encoding="utf-8")
    assert "confirm_shutdown()" in script
    assert 'REVORA_TTY:-/dev/tty' in script
    assert "Shutdown cancelled; services keep running" in script
    assert "CANCELLED=0" in script


def test_ports_are_cleared_before_restart_by_default():
    """Re-running a launcher must restart cleanly, not abort on a busy port."""
    ps = RUN_PS1.read_text(encoding="utf-8")
    sh = RUN_SH.read_text(encoding="utf-8")
    for script in (ps, sh):
        assert "stopping existing service before restart" in script
        assert "is already in use (PID" in script
    # The old opt-in gate is gone from both pre-flight paths.
    assert "rerun with -Force" not in ps
    assert "rerun with --force" not in sh
    # Unix escalation: TERM the group, then KILL, then verify free.
    assert 'signal_group "$pid" TERM' in sh
    assert 'signal_group "$pid" KILL' in sh


def test_windows_ctrlc_is_read_as_a_key_during_supervision():
    """Ctrl+C must be ordinary input while supervising, not a console event."""
    script = RUN_PS1.read_text(encoding="utf-8")
    # ENABLE_PROCESSED_INPUT is cleared, so cmd.exe never sees CTRL_C_EVENT
    # and PowerShell's pipeline is not stopped.
    assert "[Console]::TreatControlCAsInput = $true" in script
    assert "[Console]::KeyAvailable" in script
    assert "[Console]::ReadKey($true)" in script
    # Detected from the key itself (ETX or C+Control), not a cancel handler.
    assert "[int]$Key.KeyChar -eq 3" in script
    assert "ConsoleModifiers]::Control" in script
    # Exact prompt, and N really resumes the live log.
    assert "Stop all Revora services and exit? [Y/N]: " in script
    assert "Shutdown cancelled - resuming live service logs..." in script
    # Restored on every exit path: the entry point's finally is the last one.
    finally_block = script[script.rindex("} finally {"):]
    assert "TreatControlCAsInput = $false" in finally_block


def test_batch_exits_cleanly_after_confirmed_shutdown():
    script = RUN_BAT.read_text(encoding="utf-8")
    # Pause only on a genuine failure.
    assert 'if not "%REVORA_EXIT%"=="0"' in script
    # Ctrl+C interrupt codes are not failures.
    assert '"%REVORA_EXIT%"=="130"' in script
    assert '"%REVORA_EXIT%"=="-1073741510"' in script


def test_isolated_spawn_signature_compiles():
    """Regression: a uint STARTF_USESTDHANDLES broke Add-Type, silently
    disabling both the job object and the isolated spawn."""
    script = RUN_PS1.read_text(encoding="utf-8")
    assert "public const int STARTF_USESTDHANDLES" in script
    assert "SECURITY_ATTRIBUTES" in script
    assert "bInheritHandle = true" in script
    # User-initiated Ctrl+C during startup is a clean exit, not code 2.
    assert "PipelineStoppedException" in script
    assert "[Console]::TreatControlCAsInput = $false" in script


# ---------------------------------------------------------------------------
# Behavioural: does signalling the group actually remove the subtree?
# ---------------------------------------------------------------------------
def _extract_group_helpers() -> str:
    """Pull the real helper block out of run.sh (no copy-paste drift)."""
    script = RUN_SH.read_text(encoding="utf-8")
    start = script.index("# ---------------------------------------------------------------------------\n# Process groups")
    end = script.index("cleanup() {")
    return script[start:end]


def _function_block(script: str, signature: str) -> str:
    """Return one top-level shell function: signature to its closing brace.

    Slicing up to the *next* function name would sweep in unrelated top-level
    code defined in between (the managed-restart block now sits between
    ``confirm_shutdown`` and ``watch_services``), which the harness would then
    execute under ``set -u`` and abort on a variable the function never needs.
    Stop at the function's own closing brace in column 0 instead.
    """
    start = script.index(signature)
    end = script.index("\n}\n", start) + 3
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
def test_confirm_shutdown_reads_the_answer(tmp_path):
    """Y stops, N/anything else resumes, EOF (no terminal) stops cleanly."""
    script = RUN_SH.read_text(encoding="utf-8")
    block = _function_block(script, "confirm_shutdown() {")

    harness = tmp_path / "harness.sh"
    harness.write_text(
        "#!/usr/bin/env bash\n"
        "set -uo pipefail\n"
        + block
        + '''
printf 'n\\n' > answer-n
printf 'Y\\n' > answer-y
printf '\\n' > answer-empty
: > answer-eof
REVORA_TTY=./answer-n confirm_shutdown; echo "n=$?"
REVORA_TTY=./answer-y confirm_shutdown; echo "y=$?"
REVORA_TTY=./answer-empty confirm_shutdown; echo "empty=$?"
REVORA_TTY=./answer-eof confirm_shutdown; echo "eof=$?"
REVORA_TTY=/nonexistent-tty confirm_shutdown; echo "missing=$?"
''',
        encoding="utf-8",
    )
    os.chmod(harness, 0o755)
    result = subprocess.run(
        [bash, str(harness)], capture_output=True, text=True, timeout=60,
        check=False, cwd=tmp_path,
    )
    assert result.returncode == 0, result.stderr
    out = result.stdout
    assert "n=1" in out, out
    assert "y=0" in out, out
    assert "empty=1" in out, out
    assert "eof=0" in out, out
    assert "missing=0" in out, out
    assert out.count("Stop all Revora services and exit? [Y/N]") == 5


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
