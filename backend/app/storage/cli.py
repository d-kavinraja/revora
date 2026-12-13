"""Storage transition CLI — run a migration without the web server.

The launchers call this *before* starting uvicorn, because a machine that used
PostgreSQL and then lost ``DATABASE_URL`` must not come up on empty local
storage. Doing the export through the HTTP endpoint is impossible at that point:
the endpoint is behind the gate that blocks the app, and the app is not running
yet anyway.

Usage::

    python -m app.storage.cli migrate-from-postgres --stdin
    python -m app.storage.cli migrate-from-postgres --url-file PATH
    python -m app.storage.cli migrate-to-postgres
    python -m app.storage.cli status

The connection URL is read from stdin or a file, **never from argv**: a command
line is visible to other users through the process list. The URL is never
printed, logged, or written to ``storage_state.json`` /
``migration_checkpoint.json`` — only a host/port/database hint and a hash.

Exit codes:
    0  migrated successfully
    1  migration failed (sanitized reason on stderr)
    2  no URL supplied / invalid input
    3  configuration could not be read (a required security key is missing).
       Run ``python scripts/bootstrap_env.py --repair`` in a terminal; nothing
       was migrated and no data was changed.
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

#: Loaded inside ``main`` so a missing SECRET_KEY/JWT_SECRET_KEY produces one
#: actionable line instead of an import-time traceback. ``app.storage`` imports
#: ``app.core.config``, whose ``Settings()`` validates the mandatory keys.
json_pg_migrate: Any = None
storage_state: Any = None


def _import_storage_modules() -> tuple[Any, Any]:
    from app.storage import json_pg_migrate as _json_pg_migrate
    from app.storage import storage_state as _storage_state

    return _json_pg_migrate, _storage_state


def _configuration_guidance() -> str:
    return (
        "Revora cannot read backend/.env: a required security key is missing or "
        "invalid.\n"
        "In a terminal, run: python backend/scripts/bootstrap_env.py --repair\n"
        "Nothing was migrated; PostgreSQL and local data were not changed."
    )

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
    "database": "database rows",
}

#: Stage markers emitted by ``import_from_postgres`` after a stage actually
#: completed. Rendered as their own line so the terminal shows real progress,
#: never an invented one.
STAGE_LABELS = {
    "connected": "PostgreSQL connection established (read-only; Revora schema verified).",
    "encryption_verified": "Encryption verification passed against the source database.",
    "encryption_unverified": (
        "The source database holds no encrypted values, so the encryption key "
        "could not be verified against it (recorded as a warning)."
    ),
    "backup_created": "Local backup created.",
    "export_verified": "Migrated record verification passed.",
    "relational_copied": "Relational tables copied into local SQLite.",
    "storage_activated": "Local SQLite storage is now active.",
}


def _log(message: str) -> None:
    """Progress on stdout.

    Not stderr: PowerShell raises NativeCommandError for a native command's
    stderr when $ErrorActionPreference is 'Stop', which would abort the
    launcher mid-migration. The machine-readable summary is distinguished by
    its SUMMARY_ prefix instead.
    """
    print(message, flush=True)


def _read_stdin_line() -> str:
    """One line from stdin, decoded as UTF-8 when a binary buffer is available.

    The launchers set PowerShell's ``$OutputEncoding`` to UTF-8. Decoding the
    pipe with the Windows ANSI code page would turn a BOM (or any non-ASCII
    byte) into mojibake before the normalizer can strip it.
    """
    stdin = sys.stdin
    if stdin is None or stdin.closed:
        return ""
    buffer = getattr(stdin, "buffer", None)
    if buffer is not None:
        return buffer.readline().decode("utf-8-sig", errors="replace")
    return stdin.readline()


def _read_url(args: argparse.Namespace) -> str:
    # Explicit flags win over ambient environment. In particular --stdin is the
    # launcher's hidden-input path: a stale REVORA_STORAGE_URL must never
    # override what the user just typed.
    if args.url_file:
        path = Path(args.url_file).expanduser()
        try:
            return path.read_text(encoding="utf-8-sig").strip()
        except OSError as exc:
            _log(f"could not read the URL file: {exc.__class__.__name__}")
            raise SystemExit(2) from exc

    if args.stdin:
        return (_read_stdin_line() or "").strip()

    # Documented CI/automation path when no explicit flag is given. Never
    # printed.
    from_env = (os.environ.get("REVORA_STORAGE_URL") or "").strip()
    if from_env:
        return from_env

    # Interactive fallback when a human runs the module directly.
    if sys.stdin is not None and sys.stdin.isatty():
        # Say what is being asked and why BEFORE the hidden prompt, so the
        # operator never has to guess which value goes here.
        _log("Revora needs the connection URL of your PREVIOUS PostgreSQL database.")
        _log("It is used to copy your existing administrator and user accounts,")
        _log("repositories, reviews, analysis history, chat data and platform")
        _log("settings into local storage. The source database is opened read-only.")
        _log("Illustrative format (do not paste into chat or logs):")
        _log("  postgresql+asyncpg://USERNAME:PASSWORD@HOST:5432/DATABASE_NAME")
        _log("Where to find it: a backup of your previous backend/.env, your")
        _log("deployment configuration, or your previous PostgreSQL settings.")
        _log("Press Enter without typing a value to cancel safely.")
        try:
            return getpass.getpass("Previous PostgreSQL URL (input hidden): ").strip()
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


def _migration_failure_footer() -> None:
    """Truthful post-failure facts: what changed, what is kept, what to do.

    The exception message above already names the failed stage and whether any
    destination write happened; this footer covers the rest.
    """
    _log("the source database was opened read-only and was not modified")
    try:
        backups = storage_state.list_backups(limit=1)
    except Exception:
        backups = []
    if backups:
        _log("existing local backups are preserved (most recent: " + str(backups[0].get("name")) + ")")
    else:
        _log("no local backups existed yet; nothing was written that needs one")
    _log("retrying is safe: the migration resumes from its checkpoint when one exists")
    _log("to retry: run the launcher again, or python -m app.storage.cli migrate-from-postgres --stdin")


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
        if step in STAGE_LABELS:
            _log(STAGE_LABELS[step])
            return
        label = STEP_LABELS.get(step, step)
        _log(f"exported {count} {label}")

    try:
        result = asyncio.run(
            json_pg_migrate.import_from_postgres(url, progress=progress)
        )
    except json_pg_migrate.MigrationError as exc:
        _log(f"migration failed: {exc}")
        _migration_failure_footer()
        return 1
    except KeyboardInterrupt:
        _log("interrupted — progress is saved and the migration can be resumed")
        _migration_failure_footer()
        return 1
    except Exception as exc:  # driver/auth/timeout errors
        _log(
            "migration failed: "
            + storage_state.sanitize_error(str(exc), url)
        )
        _migration_failure_footer()
        return 1

    if result.backed_up_to:
        _log(f"backup written to {result.backed_up_to}")
    for warning in result.warnings:
        _log(f"warning: {warning}")
    _log("switched active storage backend to local JSON")

    # One machine-readable line for the launcher's success summary.
    print(SUMMARY_PREFIX + json.dumps(_summary(result.counts), sort_keys=True), flush=True)
    return 0


def cmd_migrate_to_postgres(args: argparse.Namespace) -> int:
    """Copy the complete local workspace into the configured PostgreSQL.

    The destination URL comes from ``DATABASE_URL`` (environment or
    ``backend/.env``), never from argv: a command line is visible to other
    users through the process list.
    """
    from app.core.config import settings

    url = (getattr(settings, "DATABASE_URL", "") or "").strip()
    if not url:
        _log("DATABASE_URL is not configured; set it in backend/.env first")
        return 2

    hint = storage_state.describe_connection(url)
    _log(f"copying local data into {hint.get('host')}:{hint.get('port')}/{hint.get('database')}")
    _log("existing rows are reconciled by updated_at; nothing is deleted")

    try:
        result = asyncio.run(
            json_pg_migrate.migrate_sqlite_to_postgres(
                conflict_policy=args.conflict_policy,
                allow_unresolved=args.allow_unresolved,
            )
        )
    except json_pg_migrate.MigrationError as exc:
        _log(f"migration failed: {exc}")
        return 1
    except Exception as exc:  # includes RelationalMigrationError
        _log("migration failed: " + storage_state.sanitize_error(str(exc), url))
        return 1

    if result.backed_up_to:
        _log(f"backup written to {result.backed_up_to}")
    for warning in result.warnings:
        _log(f"warning: {warning}")
    _log("switched active storage backend to PostgreSQL")
    print(SUMMARY_PREFIX + json.dumps(_summary(result.counts), sort_keys=True), flush=True)
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    mode = storage_state.detect_mode()
    payload = mode.to_payload()
    payload["backups"] = storage_state.list_backups(limit=5)
    print(json.dumps(payload, indent=2, sort_keys=True))
    return 0


async def _schema_report(*, apply: bool) -> dict:
    """Inspect (and optionally upgrade) the active database's schema."""
    from sqlalchemy.ext.asyncio import create_async_engine

    from app.db import schema_sync

    url = storage_state.configured_database_url()
    if not url:
        from app.storage.local_workspace_store import local_database_url

        url = local_database_url()

    engine = create_async_engine(url)
    try:
        if apply and engine.dialect.name == schema_sync.SQLITE:
            report = await schema_sync.sync_sqlite_schema(
                engine, backup_dir=str(storage_state.local_data_dir() / "backups")
            )
        else:
            report = await schema_sync.inspect_database(engine, refresh=True)
        payload = report.to_payload()
        probe = await schema_sync.probe_essential_queries(engine)
        payload["essential_queries"] = probe.to_payload()
        if engine.dialect.name == schema_sync.POSTGRESQL:
            payload["migrations"] = await schema_sync.postgres_revisions(engine)
        return payload
    finally:
        await engine.dispose()


def cmd_schema(args: argparse.Namespace) -> int:
    """``python -m app.storage.cli schema [--apply]``.

    Prints the drift between the database and the models this checkout runs,
    plus the result of the representative application reads. Safe by default:
    without ``--apply`` nothing is written. ``--apply`` performs the additive
    SQLite upgrade (columns and indexes); it never drops or rewrites.
    """
    import asyncio

    payload = asyncio.run(_schema_report(apply=bool(getattr(args, "apply", False))))
    print(json.dumps(payload, indent=2, sort_keys=True))
    return 0 if payload.get("ok") else 1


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

    upgrade = sub.add_parser(
        "migrate-to-postgres",
        help="Copy the local SQLite/JSON workspace into the configured PostgreSQL.",
    )
    upgrade.add_argument(
        "--conflict-policy",
        choices=("source_wins", "fail", "merge"),
        default="source_wins",
        help=(
            "source_wins (default) reconciles a row present on both sides by "
            "updated_at and keeps the newer value; fail stops on the first "
            "differing row; merge keeps the destination row and reports it."
        ),
    )
    upgrade.add_argument(
        "--allow-unresolved",
        action="store_true",
        help=(
            "Keep the destination row when both sides hold different values and "
            "no timestamp can order them, instead of stopping the copy."
        ),
    )
    upgrade.set_defaults(func=cmd_migrate_to_postgres)

    status = sub.add_parser("status", help="Print the current storage mode as JSON.")
    status.set_defaults(func=cmd_status)

    schema = sub.add_parser(
        "schema",
        help="Report schema drift between the database and this version, or repair it.",
    )
    schema.add_argument(
        "--apply",
        action="store_true",
        help=(
            "Upgrade an embedded SQLite database additively (missing columns and "
            "indexes). PostgreSQL is never altered here; run alembic instead."
        ),
    )
    schema.set_defaults(func=cmd_schema)
    return parser


def main(argv: list[str] | None = None) -> int:
    global json_pg_migrate, storage_state

    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        json_pg_migrate, storage_state = _import_storage_modules()
    except Exception:
        # Settings validates at import. Never echo the exception: it can contain
        # field values. The operator gets one safe, actionable instruction.
        print(_configuration_guidance(), file=sys.stderr)
        return 3
    handler: Callable[[argparse.Namespace], int] = args.func
    return handler(args)


if __name__ == "__main__":
    raise SystemExit(main())
