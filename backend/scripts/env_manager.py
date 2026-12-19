#!/usr/bin/env python
"""Operator CLI for the two environment files the Admin Portal edits.

The portal deliberately cannot touch the internal keys or roll a file back, so
those two jobs live here, in a terminal, next to the files:

    python scripts/env_manager.py show
    python scripts/env_manager.py backups --target backend
    python scripts/env_manager.py restore --target backend
    python scripts/env_manager.py rotate-key --key JWT_SECRET_KEY
    python scripts/env_manager.py doctor

``restore`` and ``rotate-key`` always write a backup first, so the operation is
itself reversible. ``doctor`` runs the interactive recovery flow from
``bootstrap_env.py`` (the same one the launchers use when a key is missing).

Values are never printed: ``show`` reports presence and shape only.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_DIR.parent
FRONTEND_DIR = REPO_ROOT / "frontend"

if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from bootstrap_env import (
    generate_fernet_key,
    generate_secret_key,
    local_workspace_dir,
)

from app.core.env_files import (
    EnvFileError,
    atomic_write_env,
    parse_env_text,
    read_env_file,
    replace_assignment,
)
from app.core.env_registry import (
    validate_encryption_key,
    validate_jwt_key,
)

TARGETS = {
    "backend": BACKEND_DIR / ".env",
    "frontend": FRONTEND_DIR / ".env.local",
}
ROTATABLE = ("SECRET_KEY", "JWT_SECRET_KEY")


def env_path(target: str) -> Path:
    try:
        return TARGETS[target]
    except KeyError:
        raise SystemExit(f"Unknown target '{target}'. Use one of: {', '.join(TARGETS)}.")


def backup_dir(target: str) -> Path:
    values = {}
    try:
        values = read_env_file(env_path(target)).values()
    except EnvFileError:
        pass
    root = local_workspace_dir(values) / "backups" / "env" / target
    root.mkdir(parents=True, exist_ok=True)
    return root


def command_show(args: argparse.Namespace) -> int:
    for target in [args.target] if args.target else list(TARGETS):
        path = env_path(target)
        print(f"{target}: {path}")
        try:
            document = read_env_file(path)
        except EnvFileError as exc:
            print(f"  unreadable: {exc}")
            continue
        values = document.values()
        if document.duplicate_keys:
            print(f"  duplicate keys: {', '.join(document.duplicate_keys)}")
        for key in ("SECRET_KEY", "JWT_SECRET_KEY", "ENCRYPTION_KEY"):
            if key not in values:
                continue
            configured = "set" if values[key].strip() else "empty"
            print(f"  {key}: {configured} ({len(values[key])} characters)")
        print(f"  variables present: {len(values)}")
        if not args.target:
            print()
    return 0


def command_backups(args: argparse.Namespace) -> int:
    for target in [args.target] if args.target else list(TARGETS):
        print(f"{target}: {backup_dir(target)}")
        entries = sorted(backup_dir(target).glob("*.bak"), key=lambda item: item.name, reverse=True)
        if not entries:
            print("  no backups yet")
            continue
        for entry in entries:
            print(f"  {entry.name}  {entry.stat().st_size} bytes")
    return 0


def _restore_bytes(target: str, name: str | None) -> int:
    path = env_path(target)
    directory = backup_dir(target)
    entries = sorted(directory.glob("*.bak"), key=lambda item: item.name, reverse=True)
    if not entries:
        print(f"No backup exists for {target}. Nothing was changed.")
        return 2
    chosen = entries[0]
    if name:
        matches = [entry for entry in entries if entry.name == name]
        if not matches:
            print(f"Backup '{name}' was not found in {directory}. Nothing was changed.")
            return 2
        chosen = matches[0]
    try:
        text = chosen.read_text(encoding="utf-8")
        parse_env_text(text, chosen)
    except (OSError, UnicodeDecodeError, EnvFileError) as exc:
        print(f"Backup {chosen.name} cannot be used: {exc}")
        return 2
    try:
        expected = read_env_file(path).digest() if path.exists() else None
        atomic_write_env(path, text, expected_digest=expected, backup_dir=directory)
    except EnvFileError as exc:
        print(f"Restore failed: {exc}")
        return 1
    print(f"Restored {path.name} from {chosen.name}.")
    print("Restart Revora so the process reads the restored values.")
    return 0


def command_restore(args: argparse.Namespace) -> int:
    if not args.yes:
        print(
            f"This replaces {env_path(args.target)} with the newest backup (or --backup NAME).\n"
            "The current file is backed up first. Re-run with --yes to continue."
        )
        return 2
    return _restore_bytes(args.target, args.backup)


def _write_key(target: str, key: str, value: str) -> int:
    path = env_path(target)
    try:
        document = read_env_file(path)
        expected = document.digest()
        text = replace_assignment(document.text, key, value)
        atomic_write_env(path, text, expected_digest=expected, backup_dir=backup_dir(target))
    except EnvFileError as exc:
        print(f"{key} was not changed: {exc}")
        return 1
    print(f"Rotated {key} in {path.name}. The previous file is backed up.")
    return 0


def command_rotate_key(args: argparse.Namespace) -> int:
    key = args.key
    if key not in (*ROTATABLE, "ENCRYPTION_KEY"):
        print(f"{key} is not a key this command rotates. Use one of: {', '.join((*ROTATABLE, 'ENCRYPTION_KEY'))}.")
        return 2
    if key == "ENCRYPTION_KEY" and not args.allow_credential_loss:
        print(
            "ENCRYPTION_KEY encrypts stored provider API keys. Rotating it makes every stored\n"
            "credential unreadable; they must be entered again. Re-run with\n"
            "--allow-credential-loss after deleting or re-entering those credentials."
        )
        return 2
    if not args.yes:
        consequence = (
            "Every existing user session becomes invalid."
            if key in ROTATABLE
            else "Every stored provider credential becomes unreadable."
        )
        print(f"Rotate {key}? {consequence}\nRe-run with --yes to continue.")
        return 2

    if key == "SECRET_KEY":
        value = generate_secret_key()
    elif key == "JWT_SECRET_KEY":
        value = generate_secret_key()
        problem = validate_jwt_key(value)
        if problem:
            print(f"Generated key failed validation: {problem}")
            return 1
    else:
        value = generate_fernet_key()
        problem = validate_encryption_key(value)
        if problem:
            print(f"Generated key failed validation: {problem}")
            return 1

    code = _write_key("backend", key, value)
    if code == 0:
        print("Restart Revora so the new key is loaded. Existing credentials/sessions need attention as described above.")
    return code


def command_check(args: argparse.Namespace) -> int:
    report = {}
    for target, path in TARGETS.items():
        try:
            document = read_env_file(path)
            report[target] = {
                "path": str(path),
                "exists": True,
                "variables": len(document.values()),
                "duplicate_keys": list(document.duplicate_keys),
                "has_internal_keys": all(
                    document.values().get(key, "").strip()
                    for key in ("SECRET_KEY", "JWT_SECRET_KEY", "ENCRYPTION_KEY")
                )
                if target == "backend"
                else None,
            }
        except EnvFileError as exc:
            report[target] = {"path": str(path), "exists": False, "error": str(exc)}
    print(json.dumps(report, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Manage backend/.env and frontend/.env.local.")
    sub = parser.add_subparsers(dest="command", required=True)

    show = sub.add_parser("show", help="Report which internal keys are set (never their values).")
    show.add_argument("--target", choices=list(TARGETS))
    show.set_defaults(func=command_show)

    backups = sub.add_parser("backups", help="List the automatic backups.")
    backups.add_argument("--target", choices=list(TARGETS))
    backups.set_defaults(func=command_backups)

    restore = sub.add_parser("restore", help="Restore a file from its newest (or a named) backup.")
    restore.add_argument("--target", required=True, choices=list(TARGETS))
    restore.add_argument("--backup", help="Backup file name, e.g. .env.20260101T000000Z.bak")
    restore.add_argument("--yes", action="store_true", help="Skip the confirmation prompt.")
    restore.set_defaults(func=command_restore)

    rotate = sub.add_parser("rotate-key", help="Generate a new internal key.")
    rotate.add_argument("--key", required=True, choices=[*ROTATABLE, "ENCRYPTION_KEY"])
    rotate.add_argument("--yes", action="store_true")
    rotate.add_argument(
        "--allow-credential-loss",
        action="store_true",
        help="Required before rotating ENCRYPTION_KEY.",
    )
    rotate.set_defaults(func=command_rotate_key)

    check = sub.add_parser("check", help="Machine-readable JSON summary for scripts.")
    check.set_defaults(func=command_check)

    doctor = sub.add_parser(
        "doctor",
        help=(
            "Interactively recover or replace missing security keys (terminal "
            "only; never generates over existing encrypted data)."
        ),
    )
    doctor.set_defaults(func=command_doctor)

    return parser


def command_doctor(args: argparse.Namespace) -> int:
    # One implementation: the same repair flow the launchers invoke. Imported
    # lazily so `show`/`check` keep working even if the script moves.
    import bootstrap_env

    return int(bootstrap_env.main(["--repair"]))


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
