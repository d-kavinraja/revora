"""The terminal migration prompt in run.sh: explanation, masking, abort paths.

`storage_handle_required_migration` is the function that decides whether the
app may start. It is exercised here against the *real* text extracted from
`run.sh` (no copy-paste), with the interactive `read` shadowed so the prompt can
be driven deterministically:

* an empty answer aborts with instructions instead of hanging or starting;
* a non-PostgreSQL answer is rejected without touching the network;
* a valid answer reaches the migration runner exactly once;
* the URL is never echoed to the terminal.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
RUN_SH = REPO_ROOT / "run.sh"

bash = shutil.which("bash")
# The prompt logic is plain bash (no process groups, no `ps -o`), so it runs
# under Git Bash on Windows too — only a bash binary is required.
posix_only = pytest.mark.skipif(
    bash is None,
    reason="bash is required to execute the run.sh prompt",
)

STUBS = r'''
have() { command -v "$1" >/dev/null 2>&1; }
ESC=$'\033'; RESET=''
COLOR_MODE=none
paint() { printf '%s' "${3:-}"; }
paint_ex() { local a b c d e t; a=$1;b=$2;c=$3;d=$4;e=$5;t=$6; printf '%s' "$t"; }
bold() { printf '%s' "$1"; }
dim() { printf '%s' "$1"; }
plain() { printf '%s\n' "$1"; }
hint() { printf '      %s\n' "$1"; }
badge() { printf '   [%s] %s\n' "$1" "$2"; }
usage() { :; }
find() { command find "$@" 2>/dev/null; }
'''


def extract_block() -> str:
    """The storage-migration helpers, verbatim from run.sh."""
    script = RUN_SH.read_text(encoding="utf-8")
    start = script.index("# Storage migration (terminal flow)")
    end = script.index("step_storage() {")
    return script[start:end]


def run_harness(tmp_path: Path, stdin_lines: str, *, allow_input: int = 1) -> tuple[int, str]:
    helpers = extract_block()
    harness = tmp_path / "harness.sh"
    harness.write_text(
        "#!/usr/bin/env bash\n"
        "set -uo pipefail\n"
        + STUBS
        + helpers
        + f'''
BACKEND="$PWD"
CHECK_ONLY=0
ALLOW_INPUT={allow_input}
STORAGE_URL_FILE=""
MIGRATION_CALLS=0
LAST_URL=""
storage_run_migration() {{
  MIGRATION_CALLS=$((MIGRATION_CALLS + 1))
  LAST_URL="$1"
  case "$1" in
    *fail*) printf '   [ERR ] simulated failure\\n'; return 1 ;;
    *)      printf '   [ OK ] simulated success\\n'; return 0 ;;
  esac
}}

# Drive the prompt: each call consumes the next scripted line from a file, so
# URLs containing ':' are not mangled by a separator.
SCRIPTED_LINES=0
read() {{
  local target="${{@: -1}}" line
  SCRIPTED_LINES=$((SCRIPTED_LINES + 1))
  line="$(sed -n "${{SCRIPTED_LINES}}p" "$SCRIPTED_FILE")"
  if [ -z "$line" ]; then return 1; fi
  if [ "$line" = "<EOF>" ]; then return 1; fi
  printf -v "$target" '%s' "$line"
  return 0
}}

storage_handle_required_migration "${{TMPDIR:-/tmp}}" "db.internal/revora"
rc=$?
printf 'RESULT calls=%s rc=%s url_seen=%s\\n' "$MIGRATION_CALLS" "$rc" "$([ -n "${{LAST_URL}}" ] && echo 1 || echo 0)"
exit 0
''',
        encoding="utf-8",
    )
    os.chmod(harness, 0o755)
    scripted = tmp_path / "scripted.txt"
    newline = chr(10)
    scripted.write_text(
        newline.join(stdin_lines.split("|")) + newline, encoding="utf-8"
    )
    result = subprocess.run(
        [bash, str(harness)],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
        env={
            **os.environ,
            "SCRIPTED_FILE": str(scripted),
            "TMPDIR": str(tmp_path),
            "PATH": os.environ.get("PATH", ""),
        },
    )
    assert result.returncode == 0, result.stderr
    return result.stdout


@posix_only
def test_explanation_is_plain_and_actionable(tmp_path):
    out = run_harness(tmp_path, "<EOF>")
    assert "will not start" in out
    assert "READ-ONLY" in out
    assert "backup" in out
    assert "Previously used: db.internal/revora" in out


@posix_only
def test_empty_answer_aborts_with_instructions(tmp_path):
    out = run_harness(tmp_path, "")
    assert "rc=1" in out
    assert "calls=0" in out
    assert "Storage migration is required" in out
    assert "REVORA_STORAGE_URL" in out


@posix_only
def test_invalid_scheme_is_rejected_without_migrating(tmp_path):
    out = run_harness(tmp_path, "mysql://u:p@h/db")
    assert "does not look like a PostgreSQL URL" in out
    assert "calls=0" in out


@posix_only
def test_valid_url_reaches_the_runner_once(tmp_path):
    out = run_harness(tmp_path, "postgresql://alice:s3cr3t@h:5432/db")
    assert "calls=1" in out
    assert "rc=0" in out
    assert "url_seen=1" in out
    # The runner receives the URL, but the prompt never prints it.
    assert "s3cr3t" not in out
    assert "alice" not in out


@posix_only
def test_failure_retries_then_gives_up(tmp_path):
    out = run_harness(tmp_path, "postgresql://u:p@h/db-fail")
    assert "calls=1" in out
    assert "rc=1" in out


@posix_only
def test_non_interactive_mode_never_prompts(tmp_path):
    out = run_harness(tmp_path, "postgresql://alice:s3cr3t@h/db:", allow_input=0)
    assert "calls=0" in out
    assert "rc=1" in out
    assert "Not a terminal" in out


@posix_only
def test_credentials_never_appear_in_the_instructions(tmp_path):
    out = run_harness(tmp_path, "")
    assert not re.search(r"postgresql://[^ \n]*:[^ \n]*@", out.replace("postgresql://...", ""))
