#!/usr/bin/env bash
# Build Revora Cloud desktop macOS packages with the pinned Pake CLI.
#
# The Pake source is fetched and built by bootstrap-pake.sh (never committed).
#
# Usage: ./build-macos.sh [targets]
#   targets: PAKE_TARGETS env or $1, one of: universal (default), apple, intel,
#            app, dmg
#   - universal -> one universal DMG
#   - app       -> .app bundle, zipped afterwards as "Revora Cloud.app.zip"
#   Run it twice for the first-release set: `build-macos.sh universal` then
#   `build-macos.sh app`.
#
# Success is decided ONLY by the Pake exit code, its --json result, and
# verified output paths. Pake builds are ad-hoc signed unless a Developer ID
# certificate is configured; this script never claims signing/notarization it
# did not perform.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DESKTOP_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
ROOT="$(cd "$DESKTOP_DIR/.." && pwd)"
VENDOR="$DESKTOP_DIR/vendor/Pake"
CLI_JS="$VENDOR/dist/cli.js"
REVISION_FILE="$DESKTOP_DIR/config/pake-revision.txt"
CONFIG="$DESKTOP_DIR/config/revora-app.json"
ICON="$DESKTOP_DIR/icons/revora.icns"
OUT_DIR="$ROOT/installers/macos"
LOG_DIR="$DESKTOP_DIR/logs"
CHECKSUM_DIR="$DESKTOP_DIR/checksums"
CHECKSUM_SCRIPT="$SCRIPT_DIR/generate-checksums.py"
LOG_FILE="$LOG_DIR/build-macos.log"
ERR_FILE="$(mktemp)"
RESULT_JSON="$(mktemp)"
TARGETS="${1:-${PAKE_TARGETS:-universal}}"

fail() { echo "BUILD FAILED: $1" >&2; exit "${2:-1}"; }
log() { echo "$*"; echo "$*" >> "$LOG_FILE"; }
mkdir -p "$OUT_DIR" "$LOG_DIR" "$CHECKSUM_DIR"
: > "$LOG_FILE"

for cmd in git node python3; do
  command -v "$cmd" >/dev/null 2>&1 || fail "Required tool not found on PATH: $cmd" 4
done
# Portable numeric version comparison (macOS ships bash 3.2 and BSD sort).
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
[ -f "$ICON" ] || fail "macOS icon not found: $ICON (run make-icons.py first)." 2
VENDOR_BEFORE="$(git -C "$VENDOR" status --porcelain)"
log "Pake revision: $HEAD_SHA"
log "pake-cli (vendored) $(node "$CLI_JS" --version)"

# ---------- DMG background injection (restored on every exit path) ----------
# Tauri resolves bundle.macOS.dmg.background with env::current_dir().join(path)
# (tauri-bundler dmg/mod.rs), while Pake runs `tauri build` with the Pake
# repository root as its working directory (bin/utils/shell.ts). The template
# value is relative ("assets/macos/dmg/background.png"), so the image must
# exist at BOTH plausible roots: <Pake>/assets/... (cwd-joined) and
# <Pake>/src-tauri/assets/... (config-relative). Inject into both, back up what
# exists, and restore byte-for-byte on success, failure or supported signals.
DMG_BACKGROUND="$DESKTOP_DIR/icons/dmg-background.png"
VENDOR_BG_SRC="$VENDOR/src-tauri/assets/macos/dmg/background.png"
VENDOR_BG_ROOT="$VENDOR/assets/macos/dmg/background.png"
BG_SRC_BACKUP=""
BG_ROOT_BACKUP=""
BG_SRC_INJECTED=0
BG_ROOT_INJECTED=0
BG_ROOT_EXISTED=0
RESTORE_DONE=0
restore_vendor() {
  [ "$RESTORE_DONE" -eq 0 ] || return 0
  RESTORE_DONE=1
  if [ "$BG_SRC_INJECTED" -eq 1 ] && [ -n "$BG_SRC_BACKUP" ] && [ -f "$BG_SRC_BACKUP" ]; then
    cp "$BG_SRC_BACKUP" "$VENDOR_BG_SRC"
    rm -f "$BG_SRC_BACKUP"
    log "Restored vendor/Pake src-tauri DMG background."
  fi
  if [ "$BG_ROOT_INJECTED" -eq 1 ]; then
    if [ "$BG_ROOT_EXISTED" -eq 1 ] && [ -n "$BG_ROOT_BACKUP" ] && [ -f "$BG_ROOT_BACKUP" ]; then
      cp "$BG_ROOT_BACKUP" "$VENDOR_BG_ROOT"
    else
      rm -f "$VENDOR_BG_ROOT"
    fi
    [ -n "$BG_ROOT_BACKUP" ] && rm -f "$BG_ROOT_BACKUP"
    log "Restored vendor/Pake root DMG background."
  fi
  if [ -z "$VENDOR_BEFORE" ]; then
    git -C "$VENDOR" checkout -- src-tauri/tauri.conf.json src-tauri/pake.json \
      src-tauri/tauri.macos.conf.json src-tauri/tauri.windows.conf.json \
      src-tauri/tauri.linux.conf.json src-tauri/icons src-tauri/png 2>/dev/null || true
    log "Restored build-generated files in vendor/Pake (was clean before build)."
  else
    log "WARNING: vendor/Pake had local changes before the build; generated files left untouched."
  fi
}
trap 'restore_vendor' EXIT
trap 'restore_vendor; exit 130' INT TERM

if [ "$TARGETS" != "app" ]; then
  [ -f "$DMG_BACKGROUND" ] || fail "DMG background not found: $DMG_BACKGROUND" 2
  [ -f "$VENDOR_BG_SRC" ] || fail "Pinned Pake has no DMG background at $VENDOR_BG_SRC; refusing to guess a path." 2
  BG_SRC_BACKUP="$(mktemp)"
  cp "$VENDOR_BG_SRC" "$BG_SRC_BACKUP"
  cp "$DMG_BACKGROUND" "$VENDOR_BG_SRC"
  BG_SRC_INJECTED=1
  if [ -f "$VENDOR_BG_ROOT" ]; then
    BG_ROOT_BACKUP="$(mktemp)"
    cp "$VENDOR_BG_ROOT" "$BG_ROOT_BACKUP"
    BG_ROOT_EXISTED=1
  fi
  mkdir -p "$(dirname "$VENDOR_BG_ROOT")"
  cp "$DMG_BACKGROUND" "$VENDOR_BG_ROOT"
  BG_ROOT_INJECTED=1
  log "Injected Revora DMG background at both Tauri resolution roots (restored on exit)."
fi

log "Building Revora Cloud Desktop for macOS (targets=$TARGETS)"
# `app` alone would produce a host-architecture bundle; the first release
# requires a universal APP just like the universal DMG. A plain string (not an
# array) keeps this working on macOS's bash 3.2 under `set -u`.
PAKE_EXTRA_ARG=""
if [ "$TARGETS" = "app" ]; then PAKE_EXTRA_ARG="--multi-arch"; fi
set +e
(cd "$OUT_DIR" && node "$CLI_JS" --config "$CONFIG" --icon "$ICON" --targets "$TARGETS" $PAKE_EXTRA_ARG --json \
  >"$RESULT_JSON" 2>"$ERR_FILE")
CODE=$?
set -e
cp "$RESULT_JSON" "$LOG_DIR/build-macos.result.json" 2>/dev/null || true
cat "$ERR_FILE" >> "$LOG_FILE" || true
if [ "$CODE" -ne 0 ]; then
  tail -30 "$ERR_FILE" >&2 || true
  fail "Pake exited with code $CODE (see $LOG_FILE)." "$CODE"
fi

# Pake reports an output for every produced format. A .app bundle is a
# directory, so existence (plus Info.plist) is checked instead of isfile.
python3 - "$RESULT_JSON" "$TARGETS" <<'PY' >> "$LOG_FILE" 2>&1 || fail "Pake JSON reported a failed or incomplete build (see $LOG_FILE)." 3
import json, os, sys
result = json.load(open(sys.argv[1], encoding="utf-8"))
targets = sys.argv[2]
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
    if not path or not os.path.exists(path):
        print(f"Reported output missing: {path}")
        sys.exit(3)
    if os.path.isdir(path):
        if not os.path.isfile(os.path.join(path, "Contents", "Info.plist")):
            print(f"Reported app bundle has no Contents/Info.plist: {path}")
            sys.exit(3)
    elif os.path.getsize(path) == 0:
        print(f"Reported output is empty: {path}")
        sys.exit(3)
    print(f"output format={out.get('format')} path={path} sizeBytes={out.get('sizeBytes')}")
formats = {str(o.get("format", "")).lower() for o in outputs}
if targets in ("universal", "dmg") and "dmg" not in formats:
    print(f"Expected a dmg output but none was produced (have {sorted(formats)}).")
    sys.exit(3)
if targets == "app" and "app" not in formats:
    print(f"Expected an app output but none was produced (have {sorted(formats)}).")
    sys.exit(3)
print("OK")
PY

# Zip the .app so it can be checksummed and uploaded as a file artifact.
for app in "$OUT_DIR"/*.app; do
  [ -d "$app" ] || continue
  ZIP="$app.zip"
  log "zipping $app -> $ZIP"
  ditto -c -k --keepParent "$app" "$ZIP"
done

# Checksums for every produced file artifact
python3 "$CHECKSUM_SCRIPT" --dir "$OUT_DIR" \
  --output "$CHECKSUM_DIR/SHA256SUMS-macos.txt" --per-file-dir "$CHECKSUM_DIR" >> "$LOG_FILE" 2>&1 \
  || fail "Checksum generation failed (see $LOG_FILE)." 1

# Vendor restoration happens in the EXIT trap (restore_vendor), so it also
# runs when the build fails or is interrupted.

echo ""
echo "BUILD SUCCEEDED (macOS targets=$TARGETS)"
echo "  Artifacts: $OUT_DIR"
echo "  Log:       $LOG_FILE (result JSON: $LOG_DIR/build-macos.result.json)"
echo "  NOTE: unsigned/ad-hoc build unless a Developer ID certificate was configured;"
echo "        macOS Gatekeeper may require right-click -> Open. See desktop/docs/build-macos.md."
