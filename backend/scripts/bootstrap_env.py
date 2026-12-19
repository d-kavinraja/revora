#!/usr/bin/env python
"""Create, repair and upgrade the local Revora environment files.

Run by ``run.ps1`` / ``run.sh`` before the backend starts (and safe to run by
hand). It is idempotent and never destructive:

1. ``backend/.env`` and ``frontend/.env.local`` are created from their
   ``.env.example`` templates, byte-for-byte, only when absent.
2. Template variables added by a newer Revora release are appended with the
   template's default value. Existing values, comments, ordering and custom
   variables are preserved; nothing is ever overwritten or removed.
3. The three mandatory internal keys are generated only on a **genuinely
   fresh** installation. On an existing installation a missing key must be
   recovered or explicitly replaced:

   * ``ENCRYPTION_KEY`` is never generated over existing data. The original
     key is requested through hidden input and proven against real ciphertext
     (local SQLite, or the configured PostgreSQL) before it is used. A key
     that cannot be verified is never accepted as "the original".
   * ``JWT_SECRET_KEY`` signs user sessions. A missing value requires the
     original or an explicit, default-No confirmation before a replacement is
     generated.
   * ``SECRET_KEY`` is required by ``Settings`` but has no runtime consumer in
     this release; it is reserved. It follows the same explicit-confirmation
     rule so a replacement is never silent.

Nothing is written until every required decision has been made and every
candidate value has passed validation. A blocked run leaves the file byte-for-
byte unchanged and creates no new backup.

Secret values are never printed. ``--json`` emits a machine-readable report of
*what changed by name* and *what still needs an operator*, which the launchers
consume instead of matching human-readable text.

Exit codes: 0 success, 2 an operator action is required (recovery, an invalid
existing value, or an unwritable file).
"""

from __future__ import annotations

import argparse
import getpass
import json
import os
import secrets
import sqlite3
import sys
from dataclasses import dataclass, field
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_DIR.parent
FRONTEND_DIR = REPO_ROOT / "frontend"

if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.env_files import (
    SYNC_MARKER,
    EnvFileError,
    append_block,
    atomic_write_env,
    build_template_sync_block,
    copy_template,
    format_value,
    parse_env_text,
    read_env_file,
    replace_assignment,
)
from app.core.env_registry import (
    BACKEND_TEMPLATE_KEYS,
    FRONTEND_TEMPLATE_KEYS,
    validate_encryption_key,
    validate_jwt_key,
)

GENERATED_KEYS = ("SECRET_KEY", "JWT_SECRET_KEY", "ENCRYPTION_KEY")

#: Reasons reported by :func:`detect_install_evidence`. Stable strings so the
#: launchers and tests never depend on prose.
EVIDENCE_LOCAL_DATA = "local-data"
EVIDENCE_ENV_BACKUP = "env-backup"
EVIDENCE_DATABASE_URL = "database-url"
EVIDENCE_CONFIGURED_KEYS = "configured-keys"
EVIDENCE_STORAGE_STATE = "storage-state"

#: Refuse to claim a key was verified when the only check is its shape.
VERIFICATION_LOCAL = "local-ciphertext"
VERIFICATION_POSTGRES = "postgresql-ciphertext"
VERIFICATION_DEFERRED = "deferred-to-migration"
VERIFICATION_NONE = "format-only"


@dataclass
class FileReport:
    path: str
    created: bool = False
    generated_keys: list[str] = field(default_factory=list)
    restored_keys: list[str] = field(default_factory=list)
    confirmed_keys: list[str] = field(default_factory=list)
    added_keys: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    changed: bool = False
    blocked: bool = False
    install: str = "fresh"
    evidence: list[str] = field(default_factory=list)
    recovery_required: list[str] = field(default_factory=list)
    verification: dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict[str, object]:
        return {
            "path": self.path,
            "created": self.created,
            "generated_keys": self.generated_keys,
            "restored_keys": self.restored_keys,
            "confirmed_keys": self.confirmed_keys,
            "added_keys": self.added_keys,
            "changed": self.changed,
            "blocked": self.blocked,
            "install": self.install,
            "evidence": self.evidence,
            "recovery_required": self.recovery_required,
            "verification": self.verification,
            "problems": self.problems,
        }


@dataclass(frozen=True)
class InstallEvidence:
    """What this machine can prove about a pre-existing installation."""

    existing: bool
    local_data: bool
    postgres_backed: bool
    reasons: tuple[str, ...]


def generate_secret_key() -> str:
    # 32 random bytes -> 43 url-safe characters, matching the advice printed in
    # backend/.env.example and comfortably above HS256's 256-bit minimum.
    return secrets.token_urlsafe(32)


def generate_fernet_key() -> str:
    from cryptography.fernet import Fernet

    return Fernet.generate_key().decode("ascii")


def workspace_path(values: dict[str, str]) -> Path:
    """Resolve the local data directory without creating it.

    ``Settings`` requires the very keys this script is about to generate, so the
    path is resolved from the same inputs in the same order: the env file, then
    the ambient environment, then ``~/.revora/local-workspace``.
    """
    configured = (
        values.get("REVORA_LOCAL_DATA_DIR")
        or os.environ.get("REVORA_LOCAL_DATA_DIR")
        or ""
    ).strip()
    return (
        Path(configured).expanduser()
        if configured
        else Path.home() / ".revora" / "local-workspace"
    )


def local_workspace_dir(values: dict[str, str]) -> Path:
    root = workspace_path(values)
    root.mkdir(parents=True, exist_ok=True)
    try:
        root.chmod(0o700)
    except OSError:
        pass
    return root


def backup_dir_for(values: dict[str, str], target: str) -> Path:
    root = local_workspace_dir(values) / "backups" / "env" / target
    root.mkdir(parents=True, exist_ok=True)
    try:
        root.chmod(0o700)
    except OSError:
        pass
    return root


def _template_document(path: Path):
    return read_env_file(path, must_exist=True)


def _workspace_has_data(root: Path) -> bool:
    """True when this machine already has Revora records that may be encrypted."""
    if not root.is_dir():
        return False
    if (root / "storage_state.json").is_file() or (root / "revora.db").is_file():
        return True
    return any(
        (root / name).is_file()
        for name in (
            "users.json",
            "repositories.json",
            "providers_and_keys.json",
            "settings.json",
            "reviews.json",
            "github_repositories.json",
        )
    )


def _env_backups_exist(root: Path, target: str = "backend") -> bool:
    directory = root / "backups" / "env" / target
    if not directory.is_dir():
        return False
    try:
        return any(directory.glob("*.bak"))
    except OSError:
        return False


def _read_local_state(root: Path) -> dict[str, object]:
    path = root / "storage_state.json"
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _effective_value(values: dict[str, str], key: str) -> str:
    """The value the backend would actually load: process env wins over file."""
    if key in os.environ:
        return (os.environ.get(key) or "").strip()
    return (values.get(key) or "").strip()


def detect_install_evidence(values: dict[str, str]) -> InstallEvidence:
    """Classify the install without importing ``Settings`` or touching the disk.

    A single blank ``.env`` copied from the template is **not** evidence: a
    first run that crashed before generating keys must remain a first run. Real
    evidence is data, a previous key backup, a configured database, an already
    configured internal key, or a storage state recorded by the app.
    """
    root = workspace_path(values)
    reasons: list[str] = []

    local_data = _workspace_has_data(root)
    if local_data:
        reasons.append(EVIDENCE_LOCAL_DATA)

    if _env_backups_exist(root):
        reasons.append(EVIDENCE_ENV_BACKUP)

    database_url = (
        values.get("DATABASE_URL") or os.environ.get("DATABASE_URL") or ""
    ).strip()
    postgres_url = bool(database_url) and not database_url.startswith("sqlite")
    if database_url:
        reasons.append(EVIDENCE_DATABASE_URL)

    if any(_effective_value(values, key) for key in GENERATED_KEYS):
        reasons.append(EVIDENCE_CONFIGURED_KEYS)

    state = _read_local_state(root)
    if state.get("active_backend") or state.get("last_transition"):
        reasons.append(EVIDENCE_STORAGE_STATE)

    postgres_backed = postgres_url or state.get("active_backend") == "postgres"
    return InstallEvidence(
        existing=bool(reasons),
        local_data=local_data,
        postgres_backed=postgres_backed,
        reasons=tuple(reasons),
    )


def _encrypted_samples(root: Path) -> list[str]:
    """A few stored Fernet ciphertexts from the local database (never printed)."""
    database = root / "revora.db"
    if not database.is_file():
        return []
    samples: list[str] = []
    try:
        connection = sqlite3.connect(
            f"file:{database.as_posix()}?mode=ro", uri=True, timeout=10
        )
    except sqlite3.Error:
        return []
    try:
        tables = {
            row[0]
            for row in connection.execute(
                "select name from sqlite_master where type = 'table'"
            )
        }
        for table, column in (
            ("api_keys", "encrypted_key"),
            ("repositories", "local_path_encrypted"),
        ):
            if table not in tables:
                continue
            rows = connection.execute(
                f"select {column} from {table} where {column} is not null limit 5"
            ).fetchall()
            samples.extend(str(row[0]) for row in rows if row[0])
    except sqlite3.Error:
        return []
    finally:
        connection.close()
    return samples


def _key_can_decrypt_workspace(key: str, root: Path) -> bool | None:
    """True/False when samples exist to prove a candidate key; None when the
    workspace holds no encrypted values this check can prove against."""
    if validate_encryption_key(key):
        return False
    samples = _encrypted_samples(root)
    if not samples:
        return None
    from cryptography.fernet import Fernet

    cipher = Fernet(key.encode("utf-8"))
    for sample in samples:
        try:
            cipher.decrypt(sample.encode("utf-8"))
        except Exception:
            return False
    return True


def _probe_postgres(key: str, database_url: str) -> tuple[str, int]:
    """Probe the configured PostgreSQL read-only. Returns (verdict, checked).

    Raises ``RuntimeError`` with a sanitized message when the database cannot be
    reached, so the caller can fail closed instead of accepting a key it could
    not verify.
    """
    from app.storage import ciphertext_probe

    try:
        result = ciphertext_probe.probe_url(database_url, key)
    except ciphertext_probe.ProbeUnavailable as exc:
        raise RuntimeError(str(exc)) from None
    return result.verdict, result.checked


def _stdin_is_tty() -> bool:
    try:
        return bool(sys.stdin is not None and sys.stdin.isatty())
    except Exception:
        return False


def _confirm_replacement(key: str) -> bool:
    """Ask for an explicit, default-No confirmation before generating a key."""
    if key == "JWT_SECRET_KEY":
        consequence = (
            "Generating a replacement JWT_SECRET_KEY signs out every user session. "
            "No stored data is lost."
        )
    elif key == "SECRET_KEY":
        consequence = (
            "SECRET_KEY is required by the current Settings model but no runtime "
            "consumer uses it in this release; it is reserved. No data is affected."
        )
    else:  # pragma: no cover - ENCRYPTION_KEY never reaches this path
        consequence = "Generating a replacement affects stored data."
    print()
    print(consequence)
    print('A replacement is generated only when you type "yes" below; anything else aborts.')
    try:
        answer = input(f'Type "yes" to generate a replacement {key}: ')
    except (EOFError, KeyboardInterrupt):
        print()
        return False
    return answer.strip().lower() == "yes"


def _recover_encryption_key_interactively(
    values: dict[str, str], evidence: InstallEvidence
) -> tuple[str, str | None]:
    """Terminal recovery for a missing ENCRYPTION_KEY. Never generates a key.

    Returns ``("restore", key)`` or ``("abort", None)``. The candidate is
    entered hidden, validated as a Fernet key, and proven against real
    ciphertext where one is available. The explanation says why the key is
    required, where to recover it, and what pressing Enter does:

    * local SQLite samples are definitive;
    * otherwise the configured PostgreSQL is probed read-only;
    * when the database URL is not in the file (a migration is due), the key is
      accepted only with a clear notice that the pre-copy verification will
      decide, and that verification is mandatory.
    """
    root = workspace_path(values)
    database_url = (
        values.get("DATABASE_URL") or os.environ.get("DATABASE_URL") or ""
    ).strip()

    print()
    print("Revora detected an existing installation.")
    print()
    print("ENCRYPTION_KEY is missing from backend/.env.")
    print()
    print("ENCRYPTION_KEY:")
    print("  - Purpose: decrypts your existing encrypted provider credentials and")
    print("    stored repository paths.")
    print("  - A new key cannot replace it: values encrypted with the original key")
    print("    would become permanently unreadable. It is never generated here.")
    print()
    print("Where to recover it:")
    print("  - env backups under " + str(workspace_path(values) / "backups" / "env" / "backend"))
    print("  - another installation's backend/.env, if you copied this checkout")
    print()
    print("What happens on abort:")
    print("  Pressing Enter stops startup. Nothing is changed and no key is")
    print("  generated; the original key stays the only way in.")
    print()
    print('Type "backup" instead to read the key from a backup .env file.')
    print()

    for _attempt in range(3):
        try:
            answer = getpass.getpass("Enter ENCRYPTION_KEY (input hidden): ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return ("abort", None)
        if not answer:
            # Enter on its own: abort safely, change nothing.
            return ("abort", None)

        candidate: str | None = None
        if answer.lower() == "backup":
            try:
                backup_path = input("Path to the backup .env file: ").strip()
            except (EOFError, KeyboardInterrupt):
                print()
                return ("abort", None)
            if not backup_path:
                continue
            try:
                document = read_env_file(Path(backup_path).expanduser())
            except EnvFileError:
                print("That file could not be read as an env file.")
                continue
            if document is None:
                print("That file could not be read as an env file.")
                continue
            candidate = (document.values().get("ENCRYPTION_KEY") or "").strip()
            if not candidate:
                print("No ENCRYPTION_KEY was found in that file.")
                continue
        else:
            candidate = answer
            if (
                len(candidate) >= 2
                and candidate[0] == candidate[-1]
                and candidate[0] in "\"'"
            ):
                candidate = candidate[1:-1].strip()
                if not candidate:
                    return ("abort", None)

        if validate_encryption_key(candidate):
            print("That is not a valid Fernet encryption key. Try again.")
            continue

        verdict = _key_can_decrypt_workspace(candidate, root)
        if verdict is False:
            print(
                "That key cannot decrypt this workspace's existing encrypted "
                "data, so it is not the original key. Try again."
            )
            continue
        if verdict is True:
            print("Verified: the key decrypts this workspace's encrypted data.")
            return ("restore", candidate)

        # No local ciphertext to prove against.
        if database_url:
            try:
                pg_verdict, checked = _probe_postgres(candidate, database_url)
            except RuntimeError as exc:
                print(f"Could not verify the key: {exc}.")
                print("Revora will not write an unverified key. Restore the database")
                print("connection or use a backup .env file, then try again.")
                return ("abort", None)
            if pg_verdict == "wrong-key":
                print(
                    "That key cannot decrypt the encrypted values in your PostgreSQL "
                    "database, so it is not the original key. Try again."
                )
                continue
            if pg_verdict == "verified":
                print(
                    f"Verified: the key decrypts {checked} stored value(s) in PostgreSQL."
                )
            else:
                print(
                    "Key format is valid; PostgreSQL holds no encrypted values to verify "
                    "against."
                )
            return ("restore", candidate)

        if evidence.postgres_backed:
            print(
                "Key format is valid. No encrypted values are available locally, so the "
                "key cannot be proven here; Revora will verify it against PostgreSQL "
                "before any migration copies data and will refuse the copy if it is wrong."
            )
            return ("restore", candidate)

        print("Key format is valid (no encrypted samples available to verify against).")
        return ("restore", candidate)
    return ("abort", None)


def _recover_key_interactively(
    key: str, values: dict[str, str], evidence: InstallEvidence
) -> tuple[str, str | None]:
    """Restore or explicitly replace a missing JWT/SECRET key, one prompt.

    The prompt always names the variable, the value is read with hidden
    terminal input and never echoed, and pressing Enter aborts safely without
    changing anything. A replacement is generated only after the operator
    types "generate" and confirms with an explicit yes (the default is No).
    """
    if key == "JWT_SECRET_KEY":
        name_purpose = (
            "JWT_SECRET_KEY is missing from backend/.env.\n"
            "\n"
            "JWT_SECRET_KEY:\n"
            "  - Purpose: signs user authentication tokens.\n"
            "  - Replacing it invalidates every existing user session; no stored\n"
            "    data is lost. Revora will not generate a replacement silently."
        )
    else:
        name_purpose = (
            "SECRET_KEY is missing from backend/.env.\n"
            "\n"
            "SECRET_KEY:\n"
            "  - Purpose: required by the current Settings configuration.\n"
            "  - Reserved in this release; no runtime consumer uses it.\n"
            "  - A replacement affects no stored data, but it is never done silently."
        )
    print()
    print("Revora detected an existing installation.")
    print()
    print(name_purpose)
    print()
    print("Where to recover it: an env backup under "
          + str(workspace_path(values) / "backups" / "env" / "backend")
          + ", or another installation's backend/.env.")
    print("Pressing Enter aborts startup safely; nothing is changed and no key")
    print("is generated.")
    print('To have Revora generate a replacement after an explicit confirmation,')
    print('type "generate" instead.')
    print()

    for _attempt in range(3):
        try:
            candidate = getpass.getpass(f"Enter {key} (input hidden): ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return ("abort", None)
        if not candidate:
            # Enter on its own: abort safely, change nothing.
            return ("abort", None)

        if candidate.lower() == "generate":
            if _confirm_replacement(key):
                return ("generate", None)
            print("No replacement was generated.")
            return ("abort", None)

        if key == "JWT_SECRET_KEY" and validate_jwt_key(candidate):
            print(
                "That is not a valid JWT_SECRET_KEY (at least 32 bytes are "
                "required). Try again."
            )
            continue
        return ("restore", candidate)
    return ("abort", None)


def _blocked_problem(key: str, evidence: InstallEvidence) -> str:
    repair = "python backend/scripts/bootstrap_env.py --repair"
    if key == "ENCRYPTION_KEY":
        where = (
            "this machine already has local Revora data"
            if evidence.local_data
            else "this is an existing Revora installation"
        )
        return (
            f"ENCRYPTION_KEY is missing, but {where}. Generating a new key would "
            "make stored provider credentials and encrypted repository paths "
            "unreadable. Restore the original ENCRYPTION_KEY in backend/.env (from "
            f"your backup), or run `{repair}` in a terminal to recover it. "
            "If the original key is permanently lost, existing encrypted values "
            "cannot be recovered; use a separate empty workspace for a new install."
        )
    if key == "JWT_SECRET_KEY":
        return (
            "JWT_SECRET_KEY is missing on an existing installation. A replacement "
            "would sign out every user session, so Revora will not generate one "
            f"silently. Run `{repair}` in a terminal to restore the original value "
            "or explicitly approve a replacement."
        )
    return (
        "SECRET_KEY is missing on an existing installation. It is required by the "
        "current Settings model but no runtime consumer uses it in this release, so "
        "it is reserved. Revora will not generate a replacement silently. Run "
        f"`{repair}` in a terminal to restore the original value or explicitly "
        "approve a replacement."
    )


def sync_template_keys(
    text: str,
    existing_keys: set[str],
    template_path: Path,
    supported: tuple[str, ...],
) -> tuple[str, list[str]]:
    """Append template variables absent from ``text``, with template defaults."""
    template = _template_document(template_path)
    block, additions = build_template_sync_block(template, supported, existing_keys)
    if not additions:
        return text, []
    return append_block(text, block, marker=SYNC_MARKER), additions


def _new_key(key: str) -> str:
    return generate_fernet_key() if key == "ENCRYPTION_KEY" else generate_secret_key()


def bootstrap_backend(*, write: bool = True, interactive: bool = False) -> FileReport:
    report = FileReport(path=str(BACKEND_DIR / ".env"))
    target = BACKEND_DIR / ".env"
    template = BACKEND_DIR / ".env.example"

    existing = read_env_file(target)
    if existing is None:
        report.created = True
        text = template.read_text(encoding="utf-8")
        # The template is the baseline for a new file: every key it already
        # contains (even with an empty value) is present. Treating the copy as
        # "no keys" appended a second, blank copy of all of them and the last
        # one won at load time.
        fresh = parse_env_text(text, template)
        values = fresh.values()
        existing_keys = {entry.key for entry in fresh.entries}
    else:
        text = existing.text
        values = existing.values()
        existing_keys = {entry.key for entry in existing.entries}

    evidence = detect_install_evidence(values)
    report.install = "existing" if evidence.existing else "fresh"
    report.evidence = list(evidence.reasons)

    # Plan only: template additions and pending key values are applied to an
    # in-memory copy. Nothing reaches the disk until every decision is made.
    text, added = sync_template_keys(text, existing_keys, template, BACKEND_TEMPLATE_KEYS)
    report.added_keys = added

    pending: dict[str, str] = {}
    for key in GENERATED_KEYS:
        effective = _effective_value(values, key)
        if effective:
            continue
        if key in os.environ:
            # An empty process value shadows the file and would fail Settings.
            report.problems.append(
                f"{key} is set to an empty value in the process environment. "
                "Clear it (or set the original value) before starting Revora; the "
                "process environment overrides backend/.env."
            )
            report.blocked = True
            continue

        if not evidence.existing:
            value = _new_key(key)
            pending[key] = value
            text = replace_assignment(text, key, format_value(value))
            report.generated_keys.append(key)
            report.verification[key] = VERIFICATION_NONE
            continue

        # Existing installation: recover or explicitly replace, never silently.
        report.recovery_required.append(key)
        if not (write and interactive):
            report.problems.append(_blocked_problem(key, evidence))
            report.blocked = True
            continue

        if key == "ENCRYPTION_KEY":
            action, value = _recover_encryption_key_interactively(values, evidence)
        else:
            action, value = _recover_key_interactively(key, values, evidence)

        if action == "restore" and value:
            pending[key] = value
            text = replace_assignment(text, key, format_value(value))
            report.restored_keys.append(key)
            if key == "ENCRYPTION_KEY":
                report.verification[key] = _encryption_verification_label(
                    values, evidence
                )
        elif action == "generate":
            value = _new_key(key)
            pending[key] = value
            text = replace_assignment(text, key, format_value(value))
            report.generated_keys.append(key)
            report.confirmed_keys.append(key)
        else:
            report.problems.append(_blocked_problem(key, evidence))
            report.blocked = True
            # The operator aborted (Enter on the hidden prompt): stop asking.
            # Remaining missing keys stay unresolved in the report; nothing is
            # written and no backup is created (two-phase commit below).
            break

    report.recovery_required = [
        key
        for key in report.recovery_required
        if key not in pending and key not in report.confirmed_keys
    ]
    # A key that was recovered or generated is not reported a second time as a
    # template addition, even though its assignment line was just re-created.
    resolved = set(pending) | set(report.generated_keys) | set(report.restored_keys)
    report.added_keys = [key for key in report.added_keys if key not in resolved]

    if report.blocked:
        # Two-phase commit: an unresolved decision means zero writes and no
        # newly created backup. The file on disk is untouched.
        report.changed = False
        return report

    # Validate the fully planned candidate BEFORE the single write. A
    # pre-existing invalid key is never replaced; the operator has to decide.
    final_values = parse_env_text(text, target).values()
    if problem := validate_encryption_key(
        _effective_value(final_values, "ENCRYPTION_KEY")
    ):
        report.problems.append(
            problem
            + " Revora will not replace an existing key automatically: rotating it makes "
            "stored provider credentials unreadable. Fix backend/.env by hand."
        )
    if problem := validate_jwt_key(_effective_value(final_values, "JWT_SECRET_KEY")):
        report.problems.append(
            problem + " Fix backend/.env by hand; existing sessions will be signed out."
        )
    if not _effective_value(final_values, "SECRET_KEY"):
        report.problems.append("SECRET_KEY is blank and could not be generated.")

    if report.problems:
        report.blocked = True
        report.changed = False
        return report

    report.changed = bool(added or pending)
    if write and report.changed:
        atomic_write_env(target, text, backup_dir=backup_dir_for(values, "backend"))
    return report


def _encryption_verification_label(
    values: dict[str, str], evidence: InstallEvidence
) -> str:
    root = workspace_path(values)
    database_url = (
        values.get("DATABASE_URL") or os.environ.get("DATABASE_URL") or ""
    ).strip()
    if _encrypted_samples(root):
        return VERIFICATION_LOCAL
    if database_url and not database_url.startswith("sqlite"):
        return VERIFICATION_POSTGRES
    if evidence.postgres_backed:
        return VERIFICATION_DEFERRED
    return VERIFICATION_NONE


def bootstrap_frontend(*, write: bool = True) -> FileReport:
    report = FileReport(path=str(FRONTEND_DIR / ".env.local"))
    target = FRONTEND_DIR / ".env.local"
    template = FRONTEND_DIR / ".env.example"

    existing = read_env_file(target)
    if existing is None:
        report.created = True
        text = template.read_text(encoding="utf-8")
        report.changed = True
        if write:
            copy_template(template, target)
        return report

    text, added = sync_template_keys(
        existing.text,
        {entry.key for entry in existing.entries},
        template,
        FRONTEND_TEMPLATE_KEYS,
    )
    report.added_keys = added
    if added:
        report.changed = True
        if write:
            atomic_write_env(
                target, text, backup_dir=backup_dir_for(existing.values(), "frontend")
            )
    return report


def run(*, write: bool = True, interactive: bool | None = None) -> dict[str, object]:
    if interactive is None:
        # Only a real terminal may be prompted; automation (JSON mode, pipes,
        # --check) always takes the report-the-problem path instead.
        interactive = write and _stdin_is_tty()
    backend = bootstrap_backend(write=write, interactive=interactive)
    # An unresolved backend decision must not cause any other write either.
    frontend = bootstrap_frontend(write=write and not backend.blocked)
    backend_payload = backend.to_dict()
    blocked = bool(backend_payload.get("blocked"))
    return {
        "ok": not backend.problems and not frontend.problems,
        "mode": "write" if write else "check",
        "install": backend.install,
        "blocked": blocked,
        "recovery_required": list(backend.recovery_required),
        "backend": backend_payload,
        "frontend": frontend.to_dict(),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Create/upgrade Revora's local env files.")
    parser.add_argument(
        "--check",
        action="store_true",
        help="Report what would change without writing anything.",
    )
    parser.add_argument(
        "--repair",
        action="store_true",
        help=(
            "Interactively recover or replace missing security keys. Requires a "
            "terminal; in a pipe or CI it reports what is needed and writes nothing."
        ),
    )
    parser.add_argument("--json", action="store_true", help="Emit a JSON report on stdout.")
    args = parser.parse_args(argv)

    try:
        # JSON mode is machine-read: it must never block on a prompt. --repair
        # is the explicit interactive path; without a TTY it degrades to the
        # blocked report instead of hanging.
        if args.json:
            interactive = False
        elif args.repair:
            interactive = _stdin_is_tty()
        else:
            interactive = None
        report = run(write=not args.check, interactive=interactive)
    except EnvFileError as exc:
        payload = {"ok": False, "error": str(exc)}
        if args.json:
            print(json.dumps(payload))
        else:
            print(f"Revora environment setup failed: {exc}", file=sys.stderr)
        return 2
    except FileNotFoundError as exc:
        payload = {"ok": False, "error": f"A required template is missing: {exc.filename}"}
        if args.json:
            print(json.dumps(payload))
        else:
            print(payload["error"], file=sys.stderr)
        return 2
    except Exception as exc:
        # Any other crash (an unexpected driver/OS error) must not echo its
        # message: exception text can contain configuration values. Report the
        # exception class only and point at the recovery path.
        payload = {"ok": False, "error": f"bootstrap failed: {exc.__class__.__name__}"}
        if args.json:
            print(json.dumps(payload))
        else:
            print(
                f"Revora environment setup failed ({exc.__class__.__name__}). "
                "No configuration value is shown. Run "
                "`python backend/scripts/bootstrap_env.py --repair` in a terminal.",
                file=sys.stderr,
            )
        return 2

    if args.json:
        print(json.dumps(report))
    else:
        backend = report["backend"]
        frontend = report["frontend"]
        for label, data in (("backend/.env", backend), ("frontend/.env.local", frontend)):
            if not isinstance(data, dict):
                continue
            actions: list[str] = []
            if data["created"]:
                actions.append("created from template")
            if data["generated_keys"]:
                actions.append("generated " + ", ".join(data["generated_keys"]))  # type: ignore[arg-type]
            if data.get("restored_keys"):
                actions.append("restored " + ", ".join(data["restored_keys"]))  # type: ignore[arg-type]
            if data.get("confirmed_keys"):
                actions.append(
                    "replaced after confirmation " + ", ".join(data["confirmed_keys"])  # type: ignore[arg-type]
                )
            if data["added_keys"]:
                actions.append("added " + ", ".join(data["added_keys"]))  # type: ignore[arg-type]
            print(f"{label}: " + (", ".join(actions) if actions else "up to date"))
            for problem in data["problems"]:  # type: ignore[union-attr]
                print(f"  ! {problem}", file=sys.stderr)
    return 0 if report["ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
