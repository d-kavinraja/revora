"""Storage transition state: which backend is authoritative, and backups.

Revora runs on two storage backends:

* **JSON** — ``~/.revora/local-workspace`` (the zero-config default).
* **PostgreSQL** — when ``DATABASE_URL`` is configured.

Nothing in the application remembered *which* one a machine had been using, so
removing ``DATABASE_URL`` after months on PostgreSQL looked exactly like a fresh
clone: the app happily booted onto empty JSON storage. This module is the missing
memory.

``storage_state.json`` records the active backend, a **non-secret** fingerprint
of the PostgreSQL server, and when the last transition happened. It never
contains a connection string, a username, a password or a token.

Fingerprint = ``sha256(host:port/database)``. It answers "is this the same
database as before?" without being usable as a credential.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

from app.core.config import settings
from app.storage.local_workspace_store import (
    CONFIG_FILE,
    REPOSITORIES_FILE,
    RUNS_DIR,
    USAGE_FILE,
    local_data_dir,
)

STATE_FILE = "storage_state.json"
CHECKPOINT_FILE = "migration_checkpoint.json"
BACKUPS_DIR = "backups"

#: Documents written by the PostgreSQL → JSON export.
USERS_FILE = "users.json"
GITHUB_REPOSITORIES_FILE = "github_repositories.json"
REVIEWS_FILE = "reviews.json"
SETTINGS_FILE = "settings.json"

BACKEND_JSON = "json"
BACKEND_POSTGRES = "postgres"

MODE_JSON = "json"
MODE_POSTGRES = "postgres"
MODE_MIGRATION_REQUIRED = "migration_required"

#: Files that count as "there is local JSON data here" for the upgrade check.
LOCAL_DOCUMENT_FILES = (
    REPOSITORIES_FILE,
    CONFIG_FILE,
    USAGE_FILE,
    USERS_FILE,
    GITHUB_REPOSITORIES_FILE,
    REVIEWS_FILE,
    SETTINGS_FILE,
)


def _now() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat()


def _atomic_write(path: Path, payload: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as tmp:
            tmp.write(payload)
            tmp.flush()
            os.fsync(tmp.fileno())
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    try:
        path.chmod(0o600)
    except OSError:
        pass


# ---------------------------------------------------------------------------
# Connection description (never a credential)
# ---------------------------------------------------------------------------
def configured_database_url() -> str:
    """The PostgreSQL URL from settings, or ``""`` when running on JSON."""
    raw = (getattr(settings, "DATABASE_URL", "") or "").strip()
    # SQLite URLs are the local embedded database, not a user-managed server.
    if not raw or raw.startswith("sqlite"):
        return ""
    return raw


def fingerprint(url: str) -> str | None:
    """``sha256(host:port/database)`` — identifies a server without credentials."""
    if not url:
        return None
    try:
        parsed = urlparse(url)
    except ValueError:
        return None
    host = (parsed.hostname or "").lower()
    if not host:
        return None
    port = parsed.port or 5432
    database = (parsed.path or "").lstrip("/") or "postgres"
    material = f"{host}:{port}/{database}".encode()
    return hashlib.sha256(material).hexdigest()


def describe_connection(url: str) -> dict[str, Any]:
    """Safe, displayable facts about a connection URL.

    Returns only the host, port and database name. The username, password and
    query string are dropped: the UI needs enough to recognise "the Postgres on
    this laptop", never enough to connect.
    """
    if not url:
        return {}
    try:
        parsed = urlparse(url)
    except ValueError:
        return {}
    host = parsed.hostname or ""
    if not host:
        return {}
    return {
        "host": host,
        "port": parsed.port or 5432,
        "database": unquote((parsed.path or "").lstrip("/")) or "postgres",
        "fingerprint": fingerprint(url),
    }


def sanitize_error(message: str, url: str = "") -> str:
    """Strip anything credential-shaped out of an error before it is returned.

    Driver errors routinely echo the DSN back (``asyncpg`` prints the host and
    user, SQLAlchemy prints the URL). Every message that leaves this module goes
    through here first.
    """
    text = str(message or "")
    if url:
        # Replace the whole DSN first; driver messages usually quote it back.
        text = text.replace(url, "[redacted]")
        try:
            parsed = urlparse(url)
        except ValueError:
            parsed = None
        if parsed is not None and parsed.password:
            # Only the secret is removed. A blanket replace of the username
            # would shred ordinary words ("u" inside "computer") and hide the
            # actual cause of the failure from the person reading it.
            text = text.replace(parsed.password, "[redacted]")
    # Any remaining user:password@ pair (a different DSN echoed by a driver).
    text = re.sub(r"(?<=://)[^\s:/@]+:[^\s@]+@", "[redacted]@", text)
    text = re.sub(r"(?i)\b(password|passwd|pwd)\s*=\s*[^\s&;]+", r"=[redacted]", text)
    return text[:400]


# ---------------------------------------------------------------------------
# State document
# ---------------------------------------------------------------------------
def _state_path() -> Path:
    return local_data_dir() / STATE_FILE


def checkpoint_path() -> Path:
    return local_data_dir() / CHECKPOINT_FILE


def read_state() -> dict[str, Any]:
    path = _state_path()
    try:
        with path.open("r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def write_state(state: dict[str, Any]) -> dict[str, Any]:
    """Persist the state document. Credentials are dropped by construction."""
    clean = {
        "version": 1,
        "active_backend": state.get("active_backend") or BACKEND_JSON,
        "postgres_fingerprint": state.get("postgres_fingerprint"),
        "postgres_hint": state.get("postgres_hint") or {},
        "last_transition_at": state.get("last_transition_at") or _now(),
        "last_transition": state.get("last_transition"),
        "json_synced": state.get("json_synced"),
        "json_synced_at": state.get("json_synced_at"),
        "notes": state.get("notes") or [],
    }
    _atomic_write(_state_path(), json.dumps(clean, indent=2, sort_keys=True))
    return clean


def record_transition(
    *,
    backend: str,
    transition: str,
    url: str = "",
    keep_fingerprint: bool = False,
) -> dict[str, Any]:
    """Record that the active backend changed (or stayed the same)."""
    previous = read_state()
    state = {
        "active_backend": backend,
        "postgres_fingerprint": (
            fingerprint(url)
            if backend == BACKEND_POSTGRES
            else (previous.get("postgres_fingerprint") if keep_fingerprint else None)
        ),
        "postgres_hint": describe_connection(url) if backend == BACKEND_POSTGRES else previous.get("postgres_hint", {}),
        "last_transition_at": _now(),
        "last_transition": transition,
        "notes": previous.get("notes", []),
    }
    return write_state(state)


# ---------------------------------------------------------------------------
# Reading the checkpoint
# ---------------------------------------------------------------------------
def read_checkpoint() -> dict[str, Any]:
    try:
        with checkpoint_path().open("r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def write_checkpoint(data: dict[str, Any]) -> None:
    _atomic_write(checkpoint_path(), json.dumps(data, indent=2, sort_keys=True))


def clear_checkpoint() -> None:
    try:
        checkpoint_path().unlink()
    except OSError:
        pass


# ---------------------------------------------------------------------------
# Local data detection + backups
# ---------------------------------------------------------------------------
def local_document_counts() -> dict[str, int]:
    """Row counts per JSON document, used to decide "is there anything to move?"."""
    root = local_data_dir()
    counts: dict[str, int] = {}

    def _len_of(name: str, key: str) -> int:
        try:
            with (root / name).open("r", encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, json.JSONDecodeError):
            return 0
        if isinstance(data, dict):
            value = data.get(key)
            return len(value) if isinstance(value, list) else 0
        return len(data) if isinstance(data, list) else 0

    counts["repositories"] = _len_of(REPOSITORIES_FILE, "repositories")
    counts["usage_events"] = _len_of(USAGE_FILE, "events")
    counts["users"] = _len_of(USERS_FILE, "users")
    counts["github_repositories"] = _len_of(GITHUB_REPOSITORIES_FILE, "repositories")
    counts["reviews"] = _len_of(REVIEWS_FILE, "reviews")
    counts["settings"] = _len_of(SETTINGS_FILE, "settings")

    try:
        config = json.loads((root / CONFIG_FILE).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        config = {}
    if isinstance(config, dict):
        counts["providers"] = len(config.get("providers") or [])
        counts["api_keys"] = len(config.get("api_keys") or [])

    try:
        runs = list((root / RUNS_DIR).glob("*.json"))
    except OSError:
        runs = []
    counts["analysis_runs"] = len(runs)
    return counts


def has_local_data() -> bool:
    return sum(local_document_counts().values()) > 0


def local_signature() -> str:
    """Cheap fingerprint of the current JSON contents (counts per document).

    Used to tell "this was already upgraded" from "new telemetry landed since
    the last sync", so the status endpoint never claims an upgrade is pending
    when nothing changed.
    """
    counts = local_document_counts()
    material = json.dumps(sorted(counts.items()), separators=(",", ":")).encode()
    return hashlib.sha256(material).hexdigest()[:32]


def mark_json_synced() -> dict[str, Any]:
    """Record that the current JSON contents are present in PostgreSQL."""
    state = read_state()
    state["json_synced"] = local_signature()
    state["json_synced_at"] = _now()
    return write_state(state)


def backup_local_workspace(label: str) -> Path:
    """Copy every JSON document into ``backups/<label>-<timestamp>``.

    Taken *before* anything is written in either direction, so a failed
    migration always leaves an untouched copy of what was there. Returns the
    backup directory.
    """
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    root = local_data_dir()
    target = root / BACKUPS_DIR / f"{label}-{stamp}"
    target.mkdir(parents=True, exist_ok=True)
    try:
        target.chmod(0o700)
    except OSError:
        pass

    for name in LOCAL_DOCUMENT_FILES:
        source = root / name
        if source.is_file():
            shutil.copy2(source, target / name)

    runs_dir = root / RUNS_DIR
    if runs_dir.is_dir():
        destination = target / RUNS_DIR
        destination.mkdir(parents=True, exist_ok=True)
        for run in runs_dir.glob("*.json"):
            try:
                shutil.copy2(run, destination / run.name)
            except OSError:
                continue

    manifest = {
        "label": label,
        "created_at": _now(),
        "counts": local_document_counts(),
        "note": "Pre-migration snapshot. Kept after a successful migration.",
    }
    _atomic_write(target / "manifest.json", json.dumps(manifest, indent=2, sort_keys=True))
    return target


def list_backups(limit: int = 10) -> list[dict[str, Any]]:
    root = local_data_dir() / BACKUPS_DIR
    if not root.is_dir():
        return []
    found: list[dict[str, Any]] = []
    for entry in sorted(root.iterdir(), reverse=True):
        if not entry.is_dir():
            continue
        manifest: dict[str, Any] = {}
        try:
            manifest = json.loads((entry / "manifest.json").read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            manifest = {}
        found.append(
            {
                "name": entry.name,
                "created_at": manifest.get("created_at"),
                "counts": manifest.get("counts", {}),
            }
        )
        if len(found) >= limit:
            break
    return found


# ---------------------------------------------------------------------------
# Mode detection
# ---------------------------------------------------------------------------
@dataclass(slots=True)
class StorageMode:
    """What the coordinator decided at startup (or after a migration)."""

    mode: str
    active_backend: str
    previous_backend: str | None = None
    needs_upgrade: bool = False
    fingerprint: str | None = None
    hint: dict[str, Any] = field(default_factory=dict)
    local_counts: dict[str, int] = field(default_factory=dict)
    reason: str = ""

    @property
    def migration_required(self) -> bool:
        return self.mode == MODE_MIGRATION_REQUIRED

    def to_payload(self) -> dict[str, Any]:
        return {
            "status": self.mode,
            "active_backend": self.active_backend,
            "previous_backend": self.previous_backend,
            "needs_upgrade": self.needs_upgrade,
            "fingerprint": self.fingerprint,
            "postgres_hint": self.hint,
            "local_counts": self.local_counts,
            "reason": self.reason,
        }


def detect_mode() -> StorageMode:
    """Decide which backend is authoritative and whether a transition is due.

    * ``DATABASE_URL`` set              → PostgreSQL (with a pending upgrade when
      local JSON still holds records).
    * ``DATABASE_URL`` missing, never on PostgreSQL → JSON.
    * ``DATABASE_URL`` missing, *last seen on PostgreSQL* → ``migration_required``:
      the app must not boot onto empty JSON storage. This is the check that was
      missing, and it is what makes Flow 3 safe.
    """
    state = read_state()
    counts = local_document_counts()
    url = configured_database_url()

    if url:
        return StorageMode(
            mode=MODE_POSTGRES,
            active_backend=BACKEND_POSTGRES,
            previous_backend=state.get("active_backend"),
            needs_upgrade=has_local_data() and state.get("json_synced") != local_signature(),
            fingerprint=fingerprint(url),
            hint=describe_connection(url),
            local_counts=counts,
            reason="DATABASE_URL is configured.",
        )

    previous = state.get("active_backend")
    if previous == BACKEND_POSTGRES:
        return StorageMode(
            mode=MODE_MIGRATION_REQUIRED,
            active_backend=BACKEND_JSON,
            previous_backend=BACKEND_POSTGRES,
            fingerprint=state.get("postgres_fingerprint"),
            hint=state.get("postgres_hint") or {},
            local_counts=counts,
            reason=(
                "This machine was using PostgreSQL and DATABASE_URL is now empty. "
                "Export the database into local JSON storage before starting."
            ),
        )

    return StorageMode(
        mode=MODE_JSON,
        active_backend=BACKEND_JSON,
        previous_backend=previous,
        fingerprint=state.get("postgres_fingerprint"),
        hint=state.get("postgres_hint") or {},
        local_counts=counts,
        reason="No DATABASE_URL: local JSON storage.",
    )
