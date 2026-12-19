"""Launcher-owned runtime control files.

The backend never restarts itself. When Revora is started through ``run.ps1``
or ``run.sh`` the launcher owns a small directory of JSON control files and
watches it:

* ``manager.json``        -- written once by the launcher at startup. Its
                             presence is the only proof that a supervisor exists.
* ``restart.request.json``-- written here after an administrator confirms a
                             restart; the launcher picks it up and restarts the
                             services it owns.
* ``restart.status.json`` -- written by the launcher with the outcome. The API
                             reads it back so the UI can report facts instead of
                             guessing.
* ``pending-restart.json``-- written after an environment save, cleared by the
                             launcher after a healthy restart. Survives backend
                             restarts because it is on disk.

Everything here is filesystem-only and side-effect free except for the explicit
write helpers. Reads are defensive: a partially written file (or one an attacker
placed) never raises into a request handler.
"""

from __future__ import annotations

import json
import os
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.core.config import BACKEND_ROOT

REPO_ROOT = BACKEND_ROOT.parent

MANAGER_FILE = "manager.json"
REQUEST_FILE = "restart.request.json"
STATUS_FILE = "restart.status.json"
PENDING_FILE = "pending-restart.json"

_MANAGER_STATES = {"starting", "running", "restarting", "stopped"}
_TERMINAL_STATUS_STATES = {"completed", "failed", "rolled_back"}


def control_dir() -> Path:
    """Absolute launcher control directory (``REVORA_CONTROL_DIR`` or ``.runtime``)."""
    configured = (os.environ.get("REVORA_CONTROL_DIR") or "").strip()
    base = Path(configured).expanduser() if configured else REPO_ROOT / ".runtime"
    if not base.is_absolute():
        base = REPO_ROOT / base
    return base


def _read_json(name: str) -> dict[str, Any] | None:
    path = control_dir() / name
    try:
        # The launcher is the only writer; lstat keeps a symlink from redirecting
        # the read outside the control directory.
        info = path.lstat()
    except OSError:
        return None
    if not _is_regular(info.st_mode):
        return None
    if info.st_size > 64 * 1024:
        return None
    try:
        # utf-8-sig: tolerate a BOM if an operator wrote a control file by hand
        # with an editor that prepends one.
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    return payload if isinstance(payload, dict) else None


def _is_regular(mode: int) -> bool:
    import stat

    return stat.S_ISREG(mode)


def _write_json(name: str, payload: dict[str, Any]) -> Path:
    directory = control_dir()
    directory.mkdir(parents=True, exist_ok=True)
    handle, tmp_name = tempfile.mkstemp(
        dir=str(directory), prefix=f".{name}.", suffix=".tmp"
    )
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as tmp:
            json.dump(payload, tmp, indent=2, sort_keys=True)
            tmp.write("\n")
            tmp.flush()
            os.fsync(tmp.fileno())
        try:
            os.chmod(tmp_name, 0o600)
        except OSError:
            pass
        target = directory / name
        os.replace(tmp_name, target)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return directory / name


def _remove(name: str) -> None:
    try:
        (control_dir() / name).unlink()
    except OSError:
        pass


def _now() -> str:
    return datetime.now(UTC).isoformat()


def manager_status() -> dict[str, Any] | None:
    """Return the launcher descriptor when this process is supervised."""
    payload = _read_json(MANAGER_FILE)
    if not payload:
        return None
    if payload.get("state") not in _MANAGER_STATES:
        return None
    return {
        "pid": payload.get("pid"),
        "state": payload.get("state"),
        "started_at": payload.get("started_at"),
    }


def is_managed() -> bool:
    return manager_status() is not None


def pending_restart() -> dict[str, Any] | None:
    payload = _read_json(PENDING_FILE)
    if not payload:
        return None
    changes = payload.get("changes")
    if not isinstance(changes, list):
        return None
    return {
        "saved_at": payload.get("saved_at"),
        "keys": [
            item["key"]
            for item in changes
            if isinstance(item, dict) and isinstance(item.get("key"), str)
        ],
        "changes": [item for item in changes if isinstance(item, dict)],
        "requires_rebuild": bool(payload.get("requires_rebuild")),
        "requires_manual_restart": bool(payload.get("requires_manual_restart")),
    }


def record_pending_restart(
    changes: list[dict[str, Any]],
    *,
    requires_rebuild: bool,
    requires_manual_restart: bool,
) -> None:
    """Persist the "saved but not yet applied" marker for the launcher/UI."""
    _write_json(
        PENDING_FILE,
        {
            "saved_at": _now(),
            "changes": changes,
            "requires_rebuild": requires_rebuild,
            "requires_manual_restart": requires_manual_restart,
        },
    )


def clear_pending_restart() -> None:
    _remove(PENDING_FILE)


def last_restart_status() -> dict[str, Any] | None:
    payload = _read_json(STATUS_FILE)
    if not payload:
        return None
    state = payload.get("state")
    if not isinstance(state, str):
        return None
    message = payload.get("message")
    return {
        "state": state,
        "request_id": payload.get("request_id"),
        "started_at": payload.get("started_at"),
        "finished_at": payload.get("finished_at"),
        "message": message[:500] if isinstance(message, str) else None,
        "terminal": state in _TERMINAL_STATUS_STATES,
    }


def restart_in_progress() -> bool:
    """True while a request is queued or the launcher reports it is working."""
    status = last_restart_status()
    request = _read_json(REQUEST_FILE)
    if request is not None:
        return True
    return bool(status and status["state"] in {"accepted", "running"})


def request_restart(*, requested_by: str, reason: str | None = None) -> dict[str, Any]:
    """Queue a restart for the launcher. Caller must verify :func:`is_managed`."""
    request_id = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    payload = {
        "version": 1,
        "request_id": request_id,
        "requested_at": _now(),
        "requested_by": requested_by[:100],
        "reason": (reason or "environment change")[:200],
    }
    _write_json(REQUEST_FILE, payload)
    _write_json(
        STATUS_FILE,
        {
            "state": "accepted",
            "request_id": request_id,
            "started_at": _now(),
            "finished_at": None,
            "message": "Restart accepted. The launcher is stopping and starting Revora.",
        },
    )
    return payload


def clear_restart_request() -> None:
    _remove(REQUEST_FILE)
