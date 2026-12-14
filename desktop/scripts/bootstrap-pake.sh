#!/usr/bin/env bash
# Fetch, verify and build the pinned Pake CLI for reproducible desktop builds.
#
# The vendored Pake tree is NOT committed (desktop/.gitignore). This script is
# the only supported way to obtain it:
#   1. git init/fetch the exact revision from desktop/config/pake-revision.txt
#   2. verify HEAD == pinned SHA and package.json version == expected version
#   3. install the pinned pnpm through corepack and build dist/cli.js
#
# It never overwrites a dirty checkout: --force only moves a clean tree.
#
# Usage: ./bootstrap-pake.sh [--pake-dir DIR] [--force] [--skip-build]
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DESKTOP_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
REVISION_FILE="$DESKTOP_DIR/config/pake-revision.txt"
PAKE_DIR="$DESKTOP_DIR/vendor/Pake"
FORCE=0
SKIP_BUILD=0

usage() {
  sed -n '2,12p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
}

while [ $# -gt 0 ]; do
  case "$1" in
    --pake-dir) PAKE_DIR="$2"; shift 2 ;;
    --force) FORCE=1; shift ;;
    --skip-build) SKIP_BUILD=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
done

fail() { echo "BOOTSTRAP FAILED: $*" >&2; exit 1; }
info() { echo "==> $*"; }
kv() { sed -n "s/^$1=//p" "$REVISION_FILE" | head -n 1; }

[ -f "$REVISION_FILE" ] || fail "revision file not found: $REVISION_FILE"
REPO_URL="$(kv repository)"
PIN="$(kv revision)"
PAKE_VERSION="$(kv pake_cli_version)"
PNPM_VERSION="$(kv pnpm_version)"
NODE_MIN="$(kv node_min_version)"
[ -n "$REPO_URL" ] && [ -n "$PIN" ] && [ -n "$PAKE_VERSION" ] || fail "revision file is missing repository/revision/pake_cli_version"
printf '%s' "$PIN" | grep -Eq '^[0-9a-f]{40}$' || fail "revision '$PIN' is not a full 40-character commit SHA"

for cmd in git node corepack; do
  command -v "$cmd" >/dev/null 2>&1 || fail "required tool not found on PATH: $cmd"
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
NODE_VERSION="$(node -v | sed 's/^v//')"
version_ge "$NODE_VERSION" "$NODE_MIN" || fail "Node.js >= $NODE_MIN required (found $NODE_VERSION)"
info "node $NODE_VERSION, git $(git --version | awk '{print $3}')"

if [ ! -d "$PAKE_DIR/.git" ]; then
  info "initializing Pake checkout at $PAKE_DIR"
  mkdir -p "$(dirname "$PAKE_DIR")"
  git init -q "$PAKE_DIR"
  git -C "$PAKE_DIR" remote add origin "$REPO_URL"
  FRESH_INIT=1
else
  FRESH_INIT=0
fi

ORIGIN="$(git -C "$PAKE_DIR" remote get-url origin 2>/dev/null || true)"
[ "$ORIGIN" = "$REPO_URL" ] || fail "checkout origin is '${ORIGIN:-unset}', expected '$REPO_URL'"

# --verify keeps an unborn branch from printing the literal "HEAD".
HEAD_SHA="$(git -C "$PAKE_DIR" rev-parse --verify HEAD 2>/dev/null || true)"
[ -n "$HEAD_SHA" ] || FRESH_INIT=1
if [ "$HEAD_SHA" != "$PIN" ]; then
  if [ "$FORCE" -ne 1 ] && [ "$FRESH_INIT" -ne 1 ]; then
    fail "checkout is at '${HEAD_SHA:-nothing}', expected $PIN. Re-run with --force to move it (a dirty checkout is never overwritten)."
  fi
  [ -z "$(git -C "$PAKE_DIR" status --porcelain)" ] || fail "checkout has local changes; refusing to move it"
  info "fetching pinned revision $PIN"
  if ! git -C "$PAKE_DIR" fetch --depth 1 origin "$PIN"; then
    echo "shallow fetch by SHA failed; falling back to a full fetch" >&2
    git -C "$PAKE_DIR" fetch origin
  fi
  git -C "$PAKE_DIR" checkout -q --detach "$PIN"
  HEAD_SHA="$(git -C "$PAKE_DIR" rev-parse HEAD)"
  [ "$HEAD_SHA" = "$PIN" ] || fail "checkout is at $HEAD_SHA after fetch, expected $PIN"
fi
info "Pake source revision verified: $HEAD_SHA"

ACTUAL_VERSION="$(node -e "console.log(require(process.argv[1] + '/package.json').version)" "$PAKE_DIR")"
[ "$ACTUAL_VERSION" = "$PAKE_VERSION" ] || fail "Pake package version is '$ACTUAL_VERSION', expected '$PAKE_VERSION'"

if [ "$SKIP_BUILD" -eq 0 ]; then
  export COREPACK_ENABLE_DOWNLOAD_PROMPT=0
  info "building the pinned Pake CLI"
  (
    cd "$PAKE_DIR"
    ACTUAL_PNPM="$(corepack pnpm --version)"
    [ "$ACTUAL_PNPM" = "$PNPM_VERSION" ] || fail "pnpm is '$ACTUAL_PNPM', expected '$PNPM_VERSION'"
    corepack pnpm install --frozen-lockfile
    corepack pnpm run cli:build
  )
  CLI_JS="$PAKE_DIR/dist/cli.js"
  [ -f "$CLI_JS" ] || fail "CLI build did not produce $CLI_JS"
  CLI_VERSION="$(node "$CLI_JS" --version)"
  case "$CLI_VERSION" in
    *"$PAKE_VERSION"*) ;;
    *) fail "CLI reports '$CLI_VERSION', expected pake-cli $PAKE_VERSION" ;;
  esac
  info "Pake CLI verified: $CLI_VERSION"
fi

info "Pake bootstrap OK: $PIN (pake-cli $PAKE_VERSION)"
