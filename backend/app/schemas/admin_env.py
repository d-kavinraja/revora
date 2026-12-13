"""Request/response models for the Admin Portal environment editor.

Secret values never appear in these models on the way out: a secret is described
by ``secret``/``configured``/``masked`` only. On the way in a value may be
``null`` (clear the variable) or a string.
"""

from typing import Any, Literal

from pydantic import BaseModel, Field

EnvTargetName = Literal["backend", "frontend"]


class EnvVariableRead(BaseModel):
    key: str
    label: str
    description: str
    group: str
    kind: str
    in_template: bool
    required: bool
    secret: bool
    server_only: bool
    locked: bool
    locked_reason: str | None = None
    deprecated: bool
    advanced: bool
    choices: list[str] = Field(default_factory=list)
    minimum: float | None = None
    maximum: float | None = None
    default: str | None = None
    # File state. ``value`` is null for secrets and for variables absent from
    # the file; it is never a decrypted or derived value.
    present: bool
    configured: bool
    value: str | None = None
    masked: str | None = None
    editable: bool
    source: str
    # True when the process environment supplies the effective value and
    # the file entry is therefore shadowed (backend target only).
    process_override: bool = False
    # True when a process override comes from the managed launcher session
    # (which drops it on restart), so the file value stays editable.
    override_managed: bool = False
    # True when no configured value exists and the field default applies.
    using_default: bool = False
    restart_scope: str
    requires_rebuild: bool
    requires_manual_restart: bool


class EnvPendingRestartRead(BaseModel):
    saved_at: str | None = None
    keys: list[str] = Field(default_factory=list)
    requires_rebuild: bool = False
    requires_manual_restart: bool = False


class EnvBackupRead(BaseModel):
    name: str
    size: int
    modified_at: str


class EnvTargetRead(BaseModel):
    target: EnvTargetName
    display_name: str
    exists: bool
    revision: str
    updated_at: str | None = None
    duplicate_keys: list[str] = Field(default_factory=list)
    variables: list[EnvVariableRead]
    groups: list[str]
    custom_keys: list[str] = Field(default_factory=list)
    missing_template_keys: list[str] = Field(default_factory=list)
    pending_restart: EnvPendingRestartRead | None = None
    backups: list[EnvBackupRead] = Field(default_factory=list)
    error: str | None = None


class EnvManagerRead(BaseModel):
    pid: int | None = None
    state: str | None = None
    started_at: str | None = None


class EnvRestartAvailability(BaseModel):
    available: bool
    reason: str | None = None


class EnvOverviewRead(BaseModel):
    targets: list[EnvTargetRead]
    editable: bool
    read_only_reason: str | None = None
    managed_restart: bool
    manager: EnvManagerRead | None = None
    restart: EnvRestartAvailability
    pending_restart: EnvPendingRestartRead | None = None


class EnvUpdateRequest(BaseModel):
    expected_revision: str | None = Field(
        default=None,
        max_length=128,
        description="sha256 of the file as loaded; refuses a stale overwrite.",
    )
    changes: dict[str, str | None] = Field(
        default_factory=dict,
        max_length=200,
        description="KEY -> new value, or null/empty string to clear it.",
    )


class EnvRestartPlanRead(BaseModel):
    target: str
    needs_backend_restart: bool
    needs_frontend_restart: bool
    needs_frontend_rebuild: bool
    manual: bool
    summary: str


class EnvUpdateResponse(BaseModel):
    target: EnvTargetName
    changed: bool
    revision: str
    changed_keys: list[str] = Field(default_factory=list)
    appended_keys: list[str] = Field(default_factory=list)
    backup: str | None = None
    restart: EnvRestartPlanRead


class EnvTemplateItem(BaseModel):
    key: str
    label: str
    group: str
    description: str
    default_display: str | None = None
    secret: bool


class EnvTemplatePreview(BaseModel):
    target: EnvTargetName
    revision: str
    missing: list[EnvTemplateItem]


class EnvTemplateApplyRequest(BaseModel):
    expected_revision: str | None = Field(default=None, max_length=128)


class EnvTemplateApplyResponse(BaseModel):
    target: EnvTargetName
    changed: bool
    revision: str
    added_keys: list[str] = Field(default_factory=list)
    restart: EnvRestartPlanRead | None = None


class EnvValidationProblem(BaseModel):
    key: str
    message: str


class EnvProblemResponse(BaseModel):
    detail: str
    problems: list[EnvValidationProblem] = Field(default_factory=list)


class RestartRequest(BaseModel):
    reason: str | None = Field(default=None, max_length=200)


class RestartAccepted(BaseModel):
    status: str = "accepted"
    request_id: str
    requested_at: str


class RestartStatusRead(BaseModel):
    managed: bool
    available: bool
    reason: str | None = None
    pending_restart: EnvPendingRestartRead | None = None
    last_restart: dict[str, Any] | None = None
    in_progress: bool = False
