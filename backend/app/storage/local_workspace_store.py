"""Local-first persistence for the zero-sign-in workspace.

A developer who clones Revora should be able to work entirely on the machine:
no external PostgreSQL, no Redis, no GitHub account. Two layers make that true:

* **SQLAlchemy on embedded SQLite** (see ``app/db/session.py``) for the normal
  relational models when no database is configured, stored in this directory.
* **This store** for the artefacts that are naturally files — a human-readable
  mirror of the connected checkouts, the AI configuration snapshot, one JSON
  document per analysis run, and an append-only usage log. Usage and Analytics
  in local mode are computed from these files, so the numbers describe what
  actually ran on this machine.

Everything is written atomically (temp file + ``os.replace``) with ``0600``
permissions, and secrets are encrypted with the application's existing
encryption service before they touch the disk.
"""

from __future__ import annotations

import json
import os
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.core.config import settings

STORE_VERSION = 1
REPOSITORIES_FILE = "repositories.json"
CONFIG_FILE = "providers_and_keys.json"
USAGE_FILE = "usage_events.json"
RUNS_DIR = "analysis_runs"


def local_data_dir() -> Path:
    """Directory that holds every local-workspace artefact.

    ``REVORA_LOCAL_DATA_DIR`` overrides it; otherwise ``~/.revora/local-workspace``
    keeps the data out of the checkout (and out of git).
    """
    configured = (getattr(settings, "REVORA_LOCAL_DATA_DIR", "") or "").strip()
    root = Path(configured).expanduser() if configured else Path.home() / ".revora" / "local-workspace"
    root.mkdir(parents=True, exist_ok=True)
    try:
        root.chmod(0o700)
    except OSError:
        # Windows and some network filesystems do not implement POSIX modes.
        pass
    return root


def local_database_url() -> str:
    """Embedded SQLite URL inside the local data directory."""
    return f"sqlite+aiosqlite:///{(local_data_dir() / 'revora.db').as_posix()}"


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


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


class LocalWorkspaceStore:
    """Atomic JSON store for the local workspace."""

    def __init__(self, root: Path | None = None) -> None:
        self._root = root

    # -- paths ---------------------------------------------------------------
    @property
    def root(self) -> Path:
        return self._root or local_data_dir()

    @property
    def runs_dir(self) -> Path:
        path = self.root / RUNS_DIR
        path.mkdir(parents=True, exist_ok=True)
        return path

    # -- primitives ----------------------------------------------------------
    def _read(self, name: str, default: Any) -> Any:
        path = self.root / name
        try:
            with path.open("r", encoding="utf-8") as handle:
                return json.load(handle)
        except FileNotFoundError:
            return default
        except (OSError, json.JSONDecodeError):
            # A corrupt file must never wedge the workspace: an unreadable
            # document is treated as empty and rewritten by the next save.
            return default

    def _write(self, name: str, data: Any) -> None:
        _atomic_write(self.root / name, json.dumps(data, indent=2, sort_keys=True, default=str))

    # -- generic documents ---------------------------------------------------
    def read_document(self, name: str, default: Any = None) -> Any:
        """Read any JSON document in the workspace directory.

        Used by the storage migration for the documents that only exist after a
        PostgreSQL export (``users.json``, ``github_repositories.json``,
        ``reviews.json``, ``settings.json``) without teaching this class a
        second serialization path.
        """
        return self._read(name, default)

    def write_document(self, name: str, data: Any) -> None:
        self._write(name, data)

    def write_documents(self, documents: list[tuple[str, Any]]) -> None:
        """Write several documents in sequence (one atomic replace each)."""
        for name, data in documents:
            self._write(name, data)

    # -- repositories --------------------------------------------------------
    def list_repositories(self) -> list[dict[str, Any]]:
        data = self._read(REPOSITORIES_FILE, {"version": STORE_VERSION, "repositories": []})
        repositories = data.get("repositories", [])
        return repositories if isinstance(repositories, list) else []

    def save_repository(self, record: dict[str, Any]) -> None:
        repositories = [item for item in self.list_repositories() if item.get("id") != record.get("id")]
        repositories.append(record)
        repositories.sort(key=lambda item: (item.get("label") or item.get("name") or "").lower())
        self._write(REPOSITORIES_FILE, {"version": STORE_VERSION, "repositories": repositories})

    def delete_repository(self, repository_id: str) -> None:
        repositories = [item for item in self.list_repositories() if item.get("id") != repository_id]
        self._write(REPOSITORIES_FILE, {"version": STORE_VERSION, "repositories": repositories})

    # -- AI configuration snapshot ------------------------------------------
    def save_ai_config(self, snapshot: dict[str, Any]) -> None:
        """Persist the provider/key/kLLM configuration (keys already encrypted)."""
        snapshot = {
            **snapshot,
            "version": STORE_VERSION,
            "updated_at": _now_iso(),
        }
        self._write(CONFIG_FILE, snapshot)

    def read_ai_config(self) -> dict[str, Any]:
        return self._read(CONFIG_FILE, {"version": STORE_VERSION, "providers": [], "api_keys": []})

    # -- analysis runs -------------------------------------------------------
    def save_analysis_run(self, run: dict[str, Any]) -> None:
        run_id = str(run.get("id") or run.get("operation_id") or "")
        if not run_id:
            raise ValueError("analysis run needs an id")
        _atomic_write(
            self.runs_dir / f"{run_id}.json",
            json.dumps(run, indent=2, sort_keys=True, default=str),
        )

    def list_analysis_runs(
        self,
        *,
        repository_id: str | None = None,
        since: datetime | None = None,
        until: datetime | None = None,
    ) -> list[dict[str, Any]]:
        runs: list[dict[str, Any]] = []
        try:
            files = sorted(self.runs_dir.glob("*.json"))
        except OSError:
            return runs
        for path in files:
            try:
                with path.open("r", encoding="utf-8") as handle:
                    run = json.load(handle)
            except (OSError, json.JSONDecodeError):
                continue
            if repository_id and run.get("repository_id") != repository_id:
                continue
            started = run.get("started_at")
            if since or until:
                try:
                    moment = datetime.fromisoformat(str(started))
                except (TypeError, ValueError):
                    moment = None
                if moment is not None:
                    if moment.tzinfo is None:
                        moment = moment.replace(tzinfo=UTC)
                    if since and moment < since:
                        continue
                    if until and moment > until:
                        continue
            runs.append(run)
        runs.sort(key=lambda item: str(item.get("started_at") or ""), reverse=True)
        return runs

    # -- usage events --------------------------------------------------------
    def record_usage_event(self, event: dict[str, Any]) -> None:
        data = self._read(USAGE_FILE, {"version": STORE_VERSION, "events": []})
        events = data.get("events", [])
        if not isinstance(events, list):
            events = []
        events.append({**event, "recorded_at": _now_iso()})
        # Keep the log bounded: local workspaces accumulate thousands of events.
        if len(events) > 5000:
            events = events[-5000:]
        self._write(USAGE_FILE, {"version": STORE_VERSION, "events": events})

    def list_usage_events(
        self,
        *,
        since: datetime | None = None,
        until: datetime | None = None,
    ) -> list[dict[str, Any]]:
        data = self._read(USAGE_FILE, {"version": STORE_VERSION, "events": []})
        events = data.get("events", [])
        if not isinstance(events, list):
            return []
        if not since and not until:
            return list(reversed(events))
        selected: list[dict[str, Any]] = []
        for event in reversed(events):
            try:
                moment = datetime.fromisoformat(str(event.get("timestamp")))
            except (TypeError, ValueError):
                moment = None
            if moment is not None:
                if moment.tzinfo is None:
                    moment = moment.replace(tzinfo=UTC)
                if since and moment < since:
                    continue
                if until and moment > until:
                    continue
            selected.append(event)
        return selected


store = LocalWorkspaceStore()
