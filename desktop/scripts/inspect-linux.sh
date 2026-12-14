#!/usr/bin/env bash
# Inspect Revora Cloud Linux artifacts without installing the GUI.
#
# Verifies DEB, RPM and AppImage metadata and payloads: package name, version,
# architecture, dependencies, executable, desktop entry (name, exec, icon,
# terminal flag, categories), icon assets and desktop-file-validate when the
# tool is available.
#
# Usage: ./inspect-linux.sh [--dir installers/linux]
# Exit: 0 verified, 1 failure, 2 usage.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DESKTOP_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
ROOT="$(cd "$DESKTOP_DIR/.." && pwd)"
DIR="$ROOT/installers/linux"

while [ $# -gt 0 ]; do
  case "$1" in
    --dir) DIR="$2"; shift 2 ;;
    -h|--help) sed -n '2,10p' "${BASH_SOURCE[0]}"; exit 0 ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
done

fail() { echo "LINUX INSPECTION FAILED: $*" >&2; exit 1; }
info() { echo "==> $*"; }
need() { command -v "$1" >/dev/null 2>&1 || fail "required tool not found: $1"; }

# Pake/Tauri writes the desktop-entry Name from the kebab-case application name,
# so every bundle must carry the identity of the package it ships in (for
# example "revora-cloud"). Callers pass that expected value instead of a
# hardcoded label, which would never match a real build.
check_desktop_file() { # $1 = .desktop file, $2 = label, $3 = expected Name
  local file="$1" label="$2" expected="$3" name exec_line icon terminal categories
  [ -f "$file" ] || fail "$label: .desktop file missing: $file"
  name="$(sed -n 's/^Name=//p' "$file" | head -n 1)"
  exec_line="$(sed -n 's/^Exec=//p' "$file" | head -n 1)"
  icon="$(sed -n 's/^Icon=//p' "$file" | head -n 1)"
  terminal="$(sed -n 's/^Terminal=//p' "$file" | head -n 1)"
  categories="$(sed -n 's/^Categories=//p' "$file" | head -n 1)"
  echo "  $label desktop: Name=$name Exec=$exec_line Icon=$icon Terminal=$terminal"
  [ "$name" = "$expected" ] || fail "$label: Name is '$name', expected '$expected'"
  [ -n "$exec_line" ] || fail "$label: Exec is empty"
  [ -n "$icon" ] || fail "$label: Icon is empty"
  [ "$terminal" = "false" ] || fail "$label: Terminal is '$terminal', expected false"
  [ -n "$categories" ] || fail "$label: Categories is empty"
  if command -v desktop-file-validate >/dev/null 2>&1; then
    desktop-file-validate "$file" || fail "$label: desktop-file-validate rejected $file"
    echo "  $label desktop-file-validate: OK"
  else
    echo "  $label desktop-file-validate: SKIPPED (tool not installed)"
  fi
}

[ -d "$DIR" ] || fail "artifact directory not found: $DIR"
FOUND=0

for deb in "$DIR"/*.deb; do
  [ -f "$deb" ] || continue
  FOUND=1
  need dpkg-deb
  info "inspecting DEB: $deb"
  PKG="$(dpkg-deb -f "$deb" Package)"
  VER="$(dpkg-deb -f "$deb" Version)"
  ARCH="$(dpkg-deb -f "$deb" Architecture)"
  DEPS="$(dpkg-deb -f "$deb" Depends || true)"
  echo "  package=$PKG version=$VER arch=$ARCH"
  echo "  depends=$DEPS"
  [ -n "$PKG" ] || fail "DEB has no Package field"
  [ "$ARCH" = "amd64" ] || fail "DEB architecture is '$ARCH', expected amd64"
  case "$VER" in 1.0.0*) ;; *) fail "DEB version is '$VER', expected 1.0.0*" ;; esac
  [ -n "$DEPS" ] || fail "DEB has no Depends field"
  CONTENTS="$(dpkg-deb -c "$deb")"
  PATHS="$(echo "$CONTENTS" | awk '{print $NF}')"
  BIN_PATH="$(echo "$PATHS" | grep -E '^usr/bin/[^/]+$' | head -n 1 || true)"
  [ -n "$BIN_PATH" ] || fail "DEB payload has no usr/bin executable"
  echo "$CONTENTS" | grep -E "usr/bin/$(basename "$BIN_PATH")\$" | grep -q '^-rwx' \
    || fail "DEB usr/bin payload is not executable: $BIN_PATH"
  DESKTOP_PATH="$(echo "$PATHS" | grep -E '^usr/share/applications/.*\.desktop$' | head -n 1 || true)"
  [ -n "$DESKTOP_PATH" ] || fail "DEB payload has no /usr/share/applications .desktop entry"
  TMP_DIR="$(mktemp -d)"
  TMP_DESKTOP="$TMP_DIR/entry.desktop"
  dpkg-deb --fsys-tarfile "$deb" | tar -xO "$DESKTOP_PATH" > "$TMP_DESKTOP" 2>/dev/null \
    || { rm -rf "$TMP_DIR"; fail "DEB: could not extract $DESKTOP_PATH"; }
  check_desktop_file "$TMP_DESKTOP" "DEB" "$PKG"
  ICON_NAME="$(sed -n 's/^Icon=//p' "$TMP_DESKTOP" | head -n 1)"
  rm -rf "$TMP_DIR"
  echo "$PATHS" | grep -Eq "usr/share/icons/hicolor/.*/${ICON_NAME}\.(png|svg|xpm)$" \
    || fail "DEB: Icon=$ICON_NAME has no matching hicolor asset in the payload"
done

for rpmfile in "$DIR"/*.rpm; do
  [ -f "$rpmfile" ] || continue
  FOUND=1
  need rpm
  info "inspecting RPM: $rpmfile"
  NAME="$(rpm -qp --qf '%{NAME}' "$rpmfile")"
  VER="$(rpm -qp --qf '%{VERSION}' "$rpmfile")"
  ARCH="$(rpm -qp --qf '%{ARCH}' "$rpmfile")"
  echo "  name=$NAME version=$VER arch=$ARCH"
  [ -n "$NAME" ] || fail "RPM has no Name"
  [ "$ARCH" = "x86_64" ] || fail "RPM architecture is '$ARCH', expected x86_64"
  case "$VER" in 1.0.0*) ;; *) fail "RPM version is '$VER', expected 1.0.0*" ;; esac
  FILES="$(rpm -qpl "$rpmfile")"
  echo "$FILES" | grep -Eq '^/usr/bin/[^/]+$' || fail "RPM payload has no /usr/bin executable"
  echo "$FILES" | grep -Eq '^/usr/share/applications/.*\.desktop$' || fail "RPM payload has no .desktop entry"
  echo "$FILES" | grep -Eq '^/usr/share/icons/hicolor/.*\.(png|svg|xpm)$' || fail "RPM payload has no hicolor icon"
  if [ -n "$(rpm -qpR "$rpmfile" 2>/dev/null || true)" ]; then
    echo "  dependencies: $(rpm -qpR "$rpmfile" | wc -l) entries"
  fi
  if command -v rpm2cpio >/dev/null 2>&1 && command -v cpio >/dev/null 2>&1; then
    DESKTOP_PATH="$(echo "$FILES" | grep -E '^/usr/share/applications/.*\.desktop$' | head -n 1)"
    TMP_DIR="$(mktemp -d)"
    # Extract the whole payload: rpm2cpio emits members with a "./" prefix, so
    # single-member pattern matching is version dependent. GNU cpio exits 1 on
    # these RPM payloads even when every member is written (the cpio stream ends
    # without the usual trailer padding), so judge the result by the extracted
    # entry itself rather than by the pipeline status.
    ( cd "$TMP_DIR" && rpm2cpio "$rpmfile" | cpio -idm --quiet ) || true
    TMP_DESKTOP="$TMP_DIR/${DESKTOP_PATH#/}"
    [ -s "$TMP_DESKTOP" ] \
      || { rm -rf "$TMP_DIR"; fail "RPM: could not extract $DESKTOP_PATH from the payload"; }
    check_desktop_file "$TMP_DESKTOP" "RPM" "$NAME"
    rm -rf "$TMP_DIR"
  else
    echo "  RPM desktop content: SKIPPED (rpm2cpio/cpio not installed)"
  fi
done

for appimage in "$DIR"/*.AppImage; do
  [ -f "$appimage" ] || continue
  FOUND=1
  info "inspecting AppImage: $appimage"
  [ -x "$appimage" ] || fail "AppImage is not executable: $appimage"
  FILE_INFO="$(file -b "$appimage")"
  echo "  file: $FILE_INFO"
  case "$FILE_INFO" in
    *x86-64*|*x86_64*) ;;
    *) fail "AppImage does not look like an x86_64 ELF: $FILE_INFO" ;;
  esac
  EXTRACT="$(mktemp -d)"
  ( cd "$EXTRACT" && "$appimage" --appimage-extract >/dev/null 2>&1 ) || { rm -rf "$EXTRACT"; fail "AppImage extraction failed"; }
  [ -x "$EXTRACT/squashfs-root/AppRun" ] || { rm -rf "$EXTRACT"; fail "AppImage has no executable AppRun"; }
  DESKTOP_FILE="$(find "$EXTRACT/squashfs-root" -name '*.desktop' -type f | head -n 1)"
  [ -n "$DESKTOP_FILE" ] || { rm -rf "$EXTRACT"; fail "AppImage has no .desktop entry"; }
  APPIMAGE_NAME="${appimage##*/}"
  APPIMAGE_NAME="${APPIMAGE_NAME%.AppImage}"
  check_desktop_file "$DESKTOP_FILE" "AppImage" "$APPIMAGE_NAME"
  ICON_NAME="$(sed -n 's/^Icon=//p' "$DESKTOP_FILE" | head -n 1)"
  EXEC_NAME="$(sed -n 's/^Exec=//p' "$DESKTOP_FILE" | head -n 1 | awk '{print $1}')"
  echo "  Exec target: $EXEC_NAME"
  find "$EXTRACT/squashfs-root" -name "$ICON_NAME.*" -type f | grep -q . \
    || { rm -rf "$EXTRACT"; fail "AppImage icon '$ICON_NAME' not found in payload"; }
  find "$EXTRACT/squashfs-root" -path "*/usr/bin/$EXEC_NAME" -type f | grep -q . \
    || { rm -rf "$EXTRACT"; fail "AppImage Exec target '$EXEC_NAME' not found under usr/bin"; }
  rm -rf "$EXTRACT"
done

[ "$FOUND" -eq 1 ] || fail "no DEB/RPM/AppImage artifacts in $DIR"
echo "LINUX INSPECTION PASSED"
