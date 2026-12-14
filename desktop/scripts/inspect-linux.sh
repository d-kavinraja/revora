#!/usr/bin/env bash
# Inspect Revora Cloud Linux artifacts without installing the GUI.
#
# Verifies DEB, RPM and AppImage metadata and payloads: package name, version,
# architecture, dependencies, executable, desktop entry and icon.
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
    -h|--help) sed -n '2,8p' "${BASH_SOURCE[0]}"; exit 0 ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
done

fail() { echo "LINUX INSPECTION FAILED: $*" >&2; exit 1; }
info() { echo "==> $*"; }
need() { command -v "$1" >/dev/null 2>&1 || fail "required tool not found: $1"; }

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
  echo "$CONTENTS" | grep -Eq '\.desktop$' || fail "DEB payload has no .desktop entry"
  echo "$CONTENTS" | grep -Eiq '(\.png|\.svg)$' || fail "DEB payload has no icon"
  echo "$CONTENTS" | grep -Eq '(/usr/bin/|/usr/lib/)' || fail "DEB payload has no executable/library"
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
  echo "$FILES" | grep -Eq '\.desktop$' || fail "RPM payload has no .desktop entry"
  echo "$FILES" | grep -Eiq '(\.png|\.svg)$' || fail "RPM payload has no icon"
  echo "$FILES" | grep -Eq '(/usr/bin/|/usr/lib/)' || fail "RPM payload has no executable/library"
  if [ -n "$(rpm -qpR "$rpmfile" 2>/dev/null || true)" ]; then
    echo "  dependencies: $(rpm -qpR "$rpmfile" | wc -l) entries"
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
  DESKTOP_FILE="$(find "$EXTRACT/squashfs-root" -maxdepth 1 -name '*.desktop' -type f | head -n 1)"
  [ -n "$DESKTOP_FILE" ] || { rm -rf "$EXTRACT"; fail "AppImage has no .desktop entry"; }
  ICON_NAME="$(sed -n 's/^Icon=//p' "$DESKTOP_FILE" | head -n 1)"
  echo "  desktop=$(basename "$DESKTOP_FILE") icon=$ICON_NAME"
  [ -n "$ICON_NAME" ] || { rm -rf "$EXTRACT"; fail "AppImage .desktop entry has no Icon="; }
  find "$EXTRACT/squashfs-root" -name "$ICON_NAME.*" -type f | grep -q . \
    || { rm -rf "$EXTRACT"; fail "AppImage icon '$ICON_NAME' not found in payload"; }
  rm -rf "$EXTRACT"
done

[ "$FOUND" -eq 1 ] || fail "no DEB/RPM/AppImage artifacts in $DIR"
echo "LINUX INSPECTION PASSED"
