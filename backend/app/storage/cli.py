"""Storage transition CLI — run a migration without the web server.

The launchers call this *before* starting uvicorn, because a machine that used
PostgreSQL and then lost ``DATABASE_URL`` must not come up on empty local
storage. Doing the export through the HTTP endpoint is impossible at that point:
the endpoint is behind the gate that blocks the app, and the app is not running
yet anyway.

Usage::

    python -m app.storage.cli migrate-from-postgres --stdin
    python -m app.storage.cli migrate-from-postgres --url-file PATH
    python -m app.storage.cli status

The connection URL is read from stdin or a file, **never from argv**: a command
line is visible to other users through the process list. The URL is never
printed, logged, or written to ``storage_state.json`` /
``migration_checkpoint.json`` — only a host/port/database hint and a hash.

Exit codes:
    0  migrated successfully
    1  migration failed (sanitized reason on stderr)
    2  no URL supplied / invalid input
"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import json
import os
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from app.storage import json_pg_migrate, storage_state

#: Final machine-readable line the launchers parse. Progress lines are plain
#: text on stdout; the summary is the only line with this prefix.
SUMMARY_PREFIX = "SUMMARY "

STEP_LABELS = {
    "users": "users",
    "repositories": "repositories and local checkouts",
    "pull_requests": "pull requests",
    "reviews": "reviews",
    "review_comments": "review comments",
    "analysis_runs": "analysis runs",
    "usage_events": "usage events",
    "settings": "platform settings",
}


def _log(message: str) -> None:
    """Progress on stdout.

    Not stderr: PowerShell raises NativeCommandError for a native command's
    stderr when $ErrorActionPreference is 'Stop', which would abort the
    launcher mid-migration. The machine-readable summary is distinguished by
    its SUMMARY_ prefix instead.
    """
    print(message, flush=True)


def _read_url(args: argparse.Namespace) -> str:
    if args.url_file:
        path = Path(args.url_file).expanduser()
        try:
            return path.read_text(encoding="utf-8").strip()
        except OSError as exc:
            _log(f"could not read the URL file: {exc.__class__.__name__}")
            raise SystemExit(2) from exc

    # The launchers set this after masking the prompt; it is also the documented
    # CI/automation path. Never printed.
    from_env = (os.environ.get("REVORA_STORAGE_URL") or "").strip()
    if from_env:
        return from_env

    if args.stdin:
        if sys.stdin is None or sys.stdin.closed:
            raise SystemExit(2)
        line = sys.stdin.readline()
        return (line or "").strip()

    # Interactive fallback when a human runs the module directly.
    if sys.stdin is not None and sys.stdin.isatty():
        try:
            return getpass.getpass(
                "Previous PostgreSQL URL (input hidden): "
            ).strip()
        except (EOFError, KeyboardInterrupt):
            return ""
    return ""


def _summary(counts: dict[str, int]) -> dict[str, Any]:
    ordered = {
        key: counts[key]
        for key in STEP_LABELS
        if isinstance(counts.get(key), int) and counts[key] > 0
    }
    return {"counts": ordered, "total": sum(ordered.values())}


def cmd_migrate_from_postgres(args: argparse.Namespace) -> int:
    url = _read_url(args)
    if not url:
        _log("no connection URL supplied")
        return 2

    try:
        json_pg_migrate.normalize_postgres_url(url)
    except json_pg_migrate.MigrationError as exc:
        _log(str(exc))
        return 2

    hint = storage_state.describe_connection(url)
    _log(f"connecting to {hint.get('host')}:{hint.get('port')}/{hint.get('database')}")
    _log("the source database is opened read-only and will not be modified")

    def progress(step: str, count: int) -> None:
        label = STEP_LABELS.get(step, step)
        _log(f"exported {count} {label}")

    try:
        result = asyncio.run(
            json_pg_migrate.import_from_postgres(url, progress=progress)
        )
    except json_pg_migrate.MigrationError as exc:
        _log(f"migration failed: {exc}")
        return 1
    except KeyboardInterrupt:
        _log("interrupted — progress is saved and the migration can be resumed")
        return 1
    except Exception as exc:  # driver/auth/timeout errors
        _log(
            "migration failed: "
            + storage_state.sanitize_error(str(exc), url)
        )
        return 1

    if result.backed_up_to:
        _log(f"backup written to {result.backed_up_to}")
    for warning in result.warnings:
        _log(f"warning: {warning}")
    _log("switched active storage backend to local JSON")

    # One machine-readable line for the launcher's success summary.
    print(SUMMARY_PREFIX + json.dumps(_summary(result.counts), sort_keys=True), flush=True)
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    mode = storage_state.detect_mode()
    payload = mode.to_payload()
    payload["backups"] = storage_state.list_backups(limit=5)
    print(json.dumps(payload, indent=2, sort_keys=True))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.storage.cli",
        description="Revora storage transitions (local JSON <-> PostgreSQL).",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    migrate = sub.add_parser(
        "migrate-from-postgres",
        help="Export a PostgreSQL database into local JSON storage.",
    )
    migrate.add_argument(
        "--stdin",
        action="store_true",
        help="Read the connection URL from standard input (launcher default).",
    )
    migrate.add_argument(
        "--url-file",
        metavar="PATH",
        help="Read the connection URL from a file readable only by this user.",
    )
    migrate.set_defaults(func=cmd_migrate_from_postgres)

    status = sub.add_parser("status", help="Print the current storage mode as JSON.")
    status.set_defaults(func=cmd_status)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    handler: Callable[[argparse.Namespace], int] = args.func
    return handler(args)


if __name__ == "__main__":
    raise SystemExit(main())
