#!/bin/bash
# ---------------------------------------------------------------------------
#  Revora - macOS Finder launcher
#
#  Double-clicking this file in Finder runs the same cross-platform launcher as
#  `./run.sh`, in this Terminal window. It intentionally does NOT open separate
#  Terminal windows (the legacy behaviour): Ctrl+C must reach the supervisor so
#  the backend and frontend process groups are stopped together.
#
#  Prefer `./run.sh` in a shell; this file only exists for Finder.
# ---------------------------------------------------------------------------
set -euo pipefail

REPO_ROOT="$(cd -- "$(dirname -- "$0")" && pwd -P)"

cd "$REPO_ROOT"
exec ./run.sh "$@"
