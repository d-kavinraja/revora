"""Read and edit the two local environment files from the Admin Portal.

This service is the only place that turns the registry in
:mod:`app.core.env_registry` plus the line-preserving parser in
:mod:`app.core.env_files` into an editable configuration surface. It is
deliberately conservative:

* the files it touches are fixed by the checkout layout — no request value ever
  reaches a path;
* only registered variables can be written; unknown names are refused;
* the mandatory internal keys are locked (see the registry) and can never be
  changed here;
* a saved file is validated as a whole before it is written, backed up first,
  then replaced atomically with an optimistic-concurrency check;
* secrets are never returned, logged or put in an audit row — only their names
  and whether they are set.

Restart/rebuild needs are reported, not performed. Applying a change is the
launcher's job (:mod:`app.services.runtime_control`).
"""

from __future__ import annotations

import hashlib
import os
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.env_files import (
    SYNC_MARKER,
    EnvDocument,
    EnvFileConflict,
    EnvFileError,
    append_block,
    atomic_write_env,
    build_template_sync_block,
    format_value,
    read_env_file,
    replace_assignment,
)
from app.core.env_registry import (
    EnvSpec,
    EnvTarget,
    EnvValueError,
    backend_specs,
    frontend_specs,
    spec_for,
    validate_backend_config,
    validate_frontend_config,
    validate_value,
)
from app.services.admin_audit import admin_audit
from app.services.runtime_control import (
    manager_status,
    pending_restart,
    record_pending_restart,
)
from app.storage.local_workspace_store import local_data_dir

REPO_ROOT = Path(__file__).resolve().parents[3]

_SECRET_MASK = "••••••••"
_ALLOWED_TARGETS: tuple[str, ...] = ("backend", "frontend")


class EnvironmentConfigError(Exception):
    """Base class for environment-editing failures."""


class EnvironmentUnavailable(EnvironmentConfigError):
    """The file cannot be edited in this deployment (read-only / missing)."""


class EnvironmentRevisionConflict(EnvironmentConfigError):
    """The file changed on disk since the caller loaded it."""


class EnvironmentValidationFailed(EnvironmentConfigError):
    def __init__(self, problems: list[dict[str, str]]):
        super().__init__("The configuration was not saved because it is invalid.")
        self.problems = problems


class EnvironmentUnsupportedVariable(EnvironmentConfigError):
    def __init__(self, key: str, reason: str):
        super().__init__(f"{key} cannot be edited: {reason}")
        self.key = key
        self.reason = reason


@dataclass(frozen=True)
class TargetFiles:
    target: EnvTarget
    env_path: Path
    template_path: Path
    display_name: str


def target_files(target: str) -> TargetFiles:
    if target not in _ALLOWED_TARGETS:
        raise EnvironmentConfigError(f"Unknown environment file '{target}'.")
    if target == "backend":
        env_path = REPO_ROOT / "backend" / ".env"
        return TargetFiles(
            target="backend",
            env_path=env_path,
            template_path=env_path.parent / ".env.example",
            display_name="backend/.env",
        )
    env_path = REPO_ROOT / "frontend" / ".env.local"
    return TargetFiles(
        target="frontend",
        env_path=env_path,
        template_path=env_path.parent / ".env.example",
        display_name="frontend/.env.local",
    )


def backups_dir(target: str) -> Path:
    """Per-file backup directory.

    Keeping the two files in separate directories matters: both are named
    ``.env*``, and retention pruning of one file must never delete the other's
    history.
    """
    if target not in _ALLOWED_TARGETS:
        raise EnvironmentConfigError(f"Unknown environment file '{target}'.")
    return local_data_dir() / "backups" / "env" / target


def _in_container() -> bool:
    if os.environ.get("REVORA_CONTAINER") in {"1", "true", "yes"}:
        return True
    return Path("/.dockerenv").exists()


def read_only_reason() -> str | None:
    """Why the files must not be edited from inside this process, if at all."""
    if _in_container():
        return (
            "Revora is running in Docker Compose. Container environment variables "
            "come from the root .env file, and the frontend is a prebuilt image: "
            "edit .env on the host, then run `docker compose up -d --build`."
        )
    return None


def _specs(target: str) -> dict[str, EnvSpec]:
    return backend_specs() if target == "backend" else frontend_specs()


def _template_keys(target: str) -> tuple[str, ...]:
    if target == "backend":
        from app.core.env_registry import BACKEND_TEMPLATE_KEYS

        return BACKEND_TEMPLATE_KEYS
    from app.core.env_registry import FRONTEND_TEMPLATE_KEYS

    return FRONTEND_TEMPLATE_KEYS


def _load(target: str) -> tuple[TargetFiles, EnvDocument | None]:
    files = target_files(target)
    try:
        document = read_env_file(files.env_path)
    except EnvFileError as exc:
        raise EnvironmentUnavailable(str(exc)) from exc
    return files, document


def _revision(document: EnvDocument | None) -> str:
    return (
        document.digest()
        if document is not None
        else hashlib.sha256(b"").hexdigest()
    )


def _variable_view(
    spec: EnvSpec,
    document: EnvDocument | None,
    values: dict[str, str],
    *,
    check_process_env: bool = False,
    managed: bool = False,
) -> dict[str, Any]:
    """Describe one setting with its *effective* source, not just file state.

    Backend settings are loaded by pydantic-settings with the precedence
    process environment > dotenv file > field default, so a key exported
    in the process environment silently overrides whatever the file says.
    The portal must show that instead of presenting the file as the whole
    truth. ``check_process_env`` is only true for the backend target: this
    process's environment says nothing authoritative about the separate
    frontend process that reads ``frontend/.env.local``.

    ``managed`` distinguishes the two override origins: under Revora's own
    launcher the launcher scrubs file keys from the backend child's
    environment on every (re)spawn, so the file becomes authoritative
    after the next restart and the setting stays editable here. Without a
    launcher (external shell, systemd, Docker, hosting), the process
    value would keep shadowing any file edit, so the field is locked and
    saves against it are refused rather than silently shadowed.
    """
    present = document is not None and document.has_key(spec.key)
    file_value = values.get(spec.key, "")
    process_value = os.environ.get(spec.key) if check_process_env else None
    process_override = process_value is not None
    override_managed = bool(process_override and managed)
    effective_value = process_value if process_override else file_value
    configured = bool(effective_value.strip())
    using_default = not process_override and not configured and spec.default is not None
    if process_override:
        source = "process environment"
    elif configured:
        source = "environment file"
    elif using_default:
        source = "default"
    elif present:
        source = "environment file"
    else:
        source = "not set"
    item = spec.to_public_dict()
    item.update(
        {
            "present": present,
            "configured": configured,
            "value": (
                None
                if spec.secret
                else (effective_value if (process_override or present) else None)
            ),
            "masked": _SECRET_MASK if (spec.secret and configured) else None,
            "editable": not spec.locked and (override_managed or not process_override),
            "source": source,
            "process_override": process_override,
            "override_managed": override_managed,
            "using_default": using_default,
            "restart_scope": spec.restart_scope,
            "requires_rebuild": spec.requires_rebuild,
            "requires_manual_restart": spec.requires_manual_restart,
        }
    )
    return item


def _pending_for(target: str) -> dict[str, Any] | None:
    pending = pending_restart()
    if not pending:
        return None
    changes = [
        change
        for change in pending["changes"]
        if isinstance(change.get("target"), str) and change["target"] == target
    ]
    if not changes:
        return None
    return {
        "saved_at": pending["saved_at"],
        "keys": [change.get("key") for change in changes if change.get("key")],
        "requires_rebuild": pending["requires_rebuild"],
        "requires_manual_restart": pending["requires_manual_restart"],
    }


def _backup_listing(target: str) -> list[dict[str, Any]]:
    files = target_files(target)
    directory = backups_dir(target)
    try:
        entries = sorted(
            directory.glob(f"{files.env_path.name}.*.bak"),
            key=lambda item: item.name,
            reverse=True,
        )
    except OSError:
        return []
    items = []
    for entry in entries[:10]:
        try:
            info = entry.stat()
        except OSError:
            continue
        items.append({"name": entry.name, "size": info.st_size, "modified_at": datetime.fromtimestamp(info.st_mtime, UTC).isoformat()})
    return items


def describe_environment() -> dict[str, Any]:
    """Build the read model for the Admin Portal environment page."""
    reason = read_only_reason()
    manager = manager_status()
    targets: list[dict[str, Any]] = []
    for name in _ALLOWED_TARGETS:
        files = target_files(name)
        try:
            document = read_env_file(files.env_path)
            error = None
        except EnvFileError as exc:
            document = None
            error = str(exc)
        specs = _specs(name)
        values = document.values() if document is not None else {}
        present_keys = (
            {entry.key for entry in document.entries} if document is not None else set()
        )
        variables = [
            _variable_view(
                spec,
                document,
                values,
                check_process_env=(name == "backend"),
                managed=manager is not None,
            )
            for spec in specs.values()
            if spec.in_template or spec.key in present_keys or not spec.advanced
        ]
        custom_keys = sorted(
            key for key in present_keys if spec_for(key) is None
        )
        missing_template = [
            key
            for key in _template_keys(name)
            if key not in present_keys and key in specs
        ]
        targets.append(
            {
                "target": name,
                "display_name": files.display_name,
                "exists": document is not None,
                "revision": _revision(document),
                "updated_at": _file_mtime(files.env_path),
                "duplicate_keys": list(document.duplicate_keys) if document else [],
                "variables": variables,
                "groups": _groups_for(name),
                "custom_keys": custom_keys,
                "missing_template_keys": missing_template,
                "pending_restart": _pending_for(name),
                "backups": _backup_listing(name),
                "error": error,
            }
        )
    return {
        "targets": targets,
        "editable": reason is None,
        "read_only_reason": reason,
        "managed_restart": manager is not None,
        "manager": manager,
        "restart": {
            "available": manager is not None and reason is None,
            "reason": reason
            if reason is not None
            else (
                None
                if manager is not None
                else "Revora was not started by a supported launcher, so it cannot restart itself. Stop and start it manually."
            ),
        },
        "pending_restart": pending_restart(),
    }


def _groups_for(target: str) -> list[str]:
    from app.core.env_registry import BACKEND_GROUPS, FRONTEND_GROUPS

    return list(BACKEND_GROUPS if target == "backend" else FRONTEND_GROUPS)


def _file_mtime(path: Path) -> str | None:
    try:
        info = path.stat()
    except OSError:
        return None
    return datetime.fromtimestamp(info.st_mtime, UTC).isoformat()


def _normalize_changes(
    target: str, changes: dict[str, Any], *, managed: bool = False
) -> dict[str, str]:
    """Validate names, lock state and per-key syntax. Returns KEY -> value."""
    specs = _specs(target)
    normalized: dict[str, str] = {}
    for key, raw in changes.items():
        spec = specs.get(key)
        if spec is None:
            raise EnvironmentUnsupportedVariable(
                key, "it is not a variable Revora supports in this file."
            )
        if spec.target != target:
            raise EnvironmentUnsupportedVariable(key, "it belongs to the other file.")
        if spec.locked:
            raise EnvironmentUnsupportedVariable(
                key,
                spec.locked_reason or "Revora manages this value itself.",
            )
        if (
            target == "backend"
            and not managed
            and key in os.environ
        ):
            # Externally supplied (no Revora launcher owns this process):
            # the process value shadows the file, so writing the file
            # would silently save a value that never takes effect.
            raise EnvironmentUnsupportedVariable(
                key,
                "it is supplied by the process environment outside the "
                "managed launcher, which overrides backend/.env. Remove "
                "it from the process environment or start Revora with "
                "run.ps1/run.sh so the file is authoritative.",
            )
        if raw is None:
            value = ""
        elif isinstance(raw, bool):
            value = "true" if raw else "false"
        elif isinstance(raw, int) and not isinstance(raw, bool):
            value = str(raw)
        elif isinstance(raw, str):
            value = raw
        else:
            raise EnvironmentUnsupportedVariable(key, "the value must be text.")
        if value == "":
            normalized[key] = ""
            continue
        try:
            normalized[key] = validate_value(spec, value)
        except EnvValueError as exc:
            raise EnvironmentValidationFailed(
                [{"key": key, "message": str(exc)}]
            ) from exc
    return normalized


def _candidate_values(
    document: EnvDocument, changes: dict[str, str]
) -> dict[str, str]:
    candidate = dict(document.values())
    for key, value in changes.items():
        if value == "":
            candidate[key] = ""
        else:
            candidate[key] = value
    return candidate


def _apply_to_text(
    document: EnvDocument, changes: dict[str, str]
) -> tuple[str, list[str], list[str]]:
    """Return (new_text, changed_keys, appended_keys)."""
    text = document.text
    changed: list[str] = []
    appended_keys: list[str] = []
    for key in sorted(changes):
        value = changes[key]
        current = document.values().get(key)
        existing = document.has_key(key)
        if existing and current == value:
            continue
        if existing:
            text = replace_assignment(text, key, format_value(value))
        else:
            appended_keys.append(key)
        changed.append(key)
    if appended_keys:
        lines = [
            f"{key}={format_value(changes[key])}" for key in appended_keys
        ]
        block = (
            "# Added from the Revora Admin Portal.\n"
            + "\n".join(lines)
            + "\n"
        )
        text = append_block(text, block)
    return text, changed, appended_keys


def _restart_plan(
    target: str,
    specs: Iterable[EnvSpec],
    *,
    manager_available: bool,
    read_only: bool,
    changed_keys: Iterable[str] = (),
) -> dict[str, Any]:
    specs = list(specs)
    changed_keys = list(changed_keys)
    rebuild = any(spec.requires_rebuild for spec in specs)
    manual = any(spec.requires_manual_restart for spec in specs)
    switches_database = "DATABASE_URL" in changed_keys
    if target == "backend":
        if read_only:
            summary = "Rebuild and restart with `docker compose up -d --build`."
        elif manual:
            summary = (
                "Stop Revora and start it again with the launcher: this change alters "
                "how the process starts."
            )
        elif manager_available:
            summary = "Restart Revora to apply the change."
        else:
            summary = "Stop the backend and start Revora again to apply the change."
        if switches_database:
            summary += (
                " Changing DATABASE_URL switches which database Revora reads. If "
                "records live on the other backend, use the storage migration "
                "(Storage status) so nothing appears empty after the switch."
            )
        return {
            "target": "backend",
            "needs_backend_restart": True,
            "needs_frontend_restart": False,
            "needs_frontend_rebuild": False,
            "manual": manual or read_only,
            "summary": summary,
        }
    if rebuild:
        summary = (
            "The frontend bundles this value at build time: rebuild it "
            "(`npm run build` then restart, or restart `npm run dev`)."
        )
    elif read_only:
        summary = "Rebuild and restart with `docker compose up -d --build`."
    else:
        summary = "Restart the frontend dev server to apply the change."
    return {
        "target": "frontend",
        "needs_backend_restart": False,
        "needs_frontend_restart": True,
        "needs_frontend_rebuild": rebuild,
        "manual": read_only,
        "summary": summary,
    }


async def save_environment(
    *,
    target: str,
    changes: dict[str, Any],
    expected_revision: str | None,
    db: AsyncSession,
    admin_username: str,
    actor_id: str,
) -> dict[str, Any]:
    """Validate, back up and atomically write one environment file."""
    files, document = _load(target)
    reason = read_only_reason()
    if reason is not None:
        raise EnvironmentUnavailable(reason)
    if document is None:
        raise EnvironmentUnavailable(
            f"{files.display_name} does not exist. Start Revora with a supported "
            "launcher to create it from the template."
        )
    if expected_revision and expected_revision != document.digest():
        raise EnvironmentRevisionConflict(
            "The file changed on disk after it was loaded. Reload the page and retry."
        )

    normalized = _normalize_changes(
        target, changes, managed=manager_status() is not None
    )
    if not normalized:
        return {
            "target": target,
            "changed": False,
            "revision": document.digest(),
            "changed_keys": [],
            "restart": _restart_plan(
                target,
                [],
                manager_available=manager_status() is not None,
                read_only=False,
            ),
            "backup": None,
        }

    candidate = _candidate_values(document, normalized)
    report = (
        validate_backend_config(candidate)
        if target == "backend"
        else validate_frontend_config(candidate)
    )
    if not report.ok:
        raise EnvironmentValidationFailed([p.to_dict() for p in report.problems])

    text, changed_keys, appended = _apply_to_text(document, normalized)
    if not changed_keys:
        return {
            "target": target,
            "changed": False,
            "revision": document.digest(),
            "changed_keys": [],
            "restart": _restart_plan(
                target,
                [],
                manager_available=manager_status() is not None,
                read_only=False,
            ),
            "backup": None,
        }

    try:
        result = atomic_write_env(
            files.env_path,
            text,
            expected_digest=document.digest(),
            backup_dir=backups_dir(target),
        )
    except EnvFileConflict as exc:
        raise EnvironmentRevisionConflict(str(exc)) from exc
    except EnvFileError as exc:
        raise EnvironmentUnavailable(str(exc)) from exc

    specs = [specs_by_key for specs_by_key in _specs(target).values() if specs_by_key.key in changed_keys]
    plan = _restart_plan(
        target,
        specs,
        manager_available=manager_status() is not None,
        read_only=False,
        changed_keys=changed_keys,
    )
    cleared = sorted(key for key in changed_keys if normalized.get(key, "") == "")
    record_pending_restart(
        [
            {"target": target, "key": key, "action": "cleared" if key in cleared else "set"}
            for key in changed_keys
        ],
        requires_rebuild=plan["needs_frontend_rebuild"],
        requires_manual_restart=plan["manual"],
    )
    try:
        await admin_audit(
            db,
            action="admin.environment_updated",
            entity_type="environment_file",
            entity_id=target,
            actor_id=actor_id,
            details={
                "file": files.display_name,
                "keys": changed_keys,
                "cleared": cleared,
                "appended": appended,
                "revision": result.digest,
                "backup": result.backup_path.name if result.backup_path else None,
                "admin": admin_username,
                "restart_required": plan["summary"],
            },
            commit=True,
        )
    except Exception:
        # The file is already written; an audit failure must not make the caller
        # believe the save failed and retry into a conflict.
        pass

    return {
        "target": target,
        "changed": True,
        "revision": result.digest,
        "changed_keys": changed_keys,
        "appended_keys": appended,
        "backup": result.backup_path.name if result.backup_path else None,
        "restart": plan,
    }


def template_sync_preview(target: str) -> dict[str, Any]:
    files, document = _load(target)
    if document is None:
        raise EnvironmentUnavailable(f"{files.display_name} does not exist.")
    try:
        template = read_env_file(files.template_path, must_exist=True)
    except EnvFileError as exc:
        raise EnvironmentUnavailable(f"The template is unavailable: {exc}") from exc
    if template is None:
        raise EnvironmentUnavailable("The template is unavailable.")
    existing_keys = {entry.key for entry in document.entries}
    _block, additions = build_template_sync_block(
        template, _template_keys(target), existing_keys
    )
    specs = _specs(target)
    return {
        "target": target,
        "revision": document.digest(),
        "missing": [
            {
                "key": key,
                "label": specs[key].label,
                "group": specs[key].group,
                "description": specs[key].description,
                "default_display": (
                    None if specs[key].secret else (template.raw(key) or "")
                ),
                "secret": specs[key].secret,
            }
            for key in additions
            if key in specs
        ],
    }


async def apply_template_sync(
    *,
    target: str,
    expected_revision: str | None,
    db: AsyncSession,
    admin_username: str,
    actor_id: str,
) -> dict[str, Any]:
    files, document = _load(target)
    reason = read_only_reason()
    if reason is not None:
        raise EnvironmentUnavailable(reason)
    if document is None:
        raise EnvironmentUnavailable(f"{files.display_name} does not exist.")
    if expected_revision and expected_revision != document.digest():
        raise EnvironmentRevisionConflict(
            "The file changed on disk after it was loaded. Reload the page and retry."
        )
    template = read_env_file(files.template_path, must_exist=True)
    if template is None:
        raise EnvironmentUnavailable("The template is unavailable.")
    block, additions = build_template_sync_block(
        template, _template_keys(target), {entry.key for entry in document.entries}
    )
    if not additions:
        return {
            "target": target,
            "changed": False,
            "revision": document.digest(),
            "added_keys": [],
        }
    text = append_block(document.text, block, marker=SYNC_MARKER)
    try:
        result = atomic_write_env(
            files.env_path,
            text,
            expected_digest=document.digest(),
            backup_dir=backups_dir(target),
        )
    except EnvFileConflict as exc:
        raise EnvironmentRevisionConflict(str(exc)) from exc
    except EnvFileError as exc:
        raise EnvironmentUnavailable(str(exc)) from exc

    specs = [spec for spec in _specs(target).values() if spec.key in additions]
    plan = _restart_plan(
        target,
        specs,
        manager_available=manager_status() is not None,
        read_only=False,
        changed_keys=additions,
    )
    record_pending_restart(
        [{"target": target, "key": key, "action": "added"} for key in additions],
        requires_rebuild=plan["needs_frontend_rebuild"],
        requires_manual_restart=plan["manual"],
    )
    try:
        await admin_audit(
            db,
            action="admin.environment_template_synced",
            entity_type="environment_file",
            entity_id=target,
            actor_id=actor_id,
            details={
                "file": files.display_name,
                "added": additions,
                "revision": result.digest,
                "admin": admin_username,
            },
            commit=True,
        )
    except Exception:
        pass
    return {
        "target": target,
        "changed": True,
        "revision": result.digest,
        "added_keys": additions,
        "restart": plan,
    }
