#!/usr/bin/env bash
# Inspect Revora Cloud macOS artifacts without installing them.
#
# Verifies the DMG, the .app bundle and (when present) the zipped APP:
# bundle identifier, name, version, icon, universal architectures, and reports
# the actual code-signing state (never claims notarization that did not happen).
#
# Usage: ./inspect-macos.sh [--dir installers/macos]
# Exit: 0 verified, 1 failure, 2 usage.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DESKTOP_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
ROOT="$(cd "$DESKTOP_DIR/.." && pwd)"
DIR="$ROOT/installers/macos"

while [ $# -gt 0 ]; do
  case "$1" in
    --dir) DIR="$2"; shift 2 ;;
    -h|--help) sed -n '2,8p' "${BASH_SOURCE[0]}"; exit 0 ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
done

fail() { echo "MACOS INSPECTION FAILED: $*" >&2; exit 1; }
info() { echo "==> $*"; }
plist_value() { /usr/libexec/PlistBuddy -c "Print :$1" "$2" 2>/dev/null || true; }

[ -d "$DIR" ] || fail "artifact directory not found: $DIR"
DMG="$(find "$DIR" -maxdepth 1 -name '*.dmg' -type f | head -n 1)"
APPZIP="$(find "$DIR" -maxdepth 1 -name '*.app.zip' -type f | head -n 1)"
[ -n "$DMG" ] || fail "no .dmg in $DIR"

MOUNT="$(mktemp -d)"
UNPACK=""
cleanup() {
  hdiutil detach "$MOUNT" -quiet >/dev/null 2>&1 || true
  rm -rf "$MOUNT"
  [ -n "$UNPACK" ] && rm -rf "$UNPACK"
}
trap cleanup EXIT

info "verifying $DMG"
hdiutil verify "$DMG" >/dev/null

info "mounting $DMG"
hdiutil attach "$DMG" -nobrowse -readonly -mountpoint "$MOUNT" -quiet

APP="$(find "$MOUNT" -maxdepth 2 -name '*.app' -type d | head -n 1)"
[ -n "$APP" ] || fail "no .app bundle inside the DMG"
PLIST="$APP/Contents/Info.plist"
[ -f "$PLIST" ] || fail "missing $PLIST"

check_app() {
  local app="$1" label="$2"
  local plist="$app/Contents/Info.plist"
  [ -f "$plist" ] || fail "$label: missing Info.plist"
  plutil -lint "$plist" >/dev/null || fail "$label: Info.plist is not a valid plist"

  local bundle_id name display version exe_name icon
  bundle_id="$(plist_value CFBundleIdentifier "$plist")"
  name="$(plist_value CFBundleName "$plist")"
  display="$(plist_value CFBundleDisplayName "$plist")"
  version="$(plist_value CFBundleShortVersionString "$plist")"
  exe_name="$(plist_value CFBundleExecutable "$plist")"
  icon="$(plist_value CFBundleIconFile "$plist")"

  echo "  bundle_id=$bundle_id name=$name display=$display version=$version exe=$exe_name icon=$icon"
  [ "$bundle_id" = "com.revora.cloud" ] || fail "$label: CFBundleIdentifier is '$bundle_id', expected com.revora.cloud"
  case "$name$display" in
    *Revora*) ;;
    *) fail "$label: bundle name does not contain 'Revora' (name='$name' display='$display')" ;;
  esac
  [ "$version" = "1.0.0" ] || fail "$label: CFBundleShortVersionString is '$version', expected 1.0.0"
  [ -n "$exe_name" ] || fail "$label: CFBundleExecutable is empty"
  [ -n "$icon" ] || fail "$label: CFBundleIconFile is empty"
  case "$icon" in
    *.icns) ;;
    *) icon="$icon.icns" ;;
  esac
  [ -f "$app/Contents/Resources/$icon" ] || fail "$label: icon $icon missing from Contents/Resources"

  local exe="$app/Contents/MacOS/$exe_name"
  [ -x "$exe" ] || fail "$label: main executable is missing or not executable: $exe"
  local archs
  archs="$(lipo -archs "$exe")"
  echo "  lipo -archs: $archs"
  case " $archs " in *" x86_64 "*) ;; *) fail "$label: missing x86_64 architecture ($archs)" ;; esac
  case " $archs " in *" arm64 "*) ;; *) fail "$label: missing arm64 architecture ($archs)" ;; esac

  # Report the real signing state; unsigned/ad-hoc is expected for this phase.
  local sign_info
  sign_info="$(codesign -dv --verbose=4 "$app" 2>&1 || true)"
  echo "$sign_info" | grep -E 'Identifier|Signature|TeamIdentifier|Authority' | sed 's/^/  codesign: /' || true
  if echo "$sign_info" | grep -q 'Signature=adhoc'; then
    echo "  SIGNING: ad-hoc (NOT notarized)"
  elif echo "$sign_info" | grep -q 'Authority=Developer ID Application'; then
    echo "  SIGNING: Developer ID (verify notarization separately with spctl/stapler)"
  else
    echo "  SIGNING: unsigned or unreadable (NOT notarized)"
  fi
  # Gatekeeper assessment is informational: an unsigned build is expected to fail.
  spctl -a -vv "$app" 2>&1 | sed 's/^/  spctl: /' || true
}

info "inspecting DMG app bundle: $APP"
check_app "$APP" "dmg"

if [ -n "$APPZIP" ]; then
  info "inspecting $APPZIP"
  UNPACK="$(mktemp -d)"
  ditto -x -k "$APPZIP" "$UNPACK"
  ZAPP="$(find "$UNPACK" -maxdepth 2 -name '*.app' -type d | head -n 1)"
  [ -n "$ZAPP" ] || fail "no .app bundle inside $APPZIP"
  check_app "$ZAPP" "app.zip"
fi

echo "MACOS INSPECTION PASSED"
