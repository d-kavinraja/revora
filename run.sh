#!/usr/bin/env bash
# ---------------------------------------------------------------------------
#  Revora - Linux / macOS one-command launcher
#
#  Starts the local stack (preflight, storage, migrations, backend API,
#  Next.js UI) with live step-by-step output, and tears every child process
#  down on Ctrl+C / terminal close so no port is left locked.
#
#  Usage: ./run.sh [--no-browser] [--check] [--reload] [--force] [--no-anim] [--help]
# ---------------------------------------------------------------------------
set -euo pipefail

REPO_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
BACKEND="$REPO_ROOT/backend"
FRONTEND="$REPO_ROOT/frontend"
TOTAL_STEPS=6

BACKEND_PORT="${REVORA_BACKEND_PORT:-8000}"
FRONTEND_PORT="${REVORA_FRONTEND_PORT:-3000}"
BIND_HOST="${REVORA_BIND_HOST:-0.0.0.0}"

LOG_DIR="${REVORA_LOG_DIR:-$HOME/.revora/logs}"
BACKEND_PID=""
FRONTEND_PID=""
STARTED_ANY=0
# A migration prompt may only be shown when a human can answer it.
ALLOW_INPUT=1
if [[ ! -t 0 ]]; then ALLOW_INPUT=0; fi
STORAGE_URL_FILE=''
# Backend recorded in storage_state.json before this run ('' / json / postgres).
PREVIOUS_BACKEND=''
STARTED_BACKEND=0
STARTED_FRONTEND=0
CANCELLED=0
CHILD_PIDS=()

# Animate only on an interactive, colour-capable terminal.
ANIM=1
if [[ ! -t 1 || -n "${NO_COLOR:-}" ]]; then
  ANIM=0
fi

# ---------------------------------------------------------------------------
# Console capability + colour tiers
#
# truecolor -> 256 (blue ramp 21/27/33/39/45) -> 16 (bright blue/cyan).
# The 16-colour tier exists because legacy Windows console hosts clamp
# 38;5;N (N > 15) to N % 16, which turned this banner red.
# ---------------------------------------------------------------------------
USE_COLOR=1
if [[ -n "${NO_COLOR:-}" || ! -t 1 || "${TERM:-dumb}" == "dumb" ]]; then
  USE_COLOR=0
fi

ESC=$'\033'
RESET="${ESC}[0m"

COLOR_MODE='none'
if [[ "$USE_COLOR" -eq 1 ]]; then
  case "${REVORA_COLOR_MODE:-}" in
    truecolor|24bit) COLOR_MODE='truecolor' ;;
    256)             COLOR_MODE='256' ;;
    16|basic)        COLOR_MODE='16' ;;
    none|off)        COLOR_MODE='none' ;;
    *)
      case "${COLORTERM:-}" in
        truecolor|24bit) COLOR_MODE='truecolor' ;;
        *)
          case "${TERM:-}" in
            *256color*) COLOR_MODE='256' ;;
            *)          COLOR_MODE='16' ;;
          esac
          ;;
      esac
      ;;
  esac
fi

# Strict SGR: ESC + "38;2;R;G;Bm" (or the 256 / 16 fallback), then reset.
fg() { # fg <r> <g> <b> <idx256> <ansi16>
  case "$COLOR_MODE" in
    truecolor) printf '%s[38;2;%s;%s;%sm' "$ESC" "$1" "$2" "$3" ;;
    256)       printf '%s[38;5;%sm' "$ESC" "$4" ;;
    16)        printf '%s[%sm' "$ESC" "$5" ;;
    *)         : ;;
  esac
}

paint_ex() { # paint_ex <r> <g> <b> <idx256> <ansi16> <text>
  if [[ "$COLOR_MODE" == 'none' ]]; then printf '%s' "$6"; return 0; fi
  printf '%s%s%s' "$(fg "$1" "$2" "$3" "$4" "$5")" "$6" "$RESET"
}

paint() { # paint <r> <g> <b> <text>  (auto 256 index, bright-blue 16 fallback)
  local r="$1" g="$2" b="$3"
  local idx=$(( 16 + 36 * ((r * 5 + 127) / 255) + 6 * ((g * 5 + 127) / 255) + ((b * 5 + 127) / 255) ))
  if (( r == g && g == b )); then
    if (( r < 8 )); then idx=16; elif (( r > 248 )); then idx=231; else idx=$(( 16 + (r - 8) / 10 )); fi
  fi
  paint_ex "$r" "$g" "$b" "$idx" 94 "$4"
}

bold() {
  if [[ "$COLOR_MODE" != 'none' ]]; then printf '%s[1m%s%s' "$ESC" "$1" "$RESET"; else printf '%s' "$1"; fi
}

dim() {
  if [[ "$COLOR_MODE" != 'none' ]]; then printf '%s[2m%s%s' "$ESC" "$1" "$RESET"; else printf '%s' "$1"; fi
}

badge() { # badge <OK|INFO|WARN|ERR> <text>
  local kind="$1" text="$2" label r g b
  case "$kind" in
    OK)   label=' OK '; r=52;  g=211; b=153 ;;
    WARN) label='WARN'; r=251; g=191; b=36  ;;
    ERR)  label='ERR '; r=251; g=113; b=133 ;;
    *)    label='INFO'; r=56;  g=189; b=248 ;;
  esac
  printf '   %s %s\n' "$(paint "$r" "$g" "$b" "[$label]")" "$text"
}

step_header() { # step_header <n> <title>
  local n="$1" title="$2"
  printf '\n   %s\n' "$(bold "$(paint 96 165 250 "▌ [$n/$TOTAL_STEPS]  $title")")"
}

hint() { printf '      %s\n' "$(paint 100 116 139 "$1")"; }
plain() { printf '%s\n' "$1"; }

# Echoes one child-process output line without any secret-shaped content. A
# crashed helper can print a pydantic ``input_value=`` dump or an env-style
# assignment (the historical 'supersecret_change_me_in_production_12345'
# standalone line came from exactly that path). Key NAMES in prose ('JWT
# SECRET_KEY is missing') do not match: only KEY= and 'KEY': shapes, and any
# user:password@ DSN, are hidden.
safe_line() { # safe_line <line>
  case "$1" in
    *input_value=*|*SECRET_KEY=*|*SECRET_KEY:\ *|*ENCRYPTION_KEY=*|*ENCRYPTION_KEY:\ *|*GITHUB_CLIENT_SECRET=*|*GITHUB_WEBHOOK_SECRET=*|*OPENAI_API_KEY=*|*GEMINI_API_KEY=*|*://*:*@*)
      printf '      <configuration values hidden>\n' ;;
    *) printf '      %s\n' "$1" ;;
  esac
}

# ---------------------------------------------------------------------------
# Revora blue banner (deep royal -> electric -> sky) + ~0.7s reveal animation
# ---------------------------------------------------------------------------
BANNER_SRC=(
  '######  ######  ##   ##   ####   ######    ##  '
  '##   ## ##      ##   ##  ##  ##  ##   ##  #### '
  '######  #####   ##   ##  ##  ##  ######  ##  ##'
  '##   ## ##       ## ##   ##  ##  ##   ## ######'
  '##   ## ######    ###     ####   ##   ## ##  ##'
)
# rgb per row, xterm index per row (21/27/33/39/45), 16-colour code per row
BANNER_RGB=("29;78;216" "37;99;235" "59;130;246" "96;165;250" "56;189;248")
BANNER_IDX=(21 27 33 39 45)
BANNER_ANSI=(94 94 94 96 96)
GLOW_RGB=("147;197;253" "224;242;254")
GLOW_IDX=(153 195)
GLOW_ANSI=(96 97)

BANNER_W=0
for _row in "${BANNER_SRC[@]}"; do
  (( ${#_row} > BANNER_W )) && BANNER_W=${#_row}
done
BANNER_ROWS=()
for _row in "${BANNER_SRC[@]}"; do
  printf -v _pad '%-*s' "$BANNER_W" "$_row"
  BANNER_ROWS+=("$_pad")
done

banner_segment() { # banner_segment <row> <bucket> <text>
  local row="$1" bucket="$2" text="$3" r g b idx ansi
  [[ -z "$text" ]] && return 0
  if (( bucket >= 100 )); then
    local gidx=$(( bucket - 100 ))
    IFS=';' read -r r g b <<< "${GLOW_RGB[$gidx]}"
    paint_ex "$r" "$g" "$b" "${GLOW_IDX[$gidx]}" "${GLOW_ANSI[$gidx]}" "$text"
    return 0
  fi
  IFS=';' read -r r g b <<< "${BANNER_RGB[$row]}"
  paint_ex "$r" "$g" "$b" "${BANNER_IDX[$row]}" "${BANNER_ANSI[$row]}" "$text"
}

banner_frame() { # banner_frame <reveal> <shimmer | -1>
  local reveal="$1" shimmer="$2" row visible
  local line piece first_end band_start band_end band_from band_to half cold_end
  for row in 0 1 2 3 4; do
    visible=$reveal
    (( visible > BANNER_W )) && visible=$BANNER_W
    (( visible < 0 )) && visible=0

    band_start=-1
    band_end=-1
    if (( shimmer >= 0 )); then
      band_start=$(( shimmer + row * 4 ))
      band_end=$(( band_start + 4 ))
    fi

    line="   "
    first_end=$visible
    if (( band_start >= 0 && band_start < first_end )); then first_end=$band_start; fi
    if (( first_end > 0 )); then
      piece="${BANNER_ROWS[$row]:0:first_end}"
      piece="${piece//#/█}"
      line+="$(banner_segment "$row" "$row" "$piece")"
    fi

    if (( band_start >= 0 )); then
      band_from=$band_start
      (( band_from < 0 )) && band_from=0
      band_to=$band_end
      (( band_to > visible )) && band_to=$visible
      if (( band_to > band_from )); then
        half=$(( (band_to - band_from) / 2 ))
        cold_end=$(( band_to - half ))
        (( cold_end < band_from )) && cold_end=$band_from
        if (( cold_end > band_from )); then
          piece="${BANNER_ROWS[$row]:band_from:cold_end-band_from}"
          piece="${piece//#/█}"
          line+="$(banner_segment "$row" 100 "$piece")"
        fi
        if (( band_to > cold_end )); then
          piece="${BANNER_ROWS[$row]:cold_end:band_to-cold_end}"
          piece="${piece//#/█}"
          line+="$(banner_segment "$row" 101 "$piece")"
        fi
      fi
      if (( band_end > 0 && band_end < visible )); then
        piece="${BANNER_ROWS[$row]:band_end:visible-band_end}"
        piece="${piece//#/█}"
        line+="$(banner_segment "$row" "$row" "$piece")"
      fi
    elif (( visible > first_end )); then
      piece="${BANNER_ROWS[$row]:first_end:visible-first_end}"
      piece="${piece//#/█}"
      line+="$(banner_segment "$row" "$row" "$piece")"
    fi

    if (( visible < BANNER_W )); then
      line+="$(printf '%*s' "$(( BANNER_W - visible ))" '')"
    fi
    printf '%s
' "$line"
  done
}
banner_animate_ok() {
  [[ "$ANIM" -eq 1 ]] || return 1
  [[ "$COLOR_MODE" != 'none' ]] || return 1
  [[ -t 1 ]] || return 1
  return 0
}

banner() {
  local hair frame reveal shimmer span
  hair="$(printf '─%.0s' $(seq 1 62))"

  printf '\n'
  if banner_animate_ok; then
    printf '%s[?25l' "$ESC"          # hide cursor for a flicker-free redraw
    frame=1
    while (( frame <= 6 )); do        # phase 1: left-to-right reveal (~300ms)
      reveal=$(( BANNER_W * frame / 6 ))
      (( frame > 1 )) && printf '%s[5A' "$ESC"
      banner_frame "$reveal" -1
      sleep 0.05
      frame=$(( frame + 1 ))
    done
    span=$(( BANNER_W + 16 ))
    frame=1
    while (( frame <= 8 )); do        # phase 2: electric-blue shimmer (~400ms)
      shimmer=$(( -8 + span * frame / 8 ))
      printf '%s[5A' "$ESC"
      banner_frame "$BANNER_W" "$shimmer"
      sleep 0.05
      frame=$(( frame + 1 ))
    done
    printf '%s[5A' "$ESC"             # settle on the final gradient
    banner_frame "$BANNER_W" -1
    printf '%s[?25h' "$ESC"           # restore cursor
  else
    banner_frame "$BANNER_W" -1
  fi
  printf '\n'
  printf '   %s\n' "$(paint_ex 147 197 253 153 96 'OpenSource AI Code Review & Repository Intelligence')"
  printf '   %s\n\n' "$(paint_ex 37 99 235 27 94 "$hair")"
}

# ---------------------------------------------------------------------------
# Small utilities (BSD + GNU compatible)
# ---------------------------------------------------------------------------
have() { command -v "$1" >/dev/null 2>&1; }

stamp() { date +%H:%M:%S; }

elapsed() { # elapsed <start_epoch>
  local now start
  now="$(date +%s)"
  start="$1"
  printf '%ss' "$((now - start))"
}

# Listening PIDs for a TCP port. lsof ships with macOS; Linux usually has ss
# (or netstat); every branch avoids GNU-only flags so nothing breaks on BSD.
port_pids() {
  local port="$1"
  if have lsof; then
    lsof -nP -iTCP:"$port" -sTCP:LISTEN -t 2>/dev/null | sort -u
    return 0
  fi
  if have ss; then
    ss -ltnp 2>/dev/null | awk -v p=":$port" '$4 ~ p' | sed -n 's/.*pid=\([0-9][0-9]*\).*/\1/p' | sort -u
    return 0
  fi
  if have netstat; then
    netstat -ltnp 2>/dev/null | awk -v p=":$port" '$4 ~ p' | sed -n 's/.* \([0-9][0-9]*\)\/.*/\1/p' | sort -u
    return 0
  fi
  return 0
}

http_ok() { # http_ok <url>
  local url="$1"
  if have curl; then
    curl -fsS --max-time 2 -o /dev/null "$url" >/dev/null 2>&1
    return $?
  fi
  python_ok "$url"
}

python_ok() { # fallback probe without curl (uses the project venv or system python)
  local url="$1" py="${PYTHON:-}"
  if [[ -z "$py" ]]; then
    if have python3; then py=python3; elif have python; then py=python; else return 1; fi
  fi
  "$py" - "$url" <<'PYEOF' >/dev/null 2>&1
import sys, urllib.request
try:
    with urllib.request.urlopen(sys.argv[1], timeout=2) as r:
        sys.exit(0 if 200 <= r.status < 400 else 1)
except Exception:
    sys.exit(1)
PYEOF
}

open_browser() {
  local url="$1"
  if [[ "$(uname -s)" == "Darwin" ]]; then
    open "$url" >/dev/null 2>&1 || true
  elif have xdg-open; then
    xdg-open "$url" >/dev/null 2>&1 || true
  fi
}

show_log_tail() { # show_log_tail <path> <lines>
  local path="$1" lines="$2"
  [[ -f "$path" ]] || return 0
  printf '\n'
  tail -n "$lines" "$path" 2>/dev/null | while IFS= read -r line; do
    printf '      %s\n' "$(paint 100 116 139 "$line")"
  done || true
}

# Reads one key from backend/.env. The value is only compared, never printed.
env_setting() {
  local key="$1" file="$BACKEND/.env" value=""
  # A variable that is set in the environment wins over backend/.env, exactly
  # like the backend's own settings loader. Otherwise `DATABASE_URL= ./run.sh`
  # would still report PostgreSQL while the app ran on JSON.
  if [[ ${!key+x} ]]; then
    printf '%s' "${!key}"
    return 0
  fi
  [[ -f "$file" ]] || { printf ''; return 0; }
  value="$(grep -E "^[[:space:]]*${key}[[:space:]]*=" "$file" 2>/dev/null | head -n 1 | cut -d= -f2- || true)"
  value="${value#\"}"; value="${value%\"}"
  value="${value#\'}"; value="${value%\'}"
  printf '%s' "$(printf '%s' "$value" | sed -e 's/^[[:space:]]*//' -e 's/[[:space:]]*$//')"
}

# Drops every key named in backend/.env from this shell's environment
# (launcher-owned control variables are kept). Values exported into the
# launcher's shell would otherwise shadow the file in the backend child —
# pydantic gives the process environment precedence over the dotenv file —
# including after an Admin Portal save + managed restart, which would
# silently resurrect the old value. With the file keys scrubbed, the
# backend reads backend/.env exactly as the portal wrote it. Key names
# only; values are never printed.
scrub_backend_env_keys() {
  local file="$BACKEND/.env" line key
  [[ -f "$file" ]] || return 0
  while IFS='=' read -r key _ || [[ -n "${key:-}" ]]; do
    # Trim leading/trailing whitespace, then an optional `export ` prefix.
    key="${key#"${key%%[![:space:]]*}"}"
    key="${key%"${key##*[![:space:]]}"}"
    key="${key#export }"
    [[ "$key" =~ ^[A-Za-z_][A-Za-z0-9_]*$ ]] || continue
    case "$key" in
      REVORA_CONTROL_DIR|REVORA_CONTAINER|REVORA_BACKEND_PORT|REVORA_FRONTEND_PORT|REVORA_BIND_HOST|REVORA_LOG_DIR) continue ;;
    esac
    unset "$key"
  done < "$file"
}

# The launcher must never advertise a subsystem it no longer starts.
legacy_hits() {
  local roots=("$BACKEND/app" "$FRONTEND/src") root
  for root in "${roots[@]}"; do
    [[ -d "$root" ]] || continue
    grep -rIl -E 'whisper[-_ ]?tunnel|REVORA_SPEECH|speech_(client|admission|settings)|model[-_]lab' \
      "$root" --include='*.py' --include='*.ts' --include='*.tsx' 2>/dev/null || true
  done
}

# ---------------------------------------------------------------------------
# [1/6] Environment & runtimes
# ---------------------------------------------------------------------------
resolve_venv_python() {
  if [[ -x "$BACKEND/venv/bin/python" ]]; then printf '%s' "$BACKEND/venv/bin/python"; return 0; fi
  if [[ -x "$BACKEND/venv/Scripts/python.exe" ]]; then printf '%s' "$BACKEND/venv/Scripts/python.exe"; return 0; fi
  printf ''
}

init_venv() {
  local bootstrap=""
  if have python3; then bootstrap="python3"; elif have python; then bootstrap="python"; fi
  if [[ -z "$bootstrap" ]]; then
    badge ERR 'Python 3.11+ was not found on PATH.'
    hint 'Install Python 3.11+ (macOS: brew install python@3.12), then rerun.'
    return 1
  fi
  badge INFO "backend/venv is missing; creating it with $bootstrap"
  if ! "$bootstrap" -m venv "$BACKEND/venv"; then
    badge ERR 'Could not create backend/venv.'
    return 1
  fi
  local py
  py="$(resolve_venv_python)"
  [[ -n "$py" ]] || { badge ERR 'backend/venv was created but its interpreter is missing.'; return 1; }
  if [[ -f "$BACKEND/requirements.txt" ]]; then
    badge INFO 'Installing backend dependencies (pip install -r requirements.txt)'
    if ! "$py" -m pip install --disable-pip-version-check -q -r "$BACKEND/requirements.txt"; then
      badge ERR 'Installing backend dependencies failed.'
      return 1
    fi
    badge OK 'Backend dependencies installed'
  fi
  return 0
}

# Creates backend/.env and frontend/.env.local from their templates, generates
# the mandatory internal keys on a genuinely fresh install, opens terminal-only
# recovery when a key is missing on an existing install, and appends template
# variables a newer release added. Idempotent: an existing value is never
# overwritten and a key is never regenerated. Secret values are never printed by
# the script or here.
env_bootstrap() {
  local script_path="$BACKEND/scripts/bootstrap_env.py"
  if [[ ! -f "$script_path" ]]; then
    badge WARN 'backend/scripts/bootstrap_env.py is missing; skipping config bootstrap.'
    return 0
  fi

  local output code
  output="$("$PYTHON" "$script_path" --json 2>&1)"
  code=$?
  local payload
  payload="$(printf '%s\n' "$output" | grep -E '^\{' | tail -n 1)"

  # Same contract as run.ps1: a structured "recovery_required" list, never a
  # match on human-readable text. Recovery runs only in an interactive terminal.
  if [[ $code -eq 2 && -n "$payload" && "$ALLOW_INPUT" -eq 1 && "$CHECK_ONLY" -eq 0 ]]; then
    if printf '%s' "$payload" | "$PYTHON" -c '
import json, sys
try:
    report = json.load(sys.stdin)
except Exception:
    raise SystemExit(1)
raise SystemExit(0 if report.get("recovery_required") else 1)
'; then
      badge WARN 'Revora needs the original security keys before it can start.'
      badge INFO 'Existing installation detected.'
      badge INFO 'Revora will not generate replacement keys automatically.'
      printf '%s' "$payload" | "$PYTHON" -c '
import json, sys
report = json.load(sys.stdin)
WHY = {
    "SECRET_KEY": (
        "SECRET_KEY:\n"
        "  - Required by the current Settings configuration.\n"
        "  - Reserved in this release; no runtime consumer was found.\n"
        "  - Restore the original value, or explicitly approve the documented replacement policy."
    ),
    "JWT_SECRET_KEY": (
        "JWT_SECRET_KEY:\n"
        "  - Used to sign user authentication tokens.\n"
        "  - Replacing it invalidates existing user sessions.\n"
        "  - Restore the original value if possible."
    ),
    "ENCRYPTION_KEY": (
        "ENCRYPTION_KEY:\n"
        "  - Decrypts existing encrypted provider credentials and repository paths.\n"
        "  - The original key must be recovered; it is never generated automatically here."
    ),
}
for key in report.get("recovery_required") or []:
    print(WHY.get(key, key))
'
      plain '   You will be asked only for the keys listed above. Input is hidden; Enter aborts safely.'
      hint 'Recovery is terminal-only. No key is replaced without explicit approval.'
      "$PYTHON" "$script_path" --repair || true
      output="$("$PYTHON" "$script_path" --json 2>&1)"
      code=$?
      payload="$(printf '%s\n' "$output" | grep -E '^\{' | tail -n 1)"
    fi
  fi

  if [[ $code -eq 2 ]]; then
    badge ERR 'The Revora configuration files could not be prepared.'
    if [[ -n "$payload" && "$ALLOW_INPUT" -eq 0 ]]; then
      plain '      Re-run ./run.sh in a terminal to recover missing keys interactively.'
    fi
    if [[ -n "$payload" ]]; then
      printf '%s' "$payload" | "$PYTHON" -c '
import json, sys
try:
    report = json.load(sys.stdin)
except Exception:
    raise SystemExit(0)
for side in ("backend", "frontend"):
    for problem in (report.get(side) or {}).get("problems") or []:
        print("      ! " + str(problem))
'
    fi
    hint 'Fix backend/.env, then rerun. Existing keys are never replaced automatically.'
    hint 'Startup stops here: storage and migration steps are skipped until the configuration is fixed.'
    return 1
  fi
  if [[ $code -ne 0 || -z "$payload" ]]; then
    badge ERR 'backend/scripts/bootstrap_env.py failed.'
    printf '%s\n' "$output" | while IFS= read -r line; do safe_line "$line"; done
    return 1
  fi

  local summary
  summary="$(printf '%s' "$payload" | "$PYTHON" -c '
import json, sys
report = json.load(sys.stdin)
for label, side in (("backend/.env", report.get("backend") or {}), ("frontend/.env.local", report.get("frontend") or {})):
    notes = []
    if side.get("created"):
        notes.append("created")
    if side.get("generated_keys"):
        notes.append("generated " + ", ".join(side["generated_keys"]))
    if side.get("restored_keys"):
        notes.append("restored " + ", ".join(side["restored_keys"]))
    if side.get("confirmed_keys"):
        notes.append("replaced after confirmation " + ", ".join(side["confirmed_keys"]))
    if side.get("added_keys"):
        notes.append("added " + ", ".join(side["added_keys"]))
    print(label + ": " + ("; ".join(notes) if notes else "up to date"))
')"
  printf '%s\n' "$summary" | while IFS= read -r line; do
    [[ -n "$line" ]] && badge OK "$line"
  done
  return 0
}

step_environment() {
  step_header 1 'Environment & Runtimes'
  local started os_name
  started="$(date +%s)"
  os_name="$(uname -s)"

  case "$os_name" in
    Darwin) badge OK 'Operating system: macOS' ;;
    Linux)  badge OK 'Operating system: Linux' ;;
    *)      badge OK "Operating system: $os_name" ;;
  esac
  badge INFO "Repository: $REPO_ROOT"

  PYTHON="$(resolve_venv_python)"
  if [[ -z "$PYTHON" ]]; then
    init_venv || return 1
    PYTHON="$(resolve_venv_python)"
  fi
  [[ -n "$PYTHON" ]] || { badge ERR 'backend/venv/bin/python is missing.'; return 1; }

  local py_version py_major py_minor
  py_version="$("$PYTHON" --version 2>&1 | awk '{print $2}')"
  py_major="${py_version%%.*}"
  py_minor="$(printf '%s' "$py_version" | cut -d. -f2)"
  if [[ "${py_major:-0}" -gt 3 || ( "${py_major:-0}" -eq 3 && "${py_minor:-0}" -ge 11 ) ]]; then
    badge OK "Python $py_version (backend/venv)"
  else
    badge WARN "Python $py_version is below the supported 3.11+ baseline."
  fi

  if ! have node; then
    badge ERR 'Node.js was not found on PATH.'
    hint 'Install Node.js 22 LTS (macOS: brew install node@22), then rerun.'
    return 1
  fi
  local node_version node_major
  node_version="$(node --version 2>/dev/null | tr -d 'v')"
  node_major="${node_version%%.*}"
  if [[ "${node_major:-0}" -ge 22 ]]; then
    badge OK "Node v$node_version"
  elif [[ "${node_major:-0}" -ge 18 ]]; then
    badge WARN "Node v$node_version works, but Node 22 LTS is recommended."
  else
    badge ERR "Node v$node_version is too old (Next.js needs 18.18+)."
    return 1
  fi

  env_bootstrap || return 1

  if ! have npm; then
    badge ERR 'npm was not found on PATH.'
    return 1
  fi

  if [[ -d "$FRONTEND/node_modules" ]]; then
    badge OK 'frontend node_modules present'
  else
    badge INFO 'frontend/node_modules is missing; installing (npm install)'
    if ! ( cd "$FRONTEND" && npm install --no-audit --no-fund ); then
      badge ERR 'npm install failed.'
      return 1
    fi
    badge OK 'Frontend dependencies installed'
  fi

  badge INFO "Preflight finished in $(elapsed "$started")"
  return 0
}

# ---------------------------------------------------------------------------
# [2/6] Local workspace & storage
# ---------------------------------------------------------------------------
# ---------------------------------------------------------------------------
# Storage migration (terminal flow)
#
# A machine that used PostgreSQL and then lost DATABASE_URL must not boot onto
# empty JSON storage: every repository, review and analysis run would look
# deleted. The backend refuses to serve data in that state, and this is where
# the user fixes it - in the terminal, before any server starts, instead of
# being redirected to a browser they may not want to open.
#
# The connection URL is read with `read -s` (never echoed) and passed to the
# migration CLI over stdin, so it never appears in argv, in a log, or in
# storage_state.json / migration_checkpoint.json.
# ---------------------------------------------------------------------------
storage_explain_migration() {
  local target="$1"
  plain ''
  printf '   %s\n' "$(paint_ex 251 191 36 220 93 'Revora will not start: your PostgreSQL data has not been exported yet')"
  plain ''
  plain '   This machine was running on PostgreSQL, and DATABASE_URL is now empty.'
  plain '   Local storage does not hold a copy of that data, so starting now would'
  plain '   look like every repository, review and analysis run had been deleted.'
  plain ''
  if [[ -n "$target" ]]; then
    printf '   Previously used: %s\n' "$(bold "$target")"
    plain ''
  fi
  plain '   Why is this required?'
  plain '     Revora must connect to your PREVIOUS PostgreSQL database once, to'
  plain '     copy your existing data into local storage:'
  plain '       - administrator and user accounts'
  plain '       - repositories and reviews'
  plain '       - analysis history'
  plain '       - chat data and platform settings'
  plain ''
  plain '   What the migration does:'
  plain '     - connects to that database READ-ONLY (nothing is edited or deleted)'
  plain '     - verifies the source schema and the encryption key before copying'
  plain '     - writes a timestamped backup of your local data first'
  plain '     - can be interrupted and resumed where it stopped'
  plain ''
}

storage_migration_instructions() {
  local target="$1"
  local dir="$2"
  plain ''
  badge ERR 'Storage migration is required but no URL was supplied'
  plain ''
  plain '   Run one of these, then start Revora again:'
  plain ''
  printf '     %s\n' "$(bold './run.sh')                        # interactive prompt"
  printf '     %s\n' "$(bold "REVORA_STORAGE_URL='postgresql+asyncpg://...' ./run.sh")"
  printf '     %s\n' "$(bold './run.sh --storage-url-file ~/.revora/pg.url')"
  printf '     %s\n' "$(bold 'python -m app.storage.cli migrate-from-postgres --stdin')"
  plain ''
  if [[ -n "$target" ]]; then
    printf '   Previous database: %s\n' "$target"
  fi
  if [[ -d "$dir/backups" ]] && [[ -n "$(find "$dir/backups" -mindepth 1 -maxdepth 1 -type d 2>/dev/null)" ]]; then
    plain '   Existing local data is already backed up under backups/.'
  fi
  plain ''
}

# Reads the URL without echoing it, then runs the CLI with streamed progress.
storage_run_migration() {
  local url="$1"
  local line status=0 total=''
  local tmp
  tmp="$(mktemp "${TMPDIR:-/tmp}/revora-migrate.XXXXXX")" || tmp=''
  local cli=( "$PYTHON" -m app.storage.cli migrate-from-postgres --stdin )

  badge INFO 'Exporting PostgreSQL into local storage'
  hint 'read-only source - the database itself is never modified'

  # The URL is fed on stdin (herestring), so it never reaches argv or a log.
  # tee keeps the raw output for the summary while the loop renders it live.
  if [[ -n "$tmp" ]]; then
    ( cd "$BACKEND" && PYTHONPATH="$BACKEND" "${cli[@]}" <<< "$url" ) 2>&1 \
      | tee "$tmp" \
      | while IFS= read -r line; do
          case "$line" in
            SUMMARY*) : ;;
            '')       : ;;
            *)        safe_line "$line" ;;
          esac
        done
    status=${PIPESTATUS[0]}
    total="$(sed -n 's/^SUMMARY .*"total":[[:space:]]*\([0-9]*\).*/\1/p' "$tmp" | tail -1)"
    rm -f "$tmp"
  else
    ( cd "$BACKEND" && PYTHONPATH="$BACKEND" "${cli[@]}" <<< "$url" ) 2>&1 \
      | while IFS= read -r line; do
          case "$line" in
            SUMMARY*|'') : ;;
            *)            safe_line "$line" ;;
          esac
        done
    status=${PIPESTATUS[0]}
  fi

  if [[ "$status" -ne 0 ]]; then
    badge ERR "Migration failed (exit $status). PostgreSQL and your local backup are unchanged."
    hint 'The failed stage is named above. No storage switch happened; retrying is safe.'
    hint 'The migration resumes from its checkpoint when one exists. Fix the cause above, then rerun ./run.sh.'
    return 1
  fi

  if [[ -n "$total" ]]; then
    badge OK "Migration complete: $total record(s) exported to local storage"
  else
    badge OK 'Migration complete: local storage is now authoritative'
  fi
  hint 'Backup of your previous local data: backups/'
  return 0
}

# Returns 0 when the app may start, 1 when it must not.
storage_handle_required_migration() {
  local dir="$1" target="$2"

  storage_explain_migration "$target"

  # --check must never start a migration or block on input.
  if [[ "$CHECK_ONLY" -eq 1 ]]; then
    badge WARN 'Preflight only (--check): the migration was not run.'
    storage_migration_instructions "$target" "$dir"
    return 1
  fi

  # Automation / CI: no terminal to prompt in.
  if [[ "$ALLOW_INPUT" -eq 0 ]]; then
    if [[ -n "${REVORA_STORAGE_URL:-}" ]]; then
      storage_run_migration "$REVORA_STORAGE_URL" || return 1
      return 0
    fi
    badge WARN 'Not a terminal: cannot prompt for the connection URL.'
    storage_migration_instructions "$target" "$dir"
    return 1
  fi

  # A file readable only by this user: an explicit flag beats the environment.
  if [[ -n "${STORAGE_URL_FILE:-}" ]]; then
    if [[ ! -r "$STORAGE_URL_FILE" ]]; then
      badge ERR "Cannot read $STORAGE_URL_FILE"
      storage_migration_instructions "$target" "$dir"
      return 1
    fi
    storage_run_migration "$(tr -d '\r\n' < "$STORAGE_URL_FILE")" || return 1
    return 0
  fi

  # Automation path: the URL is already in the environment.
  if [[ -n "${REVORA_STORAGE_URL:-}" ]]; then
    storage_run_migration "$REVORA_STORAGE_URL" || return 1
    return 0
  fi

  local url='' attempts=0
  while :; do
    plain ''
    plain '   What do you need to enter?'
    plain '     The PostgreSQL connection URL that your PREVIOUS Revora installation'
    plain '     used. This is the OLD database URL, not a new database URL.'
    plain '     Example format (illustrative only):'
    plain '       postgresql+asyncpg://USERNAME:PASSWORD@HOST:5432/DATABASE_NAME'
    plain '     Where to find it:'
    plain '       - a backup of your previous backend/.env'
    plain '       - your deployment environment configuration'
    plain '       - your previous PostgreSQL deployment settings'
    plain '     Important:'
    plain '       - input is hidden while typing; the URL is never echoed or logged'
    plain '       - the source database is opened read-only during the migration'
    plain '       - do not paste the URL into chat or ordinary terminal logs'
    plain '       - press Enter on its own to cancel safely'
    plain ''
    printf '   %s ' "$(paint 96 165 250 'Previous PostgreSQL URL: >')"
    if ! IFS= read -r -s url; then
      printf '\n'
      badge WARN 'No input received.'
      storage_migration_instructions "$target" "$dir"
      return 1
    fi
    printf '\n'

    case "${url,,}" in
      ''|q|quit|abort|exit)
        plain ''
        badge WARN 'PostgreSQL migration cancelled by user.'
        badge INFO 'No database migration was performed.'
        badge INFO 'Your previous PostgreSQL database remains untouched.'
        badge INFO 'Existing backups have been preserved.'
        storage_migration_instructions "$target" "$dir"
        return 1
        ;;
    esac

    if storage_run_migration "$url"; then
      return 0
    fi

    attempts=$((attempts + 1))
    url=''
    if [[ "$attempts" -ge 3 ]]; then
      storage_migration_instructions "$target" "$dir"
      return 1
    fi
    printf '   %s ' "$(paint 148 163 184 'Try another URL, or press Enter to abort >')"
    local again=''
    IFS= read -r again || true
    [[ -z "$again" ]] && { storage_migration_instructions "$target" "$dir"; return 1; }
  done
}

step_storage() {
  step_header 2 'Local Workspace & Storage'

  local dir="${REVORA_LOCAL_DATA_DIR:-$HOME/.revora/local-workspace}"
  if [[ ! -d "$dir" ]]; then
    mkdir -p "$dir"
    badge OK "Created local workspace: $dir"
  else
    badge OK "Local workspace: $dir"
  fi
  LOCAL_WORKSPACE="$dir"

  # storage_state.json is written by the backend and is the single source of
  # truth for "which backend is authoritative", so the launcher and the app can
  # never disagree about a pending migration. Only the two non-secret fields are
  # read; the file never contains a connection string.
  local previous_backend='' last_transition='' hint_host='' hint_db=''
  local state_file="$dir/storage_state.json"
  if [[ -f "$state_file" ]]; then
    previous_backend="$(sed -n 's/.*"active_backend"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' "$state_file" | head -1)"
    last_transition="$(sed -n 's/.*"last_transition"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' "$state_file" | head -1)"
    # Host and database only: storage_state.json never holds a credential.
    hint_host="$(sed -n 's/.*"host"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' "$state_file" | head -1)"
    hint_db="$(sed -n 's/.*"database"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' "$state_file" | head -1)"
    if [[ -n "$hint_host" && -n "$hint_db" ]]; then
      hint_db="/$hint_db"
    fi
  fi

  local database_url
  database_url="$(env_setting DATABASE_URL)"
  if [[ -z "$database_url" ]]; then
    if [[ "$previous_backend" = "postgres" ]]; then
      # Blocking, terminal-side migration: nothing starts until this is resolved.
      storage_handle_required_migration "$dir" "${hint_host}${hint_db}" || return 1
      badge OK 'Storage mode: Local JSON (exported from PostgreSQL)'
      previous_backend='json'
    else
      badge INFO 'Storage mode: Zero-Config Local Filesystem + Embedded SQLite'
      hint 'Set DATABASE_URL in backend/.env to use PostgreSQL instead.'
    fi
  else
    # The URL may embed a password: report the mode, never the value.
    badge INFO 'Storage mode: PostgreSQL (DATABASE_URL configured)'
    if [[ "$previous_backend" = "json" ]]; then
      hint 'Local JSON records will be upgraded into PostgreSQL on startup.'
    fi
  fi

  local count=0 f
  for f in repositories.json providers_and_keys.json usage_events.json            users.json github_repositories.json reviews.json settings.json; do
    [[ -e "$dir/$f" ]] && count=$((count + 1))
  done
  if [[ "$count" -gt 0 ]]; then
    badge OK "Local state found ($count store file(s))"
  else
    badge INFO 'No local state yet; it is created on first use.'
  fi
  [[ -n "$last_transition" ]] && badge INFO "Last storage transition: $last_transition"

  if [[ -d "$dir/backups" ]]; then
    local backups
    backups="$(find "$dir/backups" -mindepth 1 -maxdepth 1 -type d 2>/dev/null | wc -l | tr -d ' ')"
    [[ "${backups:-0}" -gt 0 ]] && badge OK "Pre-migration backups kept: $backups"
  fi
  PREVIOUS_BACKEND="$previous_backend"
  return 0
}

# ---------------------------------------------------------------------------
# [3/6] Migrations
# ---------------------------------------------------------------------------
step_migrations() {
  step_header 3 'Database Migrations'

  # An empty DATABASE_URL is local-first mode: the backend runs the embedded
  # SQLite workspace database and creates/verifies its schema itself at startup
  # (Base.metadata.create_all). Alembic is the external-database path only --
  # the historical migration chain is not batch-mode safe on SQLite -- so
  # running it here would fail a fresh local install while changing nothing the
  # application relies on.
  local database_url
  database_url="$(env_setting DATABASE_URL)"
  case "${database_url,,}" in
    '')
      badge OK 'Local SQLite workspace: schema is created by the backend on startup'
      return 0
      ;;
  esac

  badge INFO 'Applying migrations (alembic upgrade head)'
  local out status
  set +e
  out="$(cd "$BACKEND" && PYTHONPATH="$BACKEND" "$PYTHON" -m alembic upgrade head 2>&1)"
  status=$?
  set -e
  if [[ "$status" -ne 0 ]]; then
    badge ERR "alembic upgrade head failed (exit code $status)."
    printf '%s\n' "$out" | tail -n 20 | while IFS= read -r line; do printf '      %s\n' "$line"; done
    hint 'Fix the migration error above, then rerun.'
    return 1
  fi

  local head
  head="$(cd "$BACKEND" && PYTHONPATH="$BACKEND" "$PYTHON" -m alembic current 2>/dev/null \
    | grep -E '\(head\)' | head -n 1 | awk '{print $1}' || true)"
  if [[ -n "$head" ]]; then
    badge OK "Schema at head: $head"
  else
    badge OK 'Migrations applied; no pending revision'
  fi

  # Local data -> PostgreSQL. Adding DATABASE_URL after using local storage must
  # not start an empty PostgreSQL installation: copy and verify the complete
  # local database before the backend opens it. The URL is already in
  # DATABASE_URL; it is never passed on a command line.
  if [[ -n "$database_url" && "$PREVIOUS_BACKEND" != "postgres" \
        && -f "$LOCAL_WORKSPACE/revora.db" ]]; then
    if [[ "$CHECK_ONLY" -eq 1 ]]; then
      badge INFO 'Local data would be copied into PostgreSQL on a real run.'
      return 0
    fi
    badge INFO 'Local data found: copying it into PostgreSQL before startup'
    hint 'existing PostgreSQL rows are never overwritten; a conflict stops the copy'
    local copy status
    set +e
    copy="$(cd "$BACKEND" && PYTHONPATH="$BACKEND" "$PYTHON" -m app.storage.cli migrate-to-postgres 2>&1)"
    status=$?
    set -e
    if [[ -n "$copy" ]]; then
      printf '%s\n' "$copy" | while IFS= read -r line; do printf '      %s\n' "$line"; done
    fi
    if [[ "$status" -ne 0 ]]; then
      badge ERR "Copying local data into PostgreSQL failed (exit $status)."
      hint 'Nothing was switched. Fix the problem, or use local storage by clearing DATABASE_URL.'
      return 1
    fi
    badge OK 'Local data is in PostgreSQL and verified'
  fi
  return 0
}

# ---------------------------------------------------------------------------
# [4/6] Background workers & subsystems
# ---------------------------------------------------------------------------
step_subsystems() {
  step_header 4 'Background Workers & Subsystems'

  local name
  for name in \
    'Local Analysis Job Runner' \
    'Local Telemetry & Usage Recorder' \
    'Provider & kLLM Registry Seeder' \
    'GitHub Session Guard'
  do
    badge OK "Starting: $name"
  done
  hint 'These run inside the backend process; the streamed log below is the source of truth.'

  local hits
  hits="$(legacy_hits)"
  if [[ -z "$hits" ]]; then
    badge OK 'No legacy whisper-tunnel / speech / model-lab sources present'
  else
    local count
    count="$(printf '%s\n' "$hits" | wc -l | tr -d ' ')"
    badge WARN "$count file(s) still mention a retired subsystem:"
    printf '%s\n' "$hits" | head -n 5 | while IFS= read -r line; do hint "${line#"$REPO_ROOT"/}"; done
  fi
  return 0
}

# ---------------------------------------------------------------------------
# Port ownership
# ---------------------------------------------------------------------------
ensure_port_available() { # ensure_port_available <port> <name>
  local port="$1" name="$2" pids
  pids="$(port_pids "$port" | tr '\n' ' ' | sed -e 's/[[:space:]]*$//')"
  [[ -z "$pids" ]] && return 0

  # A port left occupied by a previous Revora run must never block a fresh
  # start: TERM the occupant's whole group, escalate to KILL if it lingers,
  # and only proceed once the port is verified free. (--force is retained
  # for compatibility; clearing is the default.)
  badge INFO "Port $port is already in use (PID $pids); stopping existing service before restart..."
  local pid waited
  for pid in $pids; do
    signal_group "$pid" TERM
  done
  waited=0
  while [[ "$waited" -lt 20 ]] && [[ -n "$(port_pids "$port")" ]]; do
    sleep 0.3
    waited=$((waited + 1))
  done
  if [[ -n "$(port_pids "$port")" ]]; then
    for pid in $(port_pids "$port"); do
      signal_group "$pid" KILL
    done
    waited=0
    while [[ "$waited" -lt 20 ]] && [[ -n "$(port_pids "$port")" ]]; do
      sleep 0.3
      waited=$((waited + 1))
    done
  fi
  if [[ -z "$(port_pids "$port")" ]]; then
    badge OK "Port $port released"
    return 0
  fi
  badge ERR "Port $port is still busy after stopping the owner."
  return 1
}

# ---------------------------------------------------------------------------
# Readiness polling
# ---------------------------------------------------------------------------
wait_endpoint() { # wait_endpoint <label> <timeout_s> <pid> <url...>
  local label="$1" timeout="$2" pid="$3"
  shift 3
  local urls=("$@")
  local started now deadline next_report url
  started="$(date +%s)"
  deadline=$((started + timeout))
  next_report=$((started + 4))

  while [[ "$(date +%s)" -lt "$deadline" ]]; do
    [[ "$CANCELLED" -eq 1 ]] && return 1
    if [[ -n "$pid" ]] && ! kill -0 "$pid" 2>/dev/null; then
      badge ERR "$label exited before it became ready."
      return 1
    fi
    for url in "${urls[@]}"; do
      if http_ok "$url"; then
        badge OK "$label ready at $url ($(elapsed "$started"))"
        return 0
      fi
    done
    now="$(date +%s)"
    if [[ "$now" -ge "$next_report" ]]; then
      printf '      %s\n' "$(paint 100 116 139 "... still waiting for $label ($(elapsed "$started"))")"
      next_report=$((now + 4))
    fi
    sleep 0.6
  done

  badge ERR "$label did not become ready within ${timeout}s."
  return 1
}

# ---------------------------------------------------------------------------
# [5/6] Backend
# ---------------------------------------------------------------------------
# Truncate a service log, tolerating a previous run briefly holding it.
# Retries, then warns and appends instead of aborting startup.
clear_service_log() { # clear_service_log <path> <name>
  local path="$1" name="$2" attempt=0
  while [[ "$attempt" -lt 20 ]]; do
    if { : > "$path"; } 2>/dev/null; then
      return 0
    fi
    sleep 0.25
    attempt=$((attempt + 1))
  done
  badge WARN "$name log could not be truncated; appending to $path"
}

step_backend() {
  step_header 5 "Backend API Server (Port $BACKEND_PORT)"
  ensure_port_available "$BACKEND_PORT" 'backend' || return 1

  mkdir -p "$LOG_DIR"
  BACKEND_OUT="$LOG_DIR/backend.out.log"
  BACKEND_ERR="$LOG_DIR/backend.err.log"
  clear_service_log "$BACKEND_OUT" 'Backend'
  clear_service_log "$BACKEND_ERR" 'Backend'

  local args=( -m uvicorn app.main:app --host "$BIND_HOST" --port "$BACKEND_PORT" )
  local shown="uvicorn app.main:app --host $BIND_HOST --port $BACKEND_PORT"
  if [[ "$RELOAD" -eq 1 ]]; then
    args+=( --reload )
    shown="$shown --reload"
  fi
  badge INFO "$shown"

  # The backend must read backend/.env (the file the Admin Portal edits),
  # not stale values exported into this shell. See scrub_backend_env_keys.
  scrub_backend_env_keys

  # Its own process group (setsid on Linux, job control on macOS) so one TERM
  # reaches uvicorn, its reloader and any worker it forked.
  start_in_group "$BACKEND" "$LOG_DIR/backend.pid" "$BACKEND_OUT" "$BACKEND_ERR" \
    env "PYTHONPATH=$BACKEND" "$PYTHON" "${args[@]}"
  BACKEND_PID="${SPAWNED_PID:-}"
  if [[ -z "$BACKEND_PID" ]]; then
    badge ERR 'Could not start the backend process.'
    return 1
  fi
  CHILD_PIDS+=( "$BACKEND_PID" )
  STARTED_BACKEND=1
  badge INFO "Backend process started (PID $BACKEND_PID)"

  # /readyz also proves the database is reachable; /livez covers the window
  # where the process is up but storage is still settling.
  if ! wait_endpoint 'Backend API' 120 "$BACKEND_PID" \
      "http://127.0.0.1:$BACKEND_PORT/readyz" \
      "http://127.0.0.1:$BACKEND_PORT/livez"; then
    hint "Backend log: $BACKEND_OUT"
    show_log_tail "$BACKEND_ERR" 12
    show_log_tail "$BACKEND_OUT" 12
    return 1
  fi
  return 0
}

# ---------------------------------------------------------------------------
# [6/6] Frontend
# ---------------------------------------------------------------------------
step_frontend() {
  step_header 6 "Frontend Web UI (Port $FRONTEND_PORT)"
  ensure_port_available "$FRONTEND_PORT" 'frontend' || return 1

  mkdir -p "$LOG_DIR"
  FRONTEND_OUT="$LOG_DIR/frontend.out.log"
  FRONTEND_ERR="$LOG_DIR/frontend.err.log"
  clear_service_log "$FRONTEND_OUT" 'Frontend'
  clear_service_log "$FRONTEND_ERR" 'Frontend'

  # A quiet, deterministic port: without --port Next.js silently moves to 3001.
  export NEXT_TELEMETRY_DISABLED=1
  badge INFO "next dev --port $FRONTEND_PORT"

  start_in_group "$FRONTEND" "$LOG_DIR/frontend.pid" "$FRONTEND_OUT" "$FRONTEND_ERR" \
    npm run dev -- --port "$FRONTEND_PORT"
  FRONTEND_PID="${SPAWNED_PID:-}"
  if [[ -z "$FRONTEND_PID" ]]; then
    badge ERR 'Could not start the frontend process.'
    return 1
  fi
  CHILD_PIDS+=( "$FRONTEND_PID" )
  STARTED_FRONTEND=1
  badge INFO "Frontend process started (PID $FRONTEND_PID)"

  if ! wait_endpoint 'Web UI' 180 "$FRONTEND_PID" "http://127.0.0.1:$FRONTEND_PORT/"; then
    hint "Frontend log: $FRONTEND_OUT"
    show_log_tail "$FRONTEND_ERR" 12
    show_log_tail "$FRONTEND_OUT" 12
    return 1
  fi
  return 0
}

# ---------------------------------------------------------------------------
# Ready summary
# ---------------------------------------------------------------------------
ready_box() {
  local hair web docs
  hair="$(printf '─%.0s' $(seq 1 58))"
  web="http://localhost:$FRONTEND_PORT"
  docs="http://localhost:$BACKEND_PORT/docs"

  printf '\n'
  printf '   %s\n' "$(paint 99 102 241 "$hair")"
  printf '   %s\n' "$(bold "$(paint 52 211 153 'REVORA IS READY')")"
  printf '   %s\n\n' "$(paint 99 102 241 "$hair")"
  printf '   %s %s\n' "$(paint 100 116 139 'Web UI            ')" "$(paint 56 189 248 "$web")"
  printf '   %s %s\n' "$(paint 100 116 139 'API docs          ')" "$(paint 56 189 248 "$docs")"
  printf '   %s %s\n' "$(paint 100 116 139 'Local workspace   ')" "$LOCAL_WORKSPACE"
  printf '   %s %s\n' "$(paint 100 116 139 'Service logs      ')" "$LOG_DIR"
  printf '\n'
  printf '   %s\n\n' "$(paint 148 163 184 'Press Ctrl+C to stop all Revora services (you will be asked to confirm).')"
}

usage() {
  banner
  cat <<'USAGEEOF'
  Usage: ./run.sh [--no-browser] [--check] [--reload] [--force] [--no-anim] [--help]

    --no-browser   Do not open the web UI once it is ready
    --check        Steps 1-3 (preflight + migrations) only, then exit
    --reload       Start Uvicorn with --reload
    --force        Ports 8000/3000 are always cleared before restart (kept for compatibility)
    --no-anim      Skip the logo animation
    --no-input     Never prompt (fails with instructions if a migration is due)
    --storage-url-file PATH
                   Read the previous PostgreSQL URL from a file instead of
                   prompting. The URL is never echoed or logged.
    --help         Show this help

  Environment:
    REVORA_BIND_HOST        Backend bind address (default 0.0.0.0)
    REVORA_BACKEND_PORT     Backend port (default 8000)
    REVORA_FRONTEND_PORT    Frontend port (default 3000)
    REVORA_LOCAL_DATA_DIR   Local workspace directory
    REVORA_LOG_DIR          Where service logs are written
    REVORA_COLOR_MODE       truecolor | 256 | 16 | none (auto-detected)
    NO_COLOR                Disable colour output

USAGEEOF
}

# ---------------------------------------------------------------------------
# Live log streaming + supervision (no background readers, so nothing to orphan)
# ---------------------------------------------------------------------------
emit_new_lines() { # emit_new_lines <file> <tag> <r> <g> <b> <counter-var>
  local file="$1" tag="$2" r="$3" g="$4" b="$5" counter="$6"
  local last="${!counter:-0}" total
  [[ -f "$file" ]] || return 0
  total="$(wc -l < "$file" 2>/dev/null | tr -d ' ' || true)"
  total="${total:-0}"
  if [[ "$total" -gt "$last" ]]; then
    sed -n "$((last + 1)),${total}p" "$file" 2>/dev/null | while IFS= read -r line; do
      [[ -z "$line" ]] && continue
      printf '   %s %s %s\n' "$(stamp)" "$(paint "$r" "$g" "$b" "[$tag]")" "$line"
    done
    printf -v "$counter" '%s' "$total"
  fi
}

# Ask before tearing anything down. Returns 0 = stop everything, 1 = keep
# running. The services already live in their own process groups, so the
# SIGINT that reached this shell never touched them; only the user's answer
# decides. Empty/other answers resume (like cmd.exe's default N). Without a
# terminal there is nobody to ask, so default to the clean shutdown.
confirm_shutdown() {
  local reply=""
  local tty="${REVORA_TTY:-/dev/tty}"
  printf '\nStop all Revora services and exit? [Y/N] '
  if ! read -r reply < "$tty" 2>/dev/null; then
    # EOF / no terminal: a line may still have been read before EOF.
    if [[ -z "$reply" ]]; then
      printf '\n'
      return 0
    fi
  fi
  case "$reply" in
    y|Y) return 0 ;;
    *)   return 1 ;;
  esac
}

# ---------------------------------------------------------------------------
# Managed restart (Admin Portal -> launcher)
#
# The backend never stops itself: it writes restart.request.json and returns
# 202. This launcher owns stop/start, so success is only reported after the new
# process answered its health check. A start failure restores the env backup the
# editor wrote before saving and tries once more.
# ---------------------------------------------------------------------------
CONTROL_DIR="${REVORA_CONTROL_DIR:-$REPO_ROOT/.runtime}"
export REVORA_CONTROL_DIR="$CONTROL_DIR"

utc_now() { date -u +%Y-%m-%dT%H:%M:%SZ; }

control_write() { # control_write <name> <json>
  mkdir -p "$CONTROL_DIR" 2>/dev/null || return 0
  local tmp="$CONTROL_DIR/$1.$$.tmp"
  printf '%s\n' "$2" > "$tmp" 2>/dev/null && mv -f "$tmp" "$CONTROL_DIR/$1" 2>/dev/null
  return 0
}

json_field() { # json_field <file> <field>
  "$PYTHON" -c 'import json,sys
try:
    data = json.load(open(sys.argv[1], encoding="utf-8"))
    value = data.get(sys.argv[2], "")
    print(value if isinstance(value, (str, int)) else "")
except Exception:
    print("")' "$1" "$2" 2>/dev/null
}

manager_register() { # manager_register <state>
  control_write manager.json "{\"version\":1,\"pid\":$$,\"state\":\"$1\",\"started_at\":\"$(utc_now)\"}"
}

manager_unregister() {
  rm -f "$CONTROL_DIR/manager.json" "$CONTROL_DIR/restart.request.json" 2>/dev/null || true
}

restart_status() { # restart_status <state> <message> <request_id> <finished:0|1>
  local finished="null"
  if [[ "$4" -eq 1 ]]; then finished="\"$(utc_now)\""; fi
  control_write restart.status.json "{\"state\":\"$1\",\"request_id\":\"$3\",\"started_at\":\"$(utc_now)\",\"finished_at\":$finished,\"message\":\"$2\"}"
}

# Stop the services this launcher started, leaving the script alive.
stop_children_for_restart() {
  local pid waited=0 alive
  for pid in "${CHILD_PIDS[@]:-}"; do
    [[ -n "${pid:-}" ]] || continue
    signal_group "$pid" TERM
  done
  while [[ "$waited" -lt 40 ]]; do
    alive=0
    for pid in "${CHILD_PIDS[@]:-}"; do
      [[ -n "${pid:-}" ]] || continue
      kill -0 "$pid" 2>/dev/null && alive=1
    done
    [[ "$alive" -eq 0 ]] && break
    sleep 0.2
    waited=$((waited + 1))
  done
  for pid in "${CHILD_PIDS[@]:-}"; do
    [[ -n "${pid:-}" ]] || continue
    signal_group "$pid" KILL
  done
  CHILD_PIDS=()
  BACKEND_PID=""
  FRONTEND_PID=""
  STARTED_BACKEND=0
  STARTED_FRONTEND=0
}

# Copies the newest editor backup over the live file for each pending target.
restore_env_backups() {
  local restored="" target dir newest
  [[ -n "$LOCAL_WORKSPACE" ]] || { printf '%s' ""; return 0; }
  [[ -f "$CONTROL_DIR/pending-restart.json" ]] || { printf '%s' ""; return 0; }
  for target in backend frontend; do
    grep -q "\"target\": \"$target\"" "$CONTROL_DIR/pending-restart.json" 2>/dev/null || continue
    dir="$LOCAL_WORKSPACE/backups/env/$target"
    newest="$(ls -1t "$dir"/*.bak 2>/dev/null | head -n 1 || true)"
    [[ -n "$newest" ]] || continue
    if [[ "$target" = backend ]]; then
      cp -f "$newest" "$BACKEND/.env" 2>/dev/null && restored="$restored $target"
    else
      cp -f "$newest" "$FRONTEND/.env.local" 2>/dev/null && restored="$restored $target"
    fi
  done
  printf '%s' "${restored# }"
}

do_managed_restart() {
  local request_id ok=1 restored
  request_id="$(json_field "$CONTROL_DIR/restart.request.json" request_id)"
  [[ -n "$request_id" ]] || request_id="$(date -u +%Y%m%dT%H%M%SZ)"
  rm -f "$CONTROL_DIR/restart.request.json" 2>/dev/null || true

  printf '\n'
  badge INFO 'Restart requested from the Admin Portal'
  restart_status running 'Stopping Revora to apply the saved configuration.' "$request_id" 0
  stop_children_for_restart

  step_backend || ok=0
  [[ "$ok" -eq 1 ]] && { step_frontend || ok=0; }

  if [[ "$ok" -eq 1 ]]; then
    restart_status completed 'Revora restarted and answered its health check.' "$request_id" 1
    rm -f "$CONTROL_DIR/pending-restart.json" 2>/dev/null || true
    ready_box
    badge OK 'Restart complete: the new configuration is live'
    return 0
  fi

  badge WARN 'Revora did not start with the new configuration; restoring the previous file(s)'
  restored="$(restore_env_backups)"
  if [[ -n "$restored" ]]; then
    badge INFO "Restored: $restored"
    restart_status running 'Restored the previous configuration; starting again.' "$request_id" 0
    stop_children_for_restart
    ok=1
    step_backend || ok=0
    [[ "$ok" -eq 1 ]] && { step_frontend || ok=0; }
    if [[ "$ok" -eq 1 ]]; then
      restart_status rolled_back 'The change was rolled back and Revora is running on the previous configuration.' "$request_id" 1
      rm -f "$CONTROL_DIR/pending-restart.json" 2>/dev/null || true
      ready_box
      return 0
    fi
  fi

  restart_status failed 'Revora could not start. Check the service log, fix backend/.env or frontend/.env.local, then start Revora again.' "$request_id" 1
  badge ERR 'Restart failed; the launcher is stopping so the problem is visible.'
  return 1
}

watch_services() {
  local b_out=0 b_err=0 f_out=0 f_err=0
  # Logs are truncated on start (normally empty here); if a leftover log
  # could not be truncated, start at its current end instead of replaying.
  local f
  for f in "$BACKEND_OUT" "$BACKEND_ERR" "$FRONTEND_OUT" "$FRONTEND_ERR"; do
    [[ -f "$f" ]] || continue
    local n
    n="$(wc -l < "$f" 2>/dev/null | tr -d ' ' || true)"
    case "$f" in
      "$BACKEND_OUT")  b_out="${n:-0}" ;;
      "$BACKEND_ERR")  b_err="${n:-0}" ;;
      "$FRONTEND_OUT") f_out="${n:-0}" ;;
      "$FRONTEND_ERR") f_err="${n:-0}" ;;
    esac
  done
  printf '\n'
  printf '   %s\n' "$(paint 100 116 139 '---- live service log (Ctrl+C asks before stopping) ----')"

  while true; do
    if [[ "$CANCELLED" -eq 1 ]]; then
      if confirm_shutdown; then
        badge INFO 'Ctrl+C confirmed; shutting down'
        return 0
      fi
      CANCELLED=0
      badge OK 'Shutdown cancelled; services keep running'
    fi

    if [[ -f "$CONTROL_DIR/restart.request.json" ]]; then
      if ! do_managed_restart; then
        return 1
      fi
      # New processes truncated their logs: resync rather than replay.
      b_out=0; b_err=0; f_out=0; f_err=0
      continue
    fi

    emit_new_lines "$BACKEND_OUT"  'api' 56 189 248  b_out
    emit_new_lines "$BACKEND_ERR"  'api' 56 189 248  b_err
    emit_new_lines "$FRONTEND_OUT" 'web' 99 102 241  f_out
    emit_new_lines "$FRONTEND_ERR" 'web' 99 102 241  f_err

    if ! kill -0 "$BACKEND_PID" 2>/dev/null; then
      badge ERR 'Backend exited unexpectedly.'
      return 1
    fi
    if ! kill -0 "$FRONTEND_PID" 2>/dev/null; then
      badge ERR 'Frontend exited unexpectedly.'
      return 1
    fi
    sleep 0.25
  done
}

# ---------------------------------------------------------------------------
# Clean shutdown: own process groups first, then report leftover ports
# ---------------------------------------------------------------------------
# ---------------------------------------------------------------------------
# Process groups: every service becomes its own group leader
#
# Linux ships `setsid`; macOS does not. On macOS we fall back to bash job
# control (`set -m`), which also makes each background job a process-group
# leader - so `kill -TERM -$pid` reaches npm AND the next-server child it
# spawns, exactly as setsid does on Linux. Without this, closing the terminal
# (SIGHUP) or Ctrl+C left next-server / uvicorn reloader workers behind.
# ---------------------------------------------------------------------------
HAVE_SETSID=0
if have setsid; then HAVE_SETSID=1; fi

SPAWNED_PID=""
SPAWNED_PGID=""

# Start a command in a dedicated process group.
#   start_in_group <workdir> <pidfile> <stdout> <stderr> <cmd...>
start_in_group() {
  local dir="$1" pidfile="$2" out="$3" err="$4"
  shift 4

  if [[ "$HAVE_SETSID" -eq 1 ]]; then
    # setsid makes the child a session/group leader itself. Job control must
    # NOT be enabled here: with `set -m` the subshell is already a group
    # leader, so setsid forks and $! points at the short-lived parent instead
    # of the real service process.
    ( cd "$dir" && exec setsid "$@" ) >"$out" 2>"$err" &
  else
    # Job control makes the background job a group leader without setsid.
    set -m 2>/dev/null || true
    ( cd "$dir" && exec "$@" ) >"$out" 2>"$err" &
  fi
  local pid=$!
  # Leave the job table so bash never prints "Terminated" lines on shutdown.
  disown "$pid" 2>/dev/null || disown -a 2>/dev/null || true
  set +m 2>/dev/null || true

  printf '%s' "$pid" > "$pidfile" 2>/dev/null || true
  SPAWNED_PID="$pid"
  SPAWNED_PGID=""
  if command -v ps >/dev/null 2>&1; then
    SPAWNED_PGID="$(ps -o pgid= -p "$pid" 2>/dev/null | tr -d ' ' || true)"
  fi
  return 0
}

# Kill one pid and every descendant it still has (no pkill dependency).
kill_tree() {
  local pid="$1" sig="${2:-TERM}" child
  if command -v pgrep >/dev/null 2>&1; then
    for child in $(pgrep -P "$pid" 2>/dev/null || true); do
      kill_tree "$child" "$sig"
    done
  fi
  kill -"$sig" "$pid" 2>/dev/null || true
}

# Signal a whole service group, falling back to a hand-walked tree.
signal_group() {
  local pid="$1" sig="${2:-TERM}" pgid=""
  if command -v ps >/dev/null 2>&1; then
    pgid="$(ps -o pgid= -p "$pid" 2>/dev/null | tr -d ' ' || true)"
  fi
  kill -"$sig" -- "-$pid" 2>/dev/null || true
  if [[ -n "$pgid" && "$pgid" != "$pid" ]]; then
    kill -"$sig" -- "-$pgid" 2>/dev/null || true
  fi
  kill_tree "$pid" "$sig"
}

cleanup() {
  local code=$?
  trap - EXIT INT TERM HUP
  manager_unregister
  # The banner hides the cursor for a flicker-free redraw; restore it on every
  # exit path (including Ctrl+C during startup) so the terminal is never left
  # without a cursor.
  printf '%s[?25h' "$ESC"
  if [[ "$STARTED_ANY" -eq 0 ]]; then
    exit "$code"
  fi

  printf '\n'
  badge INFO 'Stopping Revora services'

  local pid
  for pid in "${CHILD_PIDS[@]:-}"; do
    [[ -n "${pid:-}" ]] || continue
    # The whole group: uvicorn + reloader, npm + next-server.
    signal_group "$pid" TERM
  done

  local waited=0 alive=0
  while [[ "$waited" -lt 20 ]]; do
    alive=0
    for pid in "${CHILD_PIDS[@]:-}"; do
      [[ -n "${pid:-}" ]] || continue
      if kill -0 "$pid" 2>/dev/null; then alive=1; fi
    done
    [[ "$alive" -eq 0 ]] && break
    sleep 0.4
    waited=$((waited + 1))
  done

  for pid in "${CHILD_PIDS[@]:-}"; do
    [[ -n "${pid:-}" ]] || continue
    signal_group "$pid" KILL
  done

  # A reloader or next-server may have re-parented; sweep anything still
  # listening on a port this run started.
  for pair in "$BACKEND_PORT:backend" "$FRONTEND_PORT:frontend"; do
    port="${pair%%:*}"
    name="${pair##*:}"
    if [[ "$name" = "backend" && "$STARTED_BACKEND" -ne 1 ]]; then continue; fi
    if [[ "$name" = "frontend" && "$STARTED_FRONTEND" -ne 1 ]]; then continue; fi
    for stray in $(port_pids "$port" 2>/dev/null || true); do
      [[ -n "$stray" ]] || continue
      kill -KILL "$stray" 2>/dev/null || true
    done
  done

  local port name leftovers
  for pair in "$BACKEND_PORT:backend" "$FRONTEND_PORT:frontend"; do
    port="${pair%%:*}"
    name="${pair##*:}"
    leftovers="$(port_pids "$port" | tr '\n' ' ' | sed -e 's/[[:space:]]*$//')"
    if [[ -z "$leftovers" ]]; then
      badge OK "$name port $port released"
    else
      badge WARN "$name port $port is still held by: $leftovers"
    fi
  done

  badge OK 'All Revora services stopped'
  printf '\n'
  exit "$code"
}

on_signal() {
  CANCELLED=1
  badge INFO 'Shutdown requested'
}

# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------
NO_BROWSER=0
CHECK_ONLY=0
RELOAD=0
FORCE=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --no-browser) NO_BROWSER=1 ;;
    --check)      CHECK_ONLY=1 ;;
    --reload)     RELOAD=1 ;;
    --force)      FORCE=1 ;;
    --no-anim)    ANIM=0 ;;
    --no-input)   ALLOW_INPUT=0 ;;
    --storage-url-file)
      STORAGE_URL_FILE="${2:-}"
      if [[ -z "$STORAGE_URL_FILE" ]]; then
        printf 'Missing path after --storage-url-file

'
        usage
        exit 2
      fi
      shift ;;


    --help|-h)    usage; exit 0 ;;
    *)
      printf 'Unknown option: %s\n\n' "$1"
      usage
      exit 2
      ;;
  esac
  shift
done

PYTHON=""
LOCAL_WORKSPACE=""
BACKEND_OUT=""; BACKEND_ERR=""; FRONTEND_OUT=""; FRONTEND_ERR=""

trap 'on_signal' INT TERM HUP
trap 'cleanup' EXIT

banner

step_environment || { badge ERR 'Preflight failed. Fix the issue above, then rerun.'; printf '\n'; exit 1; }
step_storage     || { badge ERR 'Storage setup failed.'; printf '\n'; exit 1; }
step_migrations  || { badge ERR 'Preflight failed at migrations.'; printf '\n'; exit 1; }

if [[ "$CHECK_ONLY" -eq 1 ]]; then
  printf '\n'
  badge OK 'Preflight passed (steps 1-3). No server was started because --check was used.'
  printf '\n'
  exit 0
fi

step_subsystems || true
step_backend    || { badge ERR 'Startup aborted.'; printf '\n'; exit 1; }
STARTED_ANY=1
step_frontend   || { badge ERR 'Startup aborted.'; printf '\n'; exit 1; }

# Advertise the supervisor only once both services are healthy, so the Admin
# Portal never offers a restart that cannot land.
manager_register running
rm -f "$CONTROL_DIR/restart.status.json" 2>/dev/null || true
ready_box
if [[ "$NO_BROWSER" -eq 0 ]]; then
  open_browser "http://localhost:$FRONTEND_PORT"
fi

if ! watch_services; then
  printf '\n'
  badge ERR 'A service stopped; shutting the stack down.'
  printf '\n'
  exit 1
fi

printf '\n'
badge INFO 'Shutdown confirmed; stopping services'
