#!/usr/bin/env bash
# Build Revora Cloud desktop Linux packages with the pinned Pake CLI.
#
# The Pake source is fetched and built by bootstrap-pake.sh (never committed).
#
# Usage: ./build-linux.sh [targets]
#   targets: PAKE_TARGETS env or $1, comma-separated; default "deb,rpm,appimage"
#            (other Pake formats: zst and *-arm64 variants, see Pake docs)
# Success is decided ONLY by the Pake exit code, its --json result (every
# requested format must be present in outputs[].format -- Pake can report
# ok:true with a failed format in warnings), and verified output files.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DESKTOP_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
ROOT="$(cd "$DESKTOP_DIR/.." && pwd)"
VENDOR="$DESKTOP_DIR/vendor/Pake"
CLI_JS="$VENDOR/dist/cli.js"
REVISION_FILE="$DESKTOP_DIR/config/pake-revision.txt"
CONFIG="$DESKTOP_DIR/config/revora-app.json"
ICON="$DESKTOP_DIR/icons/revora.png"
OUT_DIR="$ROOT/installers/linux"
LOG_DIR="$DESKTOP_DIR/logs"
CHECKSUM_DIR="$DESKTOP_DIR/checksums"
CHECKSUM_SCRIPT="$SCRIPT_DIR/generate-checksums.py"
LOG_FILE="$LOG_DIR/build-linux.log"
ERR_FILE="$(mktemp)"
RESULT_JSON="$(mktemp)"
TARGETS="${1:-${PAKE_TARGETS:-deb,rpm,appimage}}"

fail() { echo "BUILD FAILED: $1" >&2; exit "${2:-1}"; }
log() { echo "$*"; echo "$*" >> "$LOG_FILE"; }
mkdir -p "$OUT_DIR" "$LOG_DIR" "$CHECKSUM_DIR"
: > "$LOG_FILE"

for cmd in git node python3; do
  command -v "$cmd" >/dev/null 2>&1 || fail "Required tool not found on PATH: $cmd" 4
done
# Portable numeric version comparison (bash 3.2 / BSD sort compatible).
version_ge() {
  awk -v a="$1" -v b="$2" 'BEGIN {
    n=split(a,x,"."); m=split(b,y,".");
    for (i=1; i<=(n>m?n:m); i++) {
      xv=(i<=n?x[i]:0)+0; yv=(i<=m?y[i]:0)+0;
      if (xv>yv) exit 0; if (xv<yv) exit 1;
    }
    exit 0
  }'
}
NODE_MIN="$(sed -n 's/^node_min_version=//p' "$REVISION_FILE" | head -n1)"
NODE_VERSION="$(node -v | sed 's/^v//')"
log "node $NODE_VERSION"
version_ge "$NODE_VERSION" "$NODE_MIN" || fail "Node.js >= $NODE_MIN required (found $NODE_VERSION)." 4

if ! command -v cargo >/dev/null 2>&1; then
  for d in "$HOME"/.rustup/toolchains/*/bin; do
    [ -x "$d/cargo" ] && PATH="$d:$PATH" && break
  done
fi
command -v cargo >/dev/null 2>&1 || fail "Rust/Cargo not found. Install with rustup (>= 1.85)." 4
log "cargo $(cargo --version)"
log "rustc $(rustc --version)"

[ -d "$VENDOR" ] || fail "Pake source missing at $VENDOR. Run desktop/scripts/bootstrap-pake.sh first." 4
[ -f "$CLI_JS" ] || fail "Pake CLI not built at $CLI_JS. Run desktop/scripts/bootstrap-pake.sh first." 4
PIN="$(sed -n 's/^revision=//p' "$REVISION_FILE" | head -n1)"
HEAD_SHA="$(git -C "$VENDOR" rev-parse HEAD)"
[ "$HEAD_SHA" = "$PIN" ] || fail "Pake checkout is at $HEAD_SHA, expected pin $PIN. Run bootstrap-pake.sh --force." 4
[ -f "$CONFIG" ] || fail "Config not found: $CONFIG" 2
[ -f "$ICON" ] || fail "Linux icon not found: $ICON (run make-icons.py first)." 2
VENDOR_BEFORE="$(git -C "$VENDOR" status --porcelain)"
log "Pake revision: $HEAD_SHA"
log "pake-cli (vendored) $(node "$CLI_JS" --version)"

log "Building Revora Cloud Desktop for Linux (targets=$TARGETS)"
set +e
(cd "$OUT_DIR" && node "$CLI_JS" --config "$CONFIG" --icon "$ICON" --targets "$TARGETS" --json \
  >"$RESULT_JSON" 2>"$ERR_FILE")
CODE=$?
set -e
cp "$RESULT_JSON" "$LOG_DIR/build-linux.result.json" 2>/dev/null || true
cat "$ERR_FILE" >> "$LOG_FILE" || true
if [ "$CODE" -ne 0 ]; then
  tail -30 "$ERR_FILE" >&2 || true
  fail "Pake exited with code $CODE (see $LOG_FILE)." "$CODE"
fi

python3 - "$RESULT_JSON" "$TARGETS" <<'PY' >> "$LOG_FILE" 2>&1 || fail "Pake JSON reported a failed or incomplete build (see $LOG_FILE)." 3
import json, os, sys
result = json.load(open(sys.argv[1], encoding="utf-8"))
requested = [t.strip().lower() for t in sys.argv[2].split(",") if t.strip()]
if not result.get("ok"):
    err = result.get("error") or {}
    print(f"Pake error: {err.get('code')} {err.get('message')} hint={err.get('hint')}")
    sys.exit(3)
outputs = result.get("outputs") or []
if not outputs:
    print("Pake reported success but returned no outputs.")
    sys.exit(3)
for out in outputs:
    path = out.get("path", "")
    if not path or not os.path.isfile(path) or os.path.getsize(path) == 0:
        print(f"Reported output missing/empty: {path}")
        sys.exit(3)
    print(f"output format={out.get('format')} path={path} sizeBytes={out.get('sizeBytes')}")
have = {str(o.get("format", "")).lower() for o in outputs}
for want in requested:
    base = want.replace("-arm64", "")
    if base not in have and want not in have:
        print(f"Requested target {want!r} missing from outputs (have {sorted(have)}); warnings={result.get('warnings')}")
        sys.exit(3)
print("OK")
PY

# Checksums for every produced file artifact
python3 "$CHECKSUM_SCRIPT" --dir "$OUT_DIR" \
  --output "$CHECKSUM_DIR/SHA256SUMS-linux.txt" --per-file-dir "$CHECKSUM_DIR" >> "$LOG_FILE" 2>&1 \
  || fail "Checksum generation failed (see $LOG_FILE)." 1

if [ -z "$VENDOR_BEFORE" ]; then
  git -C "$VENDOR" checkout -- src-tauri/tauri.conf.json src-tauri/pake.json \
    src-tauri/tauri.macos.conf.json src-tauri/tauri.windows.conf.json \
    src-tauri/tauri.linux.conf.json src-tauri/icons src-tauri/png 2>/dev/null || true
  log "Restored build-generated files in vendor/Pake (was clean before build)."
else
  log "WARNING: vendor/Pake had local changes before the build; generated files left untouched."
fi

echo ""
echo "BUILD SUCCEEDED (Linux targets=$TARGETS)"
echo "  Artifacts: $OUT_DIR"
echo "  Log:       $LOG_FILE (result JSON: $LOG_DIR/build-linux.result.json)"
