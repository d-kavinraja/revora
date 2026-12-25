"""Provisioning / recovery CLI for the /admin control center.

Run from the backend directory:
    python scripts/admin_cli.py <command>

Commands:
    list                    List administrators (usernames/status only)
    create [username]       Create an admin (username/password from
                            ADMIN_BOOTSTRAP_USERNAME / ADMIN_BOOTSTRAP_PASSWORD
                            env vars or interactive prompt)
    reset-password [user]   Reset a password (revokes that admin's sessions);
                            prompts to select the account when omitted
    set-password <username> Rotate password and revoke all sessions
    recovery-token [user]   Mint a one-time browser recovery code
    delete [user]           Delete an admin account (typed confirmations)
    deactivate <username>   Disable the admin and revoke all sessions
    activate <username>     Re-enable the admin and clear the lockout
    cleanup                 Purge expired/revoked admin sessions
    maintenance off         Headless recovery: disable maintenance mode

Secrets are read from env vars or a hidden prompt — never from argv —
and are never echoed. Passwords must satisfy the same rules as first-run
setup. Write operations announce the selected storage backend and, for a
PostgreSQL target, require typing the database name to confirm. Every
mutation writes an audit_logs row (actor_type="system").
"""

import argparse
import asyncio
import getpass
import logging
import os
import sys
from datetime import UTC, datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sqlalchemy import delete, func, select

from app.core.config import settings
from app.db.session import AsyncSessionLocal
from app.models.admin import AdminSession, AdminUser
from app.models.platform import PlatformSetting
from app.services import admin_auth, admin_recovery
from app.services.admin_audit import admin_audit
from app.services.setup import (
    SETUP_MARKER_KEY,
    SetupValidationError,
    validate_credentials,
    validate_new_password,
)
from app.storage import storage_state
from app.storage.local_workspace_store import local_database_url

logging.basicConfig(level=logging.INFO, format="%(message)s")
# The engine echoes statements in development; the CLI's own lines are the
# operator interface, and SQL chatter only obscures (or risks leaking) them.
logging.getLogger("sqlalchemy.engine").setLevel(logging.WARNING)
logger = logging.getLogger("admin_cli")


def _read_new_password(env_var: str) -> str:
    env_value = os.environ.get(env_var)
    if env_value:
        password = env_value
    else:
        first = getpass.getpass("New admin password: ")
        if not first:
            raise SystemExit("Aborted: empty password.")
        second = getpass.getpass("Confirm password: ")
        if first != second:
            raise SystemExit("Aborted: passwords do not match.")
        password = first
    try:
        validate_new_password(password, password)
    except SetupValidationError as exc:
        raise SystemExit(f"Aborted: {exc.message}") from exc
    return password


def _prompt_line(prompt: str) -> str:
    try:
        return input(prompt)
    except (EOFError, KeyboardInterrupt):
        raise SystemExit("Aborted by operator.") from None


def _storage_identity() -> tuple[str, str, bool]:
    """(label, safe identity, is_local_workspace) for the configured database.

    Mirrors the application's own selection: an empty or SQLite
    ``DATABASE_URL`` means the embedded local workspace database; anything
    else is the PostgreSQL server described by host/port/database only.
    """
    raw = (getattr(settings, "DATABASE_URL", "") or "").strip()
    if not raw:
        return "Local SQLite workspace", local_database_url(), True
    if raw.startswith("sqlite"):
        # An explicit SQLite file: name it exactly (it has no credentials).
        return "Local SQLite workspace", raw, True
    hint = storage_state.describe_connection(raw)
    identity = f"{hint.get('host')}:{hint.get('port')}/{hint.get('database')}"
    return "PostgreSQL (DATABASE_URL configured)", identity, False


def _announce_database() -> tuple[str, bool]:
    label, identity, is_local = _storage_identity()
    logger.info("Storage: %s (%s)", label, identity)
    return identity, is_local


def _confirm_database_for_write(action: str) -> None:
    """Announce the target database; confirm by name when it is not local."""
    _, identity, is_local = _storage_identity()
    _announce_database()
    if is_local:
        return
    hint = storage_state.describe_connection(
        (getattr(settings, "DATABASE_URL", "") or "").strip()
    )
    database_name = str(hint.get("database") or "")
    typed = _prompt_line(
        f"Type the database name '{database_name}' to confirm {action}: "
    ).strip()
    if typed != database_name:
        raise SystemExit("Aborted: database confirmation did not match.")


async def _ensure_database_ready(db) -> None:
    """Refuse to guess when the configured database cannot be inspected."""
    try:
        await db.scalar(select(func.count()).select_from(AdminUser))
    except Exception as exc:  # driver errors may embed the DSN — keep the type only
        await db.rollback()
        raise SystemExit(
            "Aborted: the configured database is unavailable or its schema is "
            f"not prepared ({exc.__class__.__name__}). Start Revora once with "
            "the launcher (it prepares the schema) or run alembic upgrade head "
            "for PostgreSQL, then retry."
        ) from None


async def _list_admins(db) -> list[AdminUser]:
    result = await db.execute(
        select(AdminUser).order_by(AdminUser.created_at, AdminUser.username)
    )
    return list(result.scalars().all())


def _admin_status(admin: AdminUser) -> str:
    if not admin.is_active:
        return "Disabled"
    locked_until = admin.locked_until
    if locked_until is not None:
        from app.core.deps_admin import _as_utc

        if _as_utc(locked_until) > datetime.now(UTC):
            return f"Locked until {_as_utc(locked_until).isoformat()}"
    return "Active"


def _print_admins(admins: list[AdminUser]) -> None:
    logger.info("Revora Administrators")
    for admin in admins:
        logger.info("")
        logger.info("Username: %s", admin.username)
        logger.info("Status: %s", _admin_status(admin))
        logger.info("Created: %s", admin.created_at or "-")


async def _select_admin(db, username: str | None) -> AdminUser:
    """Resolve an admin by argument, or prompt with a numbered list."""
    if username:
        return await _require_admin(db, username)
    admins = await _list_admins(db)
    if not admins:
        raise SystemExit(
            "No administrator accounts exist. First-run setup is required: "
            "start Revora and open /setup, or run: "
            "python scripts/admin_cli.py create"
        )
    logger.info("Revora Administrators")
    for index, admin in enumerate(admins, start=1):
        logger.info("  %d) %s (%s)", index, admin.username, _admin_status(admin))
    choice = _prompt_line("Select an administrator (number or username): ").strip()
    if choice.isdigit() and 1 <= int(choice) <= len(admins):
        return admins[int(choice) - 1]
    return await _require_admin(db, choice)


async def _repair_setup_marker(
    db, admin: AdminUser, *, replace_existing: bool
) -> None:
    """Ensure the first-run marker reflects reality after a CLI create."""
    result = await db.execute(
        select(PlatformSetting).where(PlatformSetting.key == SETUP_MARKER_KEY)
    )
    row = result.scalars().first()
    now_iso = datetime.now(UTC).isoformat()
    if row is None:
        db.add(
            PlatformSetting(
                key=SETUP_MARKER_KEY,
                value={"completed_at": now_iso, "username": admin.username},
                updated_by=admin.id,
                version=1,
            )
        )
    elif replace_existing:
        row.value = {"completed_at": now_iso, "username": admin.username}
        row.updated_by = admin.id
        row.version = int(row.version or 1) + 1


async def _clear_or_repair_setup_marker(
    db, deleted: AdminUser, remaining: list[AdminUser]
) -> None:
    """After a deletion the marker must never claim a missing admin exists."""
    result = await db.execute(
        select(PlatformSetting).where(PlatformSetting.key == SETUP_MARKER_KEY)
    )
    row = result.scalars().first()
    if row is None:
        return
    if not remaining:
        # Last administrator gone: setup_required again, marker removed.
        await db.delete(row)
        return
    value = row.value if isinstance(row.value, dict) else {}
    if row.updated_by == deleted.id or value.get("username") == deleted.username:
        successor = remaining[0]
        row.value = {
            "completed_at": datetime.now(UTC).isoformat(),
            "username": successor.username,
        }
        row.updated_by = successor.id
        row.version = int(row.version or 1) + 1


async def _create(args: argparse.Namespace) -> None:
    username = (
        args.username or os.environ.get("ADMIN_BOOTSTRAP_USERNAME") or ""
    ).strip()
    if not username:
        username = input("Admin username: ").strip()
    if not username:
        raise SystemExit("Aborted: username is required.")

    password_hash = os.environ.get("ADMIN_BOOTSTRAP_PASSWORD_HASH") or None
    password = None
    if not password_hash:
        password = os.environ.get("ADMIN_BOOTSTRAP_PASSWORD") or None
        if not password:
            password = _read_new_password("ADMIN_BOOTSTRAP_PASSWORD")
        try:
            username = validate_credentials(username, password, password)
        except SetupValidationError as exc:
            raise SystemExit(f"Aborted: {exc.message}") from exc

    _confirm_database_for_write("creating an administrator")
    async with AsyncSessionLocal() as db:
        await _ensure_database_ready(db)
        existing_admins = await _list_admins(db)
        if existing_admins:
            answer = _prompt_line(
                "An administrator already exists. Type \"yes\" to create another "
                "account: "
            ).strip().lower()
            if answer != "yes":
                raise SystemExit("Aborted: no confirmation given.")
        existing = await admin_auth.get_admin_by_username(db, username)
        if existing is not None:
            raise SystemExit(f"Aborted: admin '{username}' already exists.")
        admin = await admin_auth.provision_admin(
            db,
            username=username,
            password=password,
            password_hash=password_hash,
        )
        await _repair_setup_marker(
            db, admin, replace_existing=not existing_admins
        )
        await admin_audit(
            db,
            action="admin.bootstrap",
            entity_type="admin_user",
            entity_id=str(admin.id),
            actor_id="cli",
            details={"source": "cli"},
            commit=False,
        )
        await db.commit()
        logger.info("Admin '%s' created.", admin.username)


async def _set_password(args: argparse.Namespace) -> None:
    _confirm_database_for_write("resetting an administrator password")
    async with AsyncSessionLocal() as db:
        await _ensure_database_ready(db)
        admin = await _select_admin(db, args.username)
        new_password = _read_new_password("ADMIN_NEW_PASSWORD")
        await admin_auth.set_admin_password(db, admin, new_password)
        await admin_audit(
            db,
            action="admin.set_password",
            entity_type="admin_user",
            entity_id=str(admin.id),
            actor_id="cli",
        )
        logger.info(
            "Password reset for '%s'; all prior sessions revoked.", admin.username
        )


async def _delete(args: argparse.Namespace) -> None:
    _confirm_database_for_write("deleting an administrator")
    async with AsyncSessionLocal() as db:
        await _ensure_database_ready(db)
        admin = await _select_admin(db, args.username)
        remaining_before = await _list_admins(db)
        remaining = [item for item in remaining_before if item.id != admin.id]

        logger.info("")
        logger.info("You are about to delete administrator '%s'.", admin.username)
        logger.info("- All of this account's sessions are invalidated immediately.")
        logger.info("- The account cannot be restored; create it again afterwards if needed.")
        if remaining:
            logger.info("- %d other administrator account(s) remain usable.", len(remaining))
        else:
            logger.info(
                "- This is the last administrator: removing it returns the "
                "installation to first-run setup (/setup)."
            )
        logger.info("")

        typed = _prompt_line(
            f"Type the username '{admin.username}' to confirm deletion: "
        ).strip()
        if admin_auth.normalize_username(typed) != admin.username:
            raise SystemExit("Aborted: username confirmation did not match.")
        typed_delete = _prompt_line("Type DELETE to confirm: ").strip()
        if typed_delete != "DELETE":
            raise SystemExit("Aborted: DELETE confirmation did not match.")

        await db.execute(
            delete(AdminSession).where(AdminSession.admin_id == admin.id)
        )
        deleted_id = admin.id
        deleted_username = admin.username
        await db.delete(admin)
        await db.flush()
        snapshot = type(
            "DeletedAdmin", (), {"id": deleted_id, "username": deleted_username}
        )()
        await _clear_or_repair_setup_marker(db, snapshot, remaining)  # type: ignore[arg-type]
        await admin_audit(
            db,
            action="admin.deleted",
            entity_type="admin_user",
            entity_id=str(deleted_id),
            actor_id="cli",
            details={
                "source": "cli",
                "admins_remaining": len(remaining),
                "deleted_username": deleted_username,
            },
            commit=False,
        )
        await db.commit()
        logger.info("Administrator '%s' deleted.", deleted_username)
        if not remaining:
            logger.info(
                "No administrator remains: start Revora and open /setup to "
                "create the replacement account."
            )


async def _recovery_token(args: argparse.Namespace) -> None:
    _confirm_database_for_write("issuing a browser recovery code")
    async with AsyncSessionLocal() as db:
        await _ensure_database_ready(db)
        admin = await _select_admin(db, args.username)
        raw_token, expires_at = await admin_recovery.issue_recovery_token(db, admin)
    logger.info("")
    logger.info("Recovery code for '%s' (shown once): %s", admin.username, raw_token)
    logger.info("Expires: %s (single use)", expires_at.isoformat())
    logger.info(
        "Open the local recovery page (/recover), enter this code and a new "
        "password. Existing sessions for the account are revoked when it is used."
    )


async def _set_active(args: argparse.Namespace, *, active: bool) -> None:
    async with AsyncSessionLocal() as db:
        admin = await _require_admin(db, args.username)
        try:
            await admin_auth.set_admin_active(db, admin, active=active)
        except admin_auth.LastActiveAdminError as exc:
            raise SystemExit(f"Aborted: {exc}.") from exc
        state = "activated" if active else "deactivated (sessions revoked)"
        logger.info("Admin '%s' %s.", admin.username, state)


async def _list(_: argparse.Namespace) -> None:
    _announce_database()
    async with AsyncSessionLocal() as db:
        await _ensure_database_ready(db)
        admins = await _list_admins(db)
        if not admins:
            logger.info("Revora Administrators")
            logger.info("")
            logger.info("No administrator accounts exist. First-run setup is required.")
            logger.info(
                "Start Revora and open /setup, or run: "
                "python scripts/admin_cli.py create"
            )
            return
        _print_admins(admins)


async def _cleanup(_: argparse.Namespace) -> None:
    async with AsyncSessionLocal() as db:
        purged = await admin_auth.purge_stale_sessions(db)
        await admin_audit(
            db,
            action="admin.sessions_purged",
            entity_type="admin_session",
            entity_id="all",
            actor_id="cli",
            details={"purged": purged},
            commit=False,
        )
        await db.commit()
        logger.info("Purged %d stale admin session(s).", purged)


async def _maintenance_off(_: argparse.Namespace) -> None:
    """Headless recovery: disable maintenance mode without the admin UI."""
    now_iso = datetime.now(UTC).isoformat()
    async with AsyncSessionLocal() as db:
        result = await db.execute(
            select(PlatformSetting).where(PlatformSetting.key == "maintenance")
        )
        row = result.scalars().first()
        if row is None:
            row = PlatformSetting(
                key="maintenance",
                value={
                    "enabled": False,
                    "changed_by": "cli",
                    "changed_at": now_iso,
                },
                version=1,
            )
            db.add(row)
        else:
            value = dict(row.value or {})
            value.update(
                {"enabled": False, "changed_by": "cli", "changed_at": now_iso}
            )
            row.value = value
            row.version = int(row.version or 1) + 1
        await admin_audit(
            db,
            action="admin.maintenance_disabled",
            entity_type="platform_setting",
            entity_id="maintenance",
            actor_id="cli",
            details={"source": "cli_recovery"},
            commit=False,
        )
        await db.commit()
        logger.info("Maintenance mode disabled.")


async def _require_admin(db, username: str) -> AdminUser:
    admin = await admin_auth.get_admin_by_username(db, username)
    if admin is None:
        raise SystemExit(f"Aborted: admin '{username}' not found.")
    return admin


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="admin_cli.py",
        description="Provision and recover /admin accounts (no secrets in argv).",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_create = sub.add_parser("create", help="Create an admin account")
    p_create.add_argument("username", nargs="?", default=None)
    p_create.set_defaults(func=_create)

    p_setpw = sub.add_parser(
        "set-password", help="Rotate password (revokes all sessions)"
    )
    p_setpw.add_argument("username")
    p_setpw.set_defaults(func=_set_password)

    p_reset = sub.add_parser(
        "reset-password",
        help="Reset an admin password (promptly selects the account)",
    )
    p_reset.add_argument("username", nargs="?", default=None)
    p_reset.set_defaults(func=_set_password)

    p_delete = sub.add_parser(
        "delete", help="Delete an admin account (typed confirmations)"
    )
    p_delete.add_argument("username", nargs="?", default=None)
    p_delete.set_defaults(func=_delete)

    p_recovery = sub.add_parser(
        "recovery-token",
        help="Mint a one-time browser recovery code (shown once)",
    )
    p_recovery.add_argument("username", nargs="?", default=None)
    p_recovery.set_defaults(func=_recovery_token)

    p_deactivate = sub.add_parser(
        "deactivate", help="Disable an admin (revokes all sessions)"
    )
    p_deactivate.add_argument("username")
    p_deactivate.set_defaults(func=lambda a: _set_active(a, active=False))

    p_activate = sub.add_parser("activate", help="Re-enable an admin, clear lockout")
    p_activate.add_argument("username")
    p_activate.set_defaults(func=lambda a: _set_active(a, active=True))

    p_list = sub.add_parser("list", help="List admins")
    p_list.set_defaults(func=_list)

    p_cleanup = sub.add_parser("cleanup", help="Purge stale admin sessions")
    p_cleanup.set_defaults(func=_cleanup)

    p_maint = sub.add_parser(
        "maintenance", help="Maintenance-mode recovery (headless)"
    )
    p_maint.add_argument("action", choices=["off"])
    p_maint.set_defaults(func=_maintenance_off)

    return parser


async def _run_command(args: argparse.Namespace) -> None:
    try:
        await args.func(args)
    finally:
        # SQLAlchemy's aiosqlite worker thread is non-daemon in some
        # environments; dispose the engine so the CLI process exits naturally.
        from app.db.session import get_engine_and_sessionmaker

        engine, _ = await get_engine_and_sessionmaker()
        await engine.dispose()


def main() -> None:
    args = build_parser().parse_args()
    asyncio.run(_run_command(args))


if __name__ == "__main__":
    main()
