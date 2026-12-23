"""Registry of the environment variables Revora actually supports.

Two separate files configure a local install:

* ``backend/.env``      -> read by :class:`app.core.config.Settings`
* ``frontend/.env.local`` -> read by Next.js / ``next.config.ts``

This module is the single place that says which names exist, what they mean,
whether they hold a secret, whether the Admin Portal may edit them, and which
runtime has to be restarted (or rebuilt) before a change takes effect.

The backend list is derived from ``Settings.model_fields`` so it can never drift
from the code: a setting only becomes editable by existing in the model. The
frontend list is explicit because Next.js has no equivalent declarative model —
only names that are statically referenced in the frontend source are listed.

Nothing here reads or returns a *value*. Callers combine a spec with the parsed
file to build the API response.
"""

from __future__ import annotations

import json
import math
import os
import re
import types
from dataclasses import dataclass, field
from enum import Enum
from functools import lru_cache
from typing import Any, Literal, get_args, get_origin
from urllib.parse import urlparse

from pydantic import ValidationError

# ``app.core.config`` instantiates ``Settings()`` at import time, which fails
# when the mandatory keys do not exist yet — exactly the state the first-run
# bootstrap runs in. The model is therefore imported lazily, inside the two
# functions that need it, so this module (and the bootstrap script) can be
# imported before the environment is complete.
EnvTarget = Literal["backend", "frontend"]

# Where a change takes effect. The UI turns this into an operator instruction.
RestartScope = Literal["none", "backend", "frontend", "full"]

MAX_VALUE_LENGTH = 8192
MAX_PRIVATE_KEY_LENGTH = 16_384

VALUE_KINDS = Literal[
    "text", "secret", "boolean", "integer", "decimal", "url", "origin", "enum", "json"
]

BOOLEAN_TRUE = {"true", "1", "yes", "on"}
BOOLEAN_FALSE = {"false", "0", "no", "off", ""}


@dataclass(frozen=True)
class EnvSpec:
    key: str
    target: EnvTarget
    group: str
    label: str
    description: str
    kind: str = "text"
    # Ships in the generated template (as opposed to advanced/consumed-only).
    in_template: bool = False
    # Mandatory for a working install; the bootstrap generates it when blank.
    bootstrap_required: bool = False
    # Value is never returned by the API, only its configured state.
    secret: bool = False
    # Read by server-side code only; must never reach browser JS.
    server_only: bool = False
    # Present in Settings but deliberately not editable from the Admin Portal.
    locked: bool = False
    locked_reason: str | None = None
    # Kept for upgrade compatibility but no longer read by the current code.
    deprecated: bool = False
    advanced: bool = False
    restart_scope: RestartScope = "backend"
    # NEXT_PUBLIC_* is inlined at build time: a restart is not enough.
    requires_rebuild: bool = False
    # Editing this changes where data lives or how the process starts.
    requires_manual_restart: bool = False
    choices: tuple[str, ...] = ()
    minimum: float | None = None
    maximum: float | None = None
    default: str | None = None

    @property
    def effective_scope(self) -> RestartScope:
        return self.restart_scope

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "target": self.target,
            "group": self.group,
            "label": self.label,
            "description": self.description,
            "kind": self.kind,
            "in_template": self.in_template,
            "required": self.bootstrap_required,
            "secret": self.secret,
            "server_only": self.server_only,
            "locked": self.locked,
            "locked_reason": self.locked_reason,
            "deprecated": self.deprecated,
            "advanced": self.advanced,
            "restart_scope": self.restart_scope,
            "requires_rebuild": self.requires_rebuild,
            "requires_manual_restart": self.requires_manual_restart,
            "choices": list(self.choices),
            "minimum": self.minimum,
            "maximum": self.maximum,
            "default": self.default,
        }


class EnvValueError(ValueError):
    """A value is syntactically invalid for its setting."""


# ---------------------------------------------------------------------------
# Ordering
# ---------------------------------------------------------------------------

BACKEND_GROUPS = (
    "Application",
    "Security keys",
    "Storage",
    "GitHub OAuth",
    "GitHub App",
    "Admin bootstrap",
    "CORS",
    "Deployment & local repositories",
    "Model endpoints",
    "kLLM",
    "kLLM Cloud",
    "Chat & limits",
    "Workers & sync",
    "Usage & analytics",
    "Advanced",
)

FRONTEND_GROUPS = ("Frontend runtime", "Site & SEO", "Advanced")


# ---------------------------------------------------------------------------
# Backend overlay metadata
# ---------------------------------------------------------------------------

_SECRET_BACKEND = {
    "SECRET_KEY",
    "JWT_SECRET_KEY",
    "ENCRYPTION_KEY",
    "GITHUB_CLIENT_SECRET",
    "GITHUB_APP_PRIVATE_KEY",
    "GITHUB_WEBHOOK_SECRET",
    "KLLM_GATEWAY_API_KEY",
    "KLLM_CLOUD_API_KEY",
    "ADMIN_BOOTSTRAP_PASSWORD",
    "ADMIN_BOOTSTRAP_PASSWORD_HASH",
    "DATABASE_URL",
    "REDIS_URL",
}

# Keys whose value must not be rotated through the portal: sessions, stored
# provider credentials and encrypted local data all depend on them.
_LOCKED_BACKEND = {
    "SECRET_KEY": "Used to derive internal signing material. Rotating it invalidates existing state; change it with backend/scripts/env_manager.py.",
    "JWT_SECRET_KEY": "Signs user session tokens. Rotating it signs every user out. Change it with backend/scripts/env_manager.py.",
    "ENCRYPTION_KEY": "Encrypts stored provider API keys. Rotating it makes existing credentials unreadable. Change it with backend/scripts/env_manager.py.",
}

# Changing these moves the database or the encryption boundary; the running
# process cannot pick them up with an in-app restart alone.
_MANUAL_RESTART = {
    "APP_ENV",
    "DEPLOYMENT_MODE",
    "DATABASE_URL",
    "REVORA_LOCAL_DATA_DIR",
    "REDIS_URL",
}

_BACKEND_GROUP_OVERRIDES: dict[str, str] = {
    "APP_NAME": "Application",
    "APP_ENV": "Application",
    "SECRET_KEY": "Security keys",
    "JWT_SECRET_KEY": "Security keys",
    "ENCRYPTION_KEY": "Security keys",
    "ENV_KEY_MODE": "Security keys",
    "DATABASE_URL": "Storage",
    "REVORA_LOCAL_DATA_DIR": "Storage",
    "REDIS_URL": "Storage",
    "DATABASE_POOL_SIZE": "Storage",
    "DATABASE_MAX_OVERFLOW": "Storage",
    "DATABASE_POOL_TIMEOUT": "Storage",
    "DATABASE_POOL_RECYCLE": "Storage",
    "GITHUB_CLIENT_ID": "GitHub OAuth",
    "GITHUB_CLIENT_SECRET": "GitHub OAuth",
    "GITHUB_APP_ID": "GitHub App",
    "GITHUB_APP_PRIVATE_KEY": "GitHub App",
    "GITHUB_WEBHOOK_SECRET": "GitHub App",
    "ADMIN_BOOTSTRAP_USERNAME": "Admin bootstrap",
    "ADMIN_BOOTSTRAP_PASSWORD": "Admin bootstrap",
    "ADMIN_BOOTSTRAP_PASSWORD_HASH": "Admin bootstrap",
    "CORS_ORIGINS": "CORS",
    "CORS_ORIGIN_REGEX": "CORS",
    "DEPLOYMENT_MODE": "Deployment & local repositories",
    "ALLOW_LOCAL_REPOSITORIES": "Deployment & local repositories",
    "LOCAL_NO_AUTH_MODE": "Deployment & local repositories",
    "LOCAL_REPO_ROOTS": "Deployment & local repositories",
    "LOCAL_REPO_ALLOW_UNC": "Deployment & local repositories",
    "LOCAL_REPO_FOLLOW_SYMLINKS": "Deployment & local repositories",
    "LOCAL_REPO_MAX_FILES": "Deployment & local repositories",
    "LOCAL_REPO_MAX_BYTES": "Deployment & local repositories",
    "LOCAL_REPO_MAX_PATH_DEPTH": "Deployment & local repositories",
    "LOCAL_ANALYSIS_CALL_BUDGET_MULTIPLIER": "Deployment & local repositories",
    "LOCAL_ANALYSIS_MAX_PASSES": "Deployment & local repositories",
    "LOCAL_ANALYSIS_PROVIDER_TIMEOUT_SECONDS": "Deployment & local repositories",
    "OPENAI_COMPATIBLE_ENABLED": "Model endpoints",
    "ALLOW_PRIVATE_MODEL_ENDPOINTS": "Model endpoints",
    "ALLOW_HTTP_SELF_HOSTED": "Model endpoints",
    "MODEL_ENDPOINT_ALLOWLIST": "Model endpoints",
    "MODEL_ENDPOINT_TIMEOUT_S": "Model endpoints",
    "MODEL_ENDPOINT_MAX_REDIRECTS": "Model endpoints",
    "KLLM_ENABLED": "kLLM",
    "KLLM_SERVER_URL": "kLLM",
    "KLLM_GATEWAY_API_KEY": "kLLM",
    "KLLM_STATE_TIMEOUT_S": "kLLM",
    "KLLM_TELEMETRY_TIMEOUT_S": "kLLM",
    "KLLM_CLOUD_ALLOW_HTTP": "kLLM Cloud",
    "KLLM_CLOUD_API_KEY": "kLLM Cloud",
    "KLLM_CLOUD_BASE_URL": "kLLM Cloud",
    "KLLM_CLOUD_DEFAULT_MODEL": "kLLM Cloud",
    "KLLM_CLOUD_DIAGNOSTICS": "kLLM Cloud",
    "KLLM_CLOUD_ENABLED": "kLLM Cloud",
    "KLLM_CLOUD_TIMEOUT": "kLLM Cloud",
    "CHAT_MAX_CONCURRENT_REQUESTS_PER_USER": "Chat & limits",
    "CHAT_LEASE_TTL_SECONDS": "Chat & limits",
    "RATE_LIMIT_LOGIN": "Chat & limits",
    "RATE_LIMIT_REGISTER": "Chat & limits",
    "JWT_ACCESS_TOKEN_EXPIRE_MINUTES": "Chat & limits",
    "PROVIDER_CONCURRENCY_LIMIT": "Chat & limits",
    "REVIEW_WORKER_ENABLED": "Workers & sync",
    "REVIEW_WORKER_CONCURRENCY": "Workers & sync",
    "REVIEW_WORKER_POLL_INTERVAL_SECONDS": "Workers & sync",
    "REVIEW_WORKER_SHUTDOWN_TIMEOUT_SECONDS": "Workers & sync",
    "OPERATION_WORKER_ENABLED": "Workers & sync",
    "OPERATION_WORKER_CONCURRENCY": "Workers & sync",
    "OPERATION_POLL_INTERVAL_SECONDS": "Workers & sync",
    "OPERATION_LEASE_SECONDS": "Workers & sync",
    "OPERATION_HEARTBEAT_SECONDS": "Workers & sync",
    "OPERATION_MAX_ATTEMPTS": "Workers & sync",
    "OPERATION_RETRY_BACKOFF_SECONDS": "Workers & sync",
    "OPERATION_JOB_RETENTION_DAYS": "Workers & sync",
    "ANALYSIS_EVENT_RETENTION_DAYS": "Workers & sync",
    "SYNC_RECOVERY_INTERVAL_MINUTES": "Workers & sync",
    "SYNC_TIER2_INTERVAL_MINUTES": "Workers & sync",
    "SYNC_TIER3_INTERVAL_MINUTES": "Workers & sync",
    "SYNC_TIER2_ACTIVE_DAYS": "Workers & sync",
    "PR_STATE_SYNC_INTERVAL_MINUTES": "Workers & sync",
    "GIT_CLONE_TIMEOUT_S": "Workers & sync",
    "GIT_CLONE_MAX_MB": "Workers & sync",
    "USAGE_ANALYTICS_ENABLED": "Usage & analytics",
    "LEGACY_USAGE_WRITES_ENABLED": "Usage & analytics",
}

_KIND_OVERRIDES: dict[str, str] = {
    "CORS_ORIGINS": "json",
    "CORS_ORIGIN_REGEX": "text",
    "KLLM_SERVER_URL": "url",
    "KLLM_CLOUD_BASE_URL": "url",
    "DEPLOYMENT_MODE": "enum",
    "APP_ENV": "enum",
}

_CHOICES: dict[str, tuple[str, ...]] = {
    "DEPLOYMENT_MODE": ("cloud", "self_hosted", "local"),
    "APP_ENV": ("development", "testing", "production"),
}

# Variables shipped by backend/.env.example (kept in sync with the template).
BACKEND_TEMPLATE_KEYS: tuple[str, ...] = (
    "APP_NAME",
    "APP_ENV",
    "REVIEW_WORKER_CONCURRENCY",
    "SECRET_KEY",
    "JWT_SECRET_KEY",
    "ENCRYPTION_KEY",
    "ENV_KEY_MODE",
    "DATABASE_URL",
    "REVORA_LOCAL_DATA_DIR",
    "REDIS_URL",
    "GITHUB_CLIENT_ID",
    "GITHUB_CLIENT_SECRET",
    "GITHUB_APP_ID",
    "GITHUB_APP_PRIVATE_KEY",
    "GITHUB_WEBHOOK_SECRET",
    "ADMIN_BOOTSTRAP_USERNAME",
    "ADMIN_BOOTSTRAP_PASSWORD",
    "CORS_ORIGINS",
    "DEPLOYMENT_MODE",
    "ALLOW_LOCAL_REPOSITORIES",
    "LOCAL_NO_AUTH_MODE",
    "LOCAL_REPO_ROOTS",
    "LOCAL_REPO_ALLOW_UNC",
    "LOCAL_REPO_FOLLOW_SYMLINKS",
    "LOCAL_REPO_MAX_FILES",
    "LOCAL_REPO_MAX_BYTES",
    "LOCAL_REPO_MAX_PATH_DEPTH",
    "OPENAI_COMPATIBLE_ENABLED",
    "ALLOW_PRIVATE_MODEL_ENDPOINTS",
    "MODEL_ENDPOINT_ALLOWLIST",
    "MODEL_ENDPOINT_TIMEOUT_S",
    "MODEL_ENDPOINT_MAX_REDIRECTS",
    "KLLM_ENABLED",
    "KLLM_SERVER_URL",
    "KLLM_GATEWAY_API_KEY",
    "KLLM_CLOUD_ENABLED",
    "KLLM_CLOUD_BASE_URL",
    "KLLM_CLOUD_API_KEY",
    "KLLM_CLOUD_ALLOW_HTTP",
    "KLLM_CLOUD_INPUT_COST_PER_1K",
    "KLLM_CLOUD_OUTPUT_COST_PER_1K",
)

_DEPRECATED_BACKEND = {
    "ENV_KEY_MODE": "Legacy key-storage mode. The current backend does not read it; keep the existing value when upgrading.",
    "PR_STATE_SYNC_INTERVAL_MINUTES": "Legacy sync interval. Use SYNC_RECOVERY_INTERVAL_MINUTES instead.",
}


@lru_cache(maxsize=1)
def backend_specs() -> dict[str, EnvSpec]:
    from app.core.config import Settings

    specs: dict[str, EnvSpec] = {}
    template = set(BACKEND_TEMPLATE_KEYS)
    for name, model_field in Settings.model_fields.items():
        group = _BACKEND_GROUP_OVERRIDES.get(name, "Advanced")
        kind = _KIND_OVERRIDES.get(name) or _infer_kind(model_field)
        description = (model_field.description or "").strip() or f"Revora setting {name}."
        default = _default_repr(model_field)
        deprecated = name in _DEPRECATED_BACKEND
        if name in _DEPRECATED_BACKEND:
            description = f"{_DEPRECATED_BACKEND[name]} {description}".strip()
        locked_reason = _LOCKED_BACKEND.get(name)
        specs[name] = EnvSpec(
            key=name,
            target="backend",
            group=group,
            label=_humanize(name),
            description=description,
            kind="secret" if name in _SECRET_BACKEND else kind,
            in_template=name in template,
            bootstrap_required=name in _LOCKED_BACKEND,
            secret=name in _SECRET_BACKEND,
            locked=locked_reason is not None,
            locked_reason=locked_reason,
            deprecated=deprecated,
            advanced=group == "Advanced",
            restart_scope="full" if name in _MANUAL_RESTART else "backend",
            requires_manual_restart=name in _MANUAL_RESTART,
            choices=_CHOICES.get(name, ()),
            minimum=_bound(model_field, "ge"),
            maximum=_bound(model_field, "le"),
            default=default,
        )

    # ENV_KEY_MODE is only present in the template for upgrade compatibility;
    # it is not a Settings field by design, so describe it explicitly.
    if "ENV_KEY_MODE" not in specs:
        specs["ENV_KEY_MODE"] = EnvSpec(
            key="ENV_KEY_MODE",
            target="backend",
            group="Security keys",
            label="Legacy key mode",
            description=_DEPRECATED_BACKEND["ENV_KEY_MODE"],
            kind="text",
            in_template=True,
            deprecated=True,
            locked=False,
        )
    return specs


def _infer_kind(model_field: Any) -> str:
    annotation = model_field.annotation
    origin = getattr(annotation, "__origin__", None)
    if origin is types.UnionType or origin is not None:
        args = [arg for arg in getattr(annotation, "__args__", ()) if arg is not type(None)]
        annotation = args[0] if len(args) == 1 else annotation
    if annotation is bool:
        return "boolean"
    if annotation is int:
        return "integer"
    if annotation is float:
        return "decimal"
    if origin is list or annotation is list:
        return "json"
    return "text"


def _default_repr(model_field: Any) -> str | None:
    default = model_field.default
    if default is None or repr(default) == "PydanticUndefined":
        return None
    if isinstance(default, bool):
        return "true" if default else "false"
    if isinstance(default, (list, tuple)):
        return json.dumps(list(default))
    if isinstance(default, Enum):
        return str(default.value)
    return str(default)


def _bound(model_field: Any, name: str) -> float | None:
    for constraint in getattr(model_field, "metadata", ()) or ():
        if type(constraint).__name__.lower() == name:
            try:
                return float(getattr(constraint, name))
            except (TypeError, ValueError):
                return None
    return None


_ACRONYMS = {"api": "API", "url": "URL", "uri": "URI", "id": "ID", "cors": "CORS", "jwt": "JWT", "kllm": "kLLM", "http": "HTTP", "llm": "LLM", "ui": "UI", "tls": "TLS", "db": "DB", "s": "S", "m": "M", "gcp": "GCP", "redis": "Redis", "github": "GitHub", "ai": "AI", "sse": "SSE", "csv": "CSV", "json": "JSON"}


def _humanize(key: str) -> str:
    words: list[str] = []
    for part in key.lower().split("_"):
        if not part:
            continue
        words.append(_ACRONYMS.get(part, part.capitalize()))
    return " ".join(words)


# ---------------------------------------------------------------------------
# Frontend registry (explicit)
# ---------------------------------------------------------------------------

FRONTEND_TEMPLATE_KEYS: tuple[str, ...] = (
    "NEXT_PUBLIC_USE_API_PROXY",
    "BACKEND_ORIGIN",
    "NEXT_PUBLIC_API_URL",
    "NEXT_PUBLIC_SITE_URL",
    "NEXT_PUBLIC_DOCS_URL",
    "GOOGLE_SITE_VERIFICATION",
)

_FRONTEND_SPECS: tuple[EnvSpec, ...] = (
    EnvSpec(
        key="NEXT_PUBLIC_USE_API_PROXY",
        target="frontend",
        group="Frontend runtime",
        label="Use same-origin API proxy",
        description=(
            "Keep this true: the browser calls the frontend origin and Next.js "
            "forwards /api/v1 to BACKEND_ORIGIN, which is what makes the HttpOnly "
            "session cookie work. Set false only for an explicit local debugging setup."
        ),
        kind="boolean",
        in_template=True,
        restart_scope="frontend",
        requires_rebuild=True,
        default="true",
    ),
    EnvSpec(
        key="BACKEND_ORIGIN",
        target="frontend",
        group="Frontend runtime",
        label="Backend origin (server only)",
        description=(
            "Where the Next.js server forwards /api/v1 requests. Server-side only: "
            "the value is never sent to the browser. Example: http://127.0.0.1:8000"
        ),
        kind="origin",
        in_template=True,
        secret=True,
        server_only=True,
        restart_scope="frontend",
        default="http://127.0.0.1:8000",
    ),
    EnvSpec(
        key="NEXT_PUBLIC_API_URL",
        target="frontend",
        group="Frontend runtime",
        label="Direct API base URL",
        description=(
            "Used only when the API proxy is disabled. It is compiled into the "
            "browser bundle, so changing it always requires a frontend rebuild."
        ),
        kind="url",
        in_template=True,
        advanced=True,
        restart_scope="frontend",
        requires_rebuild=True,
    ),
    EnvSpec(
        key="NEXT_PUBLIC_SITE_URL",
        target="frontend",
        group="Site & SEO",
        label="Public site URL",
        description=(
            "Canonical origin used for metadata, Open Graph tags and absolute links. "
            "Compiled into the browser bundle, so a change requires a rebuild."
        ),
        kind="url",
        in_template=True,
        restart_scope="frontend",
        requires_rebuild=True,
        default="http://localhost:3000",
    ),
    EnvSpec(
        key="NEXT_PUBLIC_DOCS_URL",
        target="frontend",
        group="Site & SEO",
        label="Documentation URL",
        description="Where the in-app documentation links point. Defaults to the bundled /docs site.",
        kind="url",
        in_template=True,
        restart_scope="frontend",
        requires_rebuild=True,
        default="/docs",
    ),
    EnvSpec(
        key="GOOGLE_SITE_VERIFICATION",
        target="frontend",
        group="Site & SEO",
        label="Google site verification token",
        description=(
            "Optional search-console verification token. Server-side only; it is "
            "emitted as a meta tag and never sent to browser JavaScript."
        ),
        kind="text",
        in_template=True,
        server_only=True,
        advanced=True,
        restart_scope="frontend",
        requires_rebuild=True,
    ),
    EnvSpec(
        key="NEXT_PUBLIC_GITHUB_REDIRECT_URI",
        target="frontend",
        group="Advanced",
        label="Legacy GitHub redirect URI",
        description=(
            "Read by older builds only. The current frontend derives the OAuth "
            "callback from the request origin; keep an existing value, do not add it."
        ),
        kind="url",
        advanced=True,
        deprecated=True,
        restart_scope="frontend",
        requires_rebuild=True,
    ),
)


@lru_cache(maxsize=1)
def frontend_specs() -> dict[str, EnvSpec]:
    return {spec.key: spec for spec in _FRONTEND_SPECS}


@lru_cache(maxsize=1)
def all_specs() -> dict[str, EnvSpec]:
    specs = dict(backend_specs())
    specs.update(frontend_specs())
    return specs


def spec_for(key: str) -> EnvSpec | None:
    return all_specs().get(key)


def specs_for(target: EnvTarget) -> dict[str, EnvSpec]:
    return backend_specs() if target == "backend" else frontend_specs()


def public_registry(target: EnvTarget) -> list[dict[str, Any]]:
    groups = BACKEND_GROUPS if target == "backend" else FRONTEND_GROUPS
    order = {group: index for index, group in enumerate(groups)}
    specs = sorted(
        specs_for(target).values(),
        key=lambda spec: (order.get(spec.group, len(order)), spec.key),
    )
    return [spec.to_public_dict() for spec in specs]


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------

_DRIVE_PATH_RE = re.compile(r"^[A-Za-z]:[\\/]")
_PEM_RE = re.compile(r"-----BEGIN [A-Z ]+-----")


def validate_value(spec: EnvSpec, raw: str) -> str:
    """Return the normalized textual value, or raise :class:`EnvValueError`.

    The result is the exact text to write into the env file *before* quoting
    is applied by the writer.
    """
    value = raw
    if "\x00" in value:
        raise EnvValueError("Values cannot contain NUL bytes.")
    if "\n" in value or "\r" in value:
        if spec.key == "GITHUB_APP_PRIVATE_KEY" and _PEM_RE.search(value):
            # A PEM key legitimately spans lines; write it as an escaped
            # single-line value so the file stays a valid dotenv document.
            pass
        else:
            raise EnvValueError("Values cannot contain line breaks.")
    limit = MAX_PRIVATE_KEY_LENGTH if spec.key == "GITHUB_APP_PRIVATE_KEY" else MAX_VALUE_LENGTH
    if len(value) > limit:
        raise EnvValueError(f"Value is longer than {limit} characters.")

    if spec.kind == "boolean":
        lowered = value.strip().lower()
        if lowered in BOOLEAN_TRUE:
            return "true"
        if lowered in BOOLEAN_FALSE:
            return "false"
        raise EnvValueError("Enter true or false.")

    if spec.kind == "integer":
        text = value.strip()
        try:
            number = int(text)
        except ValueError as exc:
            raise EnvValueError("Enter a whole number.") from exc
        _check_range(spec, number)
        return str(number)

    if spec.kind == "decimal":
        text = value.strip()
        try:
            number = float(text)
        except ValueError as exc:
            raise EnvValueError("Enter a number.") from exc
        if math.isnan(number) or math.isinf(number):
            raise EnvValueError("Enter a finite number.")
        _check_range(spec, number)
        return text

    if spec.kind == "enum":
        normalized = value.strip().lower().replace("-", "_")
        if normalized not in spec.choices:
            raise EnvValueError("Choose one of: " + ", ".join(spec.choices) + ".")
        return normalized

    if spec.kind == "json":
        text = value.strip()
        if not text:
            return ""
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError as exc:
            raise EnvValueError("Enter valid JSON.") from exc
        return json.dumps(parsed, separators=(",", ":"))

    if spec.kind in {"url", "origin"}:
        text = value.strip()
        if not text:
            return ""
        parsed = urlparse(text)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise EnvValueError("Enter an http:// or https:// URL.")
        return text.rstrip("/")

    if spec.key == "LOCAL_REPO_ROOTS":
        _validate_path_list(value)
        return value.strip()

    if spec.key == "GITHUB_APP_PRIVATE_KEY":
        text = value.strip()
        if text and not _PEM_RE.search(text):
            raise EnvValueError("Enter a PEM private key (-----BEGIN ...-----).")
        if text:
            parsed = _validate_pem(text)
            if not parsed:
                raise EnvValueError("The PEM private key could not be parsed.")
        return text

    if spec.key == "GITHUB_WEBHOOK_SECRET" and len(value) > 512:
        raise EnvValueError("Webhook secret is too long.")

    return value


def _check_range(spec: EnvSpec, number: float) -> None:
    if spec.minimum is not None and number < spec.minimum:
        raise EnvValueError(f"Value must be at least {spec.minimum:g}.")
    if spec.maximum is not None and number > spec.maximum:
        raise EnvValueError(f"Value must be at most {spec.maximum:g}.")


#: An environment-variable reference that survived expansion (``$VAR``,
#: ``${VAR}`` or ``%VAR%``) means the named variable is not defined.
# Every alternative is a fixed-shape variable reference, so matching is linear
# in the input length: the braced form accepts only an identifier (an earlier
# `[^}]+` backtracked polynomially on inputs like '${{' repeated many times).
_UNRESOLVED_VAR_RE = re.compile(
    r"\$[A-Za-z_][A-Za-z0-9_]*|\$\{[A-Za-z_][A-Za-z0-9_]*\}|%[A-Za-z_][A-Za-z0-9_]*%"
)


def _expand_configured_path(item: str) -> str:
    """Expand ``%VAR%``/``$VAR`` references and ``~`` home shorthand.

    Mirrors the runtime expansion in ``app.repositories.local_paths`` so a
    value accepted here resolves identically when repositories are opened.
    """
    return os.path.expanduser(os.path.expandvars(item))


def _validate_path_list(value: str) -> None:
    seen: dict[str, str] = {}
    for raw in re.split(r"[,\n]", value):
        item = raw.strip()
        if not item:
            continue
        expanded = _expand_configured_path(item)
        if _UNRESOLVED_VAR_RE.search(expanded):
            raise EnvValueError(
                f"'{item}' contains an environment variable that is not set. "
                "Use ~, an absolute path, or a variable defined on this host."
            )
        if not (_DRIVE_PATH_RE.match(expanded) or expanded.startswith(("/", "\\"))):
            raise EnvValueError(
                f"'{item}' is not an absolute path. Use absolute directories, "
                "~, or $HOME/%USERPROFILE% paths separated by commas."
            )
        # Duplicates compare after expansion/normalization, so '~' and the
        # home directory it stands for (or two spellings of one directory)
        # cannot both be stored.
        key = os.path.normcase(os.path.normpath(expanded))
        if key in seen:
            raise EnvValueError(
                f"'{item}' duplicates '{seen[key]}'. Each directory may be listed once."
            )
        seen[key] = item


def _validate_pem(text: str) -> bool:
    try:
        from cryptography.hazmat.primitives import serialization

        normalized = text.replace("\\n", "\n")
        serialization.load_pem_private_key(normalized.encode("utf-8"), password=None)
        return True
    except Exception:
        return False


def validate_encryption_key(value: str) -> str | None:
    """Return an error message when ``value`` is not a usable Fernet key."""
    if not value.strip():
        return "ENCRYPTION_KEY is required. The launcher generates it on first run."
    try:
        from cryptography.fernet import Fernet

        Fernet(value.strip().encode("utf-8"))
    except Exception:
        return "ENCRYPTION_KEY must be a 44-character url-safe base64 Fernet key."
    return None


def validate_jwt_key(value: str) -> str | None:
    if not value.strip():
        return "JWT_SECRET_KEY is required. The launcher generates it on first run."
    if len(value.encode("utf-8")) < 32:
        return "JWT_SECRET_KEY must be at least 32 bytes for HS256 signing."
    return None


# ---------------------------------------------------------------------------
# Whole-file validation
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class ConfigProblem:
    key: str
    message: str

    def to_dict(self) -> dict[str, str]:
        return {"key": self.key, "message": self.message}


@dataclass
class ValidationReport:
    problems: list[ConfigProblem] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "problems": [problem.to_dict() for problem in self.problems],
        }


def _is_json_field(annotation: Any) -> bool:
    """True when the env file must hold JSON for this field (lists, dicts)."""
    if annotation is None:
        return False
    if get_origin(annotation) in (list, set, frozenset, tuple, dict):
        return True
    return any(_is_json_field(arg) for arg in get_args(annotation))


def validate_backend_config(values: dict[str, str]) -> ValidationReport:
    """Validate a complete candidate backend configuration.

    Builds a fresh ``Settings`` from ``values`` so pydantic enforces every
    declared constraint (types, ranges, enums, cross-field rules) exactly as the
    running process would. Nothing is mutated and no secret is echoed: pydantic
    error messages are reduced to a field name and a short reason.
    """
    from app.core.config import Settings

    report = ValidationReport()
    for key in ("SECRET_KEY", "JWT_SECRET_KEY", "ENCRYPTION_KEY"):
        value = values.get(key, "")
        if not value.strip():
            report.problems.append(ConfigProblem(key, "Required. The launcher generates it on first run."))
    jwt_error = validate_jwt_key(values.get("JWT_SECRET_KEY", ""))
    if jwt_error:
        report.problems.append(ConfigProblem("JWT_SECRET_KEY", jwt_error))
    key_error = validate_encryption_key(values.get("ENCRYPTION_KEY", ""))
    if key_error:
        report.problems.append(ConfigProblem("ENCRYPTION_KEY", key_error))

    # A blank line in the file means "not configured", so it must not be passed
    # as an init value: pydantic would try to parse "" for a list/int field and
    # fail a save that only touched an unrelated key. The running app treats a
    # blank template entry the same way (it starts with the field's default).
    #
    # Values taken from a file are also *strings*. Env sources JSON-decode list
    # and dict fields, but init kwargs do not, so complex fields have to be
    # decoded here or every list setting (CORS_ORIGINS, ...) would look invalid.
    candidate: dict[str, Any] = {}
    for key, value in values.items():
        field_info = Settings.model_fields.get(key)
        if field_info is None or value == "":
            continue
        if _is_json_field(field_info.annotation):
            try:
                candidate[key] = json.loads(value)
            except json.JSONDecodeError:
                if not any(problem.key == key for problem in report.problems):
                    report.problems.append(
                        ConfigProblem(key, "Expected a comma-separated list like [\"a\", \"b\"].")
                    )
                continue
        else:
            candidate[key] = value
    try:
        # ``_env_file=None`` keeps the candidate authoritative: validation must
        # describe the file being saved, not a mixture of it and the one that
        # happens to be on disk right now.
        Settings(_env_file=None, **candidate)
    except ValidationError as exc:
        for error in exc.errors():
            raw_location = ".".join(str(part) for part in error.get("loc", ()))
            raw_message = str(error.get("msg", "Invalid value."))
            if raw_location:
                location = raw_location
            else:
                # Model-level validators report no field location, so the
                # error used to surface against a generic "configuration"
                # key and the operator could not tell which variable to
                # fix. Attribute it to the setting the message names
                # (e.g. validate_secrets names GITHUB_WEBHOOK_SECRET).
                location = next(
                    (
                        field_name
                        for field_name in Settings.model_fields
                        if field_name in raw_message
                    ),
                    "configuration",
                )
            if any(problem.key == location for problem in report.problems):
                continue
            if location == "GITHUB_WEBHOOK_SECRET" and (
                values.get("APP_ENV") or ""
            ).strip().lower() not in {"development", "testing", "production"}:
                # validate_secrets treats any non-development/testing value
                # as production-like, including a typo'd APP_ENV. That typo
                # is reported against APP_ENV itself below; attributing the
                # webhook requirement here too would be noise.
                continue
            message = _safe_message(raw_message)
            if location == "GITHUB_WEBHOOK_SECRET" and "must be set" in raw_message:
                message = (
                    "Required when APP_ENV=production: set a real "
                    "GITHUB_WEBHOOK_SECRET (the development default is "
                    "rejected in production)."
                )
            elif message.startswith("Value error, "):
                message = message.removeprefix("Value error, ")
            report.problems.append(ConfigProblem(location, message))
    except Exception:
        report.problems.append(
            ConfigProblem("configuration", "The settings could not be loaded. Check the values and try again.")
        )

    # Explicit production requirements the settings model cannot see: the
    # database engine refuses the embedded SQLite fallback when APP_ENV is
    # production (app/db/session.py), so saving that combination would only
    # fail at the next start. Report it here, against the variable to set.
    if (values.get("APP_ENV") or "").strip().lower() == "production":
        if not (values.get("DATABASE_URL") or "").strip():
            if not any(problem.key == "DATABASE_URL" for problem in report.problems):
                report.problems.append(
                    ConfigProblem(
                        "DATABASE_URL",
                        "Required when APP_ENV=production: set DATABASE_URL "
                        "(production refuses the embedded SQLite fallback).",
                    )
                )

    # DATABASE_URL is a real DSN, not free text: a typo only surfaces when the
    # next backend start fails to connect. Validate the shape here; the value
    # itself is never echoed.
    database_url = (values.get("DATABASE_URL") or "").strip()
    if (
        database_url
        and not database_url.startswith(
            ("postgresql://", "postgresql+asyncpg://", "sqlite")
        )
    ):
        if not any(problem.key == "DATABASE_URL" for problem in report.problems):
            report.problems.append(
                ConfigProblem(
                    "DATABASE_URL",
                    "Enter a PostgreSQL URL (postgresql+asyncpg://USER:PASSWORD@HOST:5432/NAME) "
                    "or an sqlite URL. Other databases are not supported.",
                )
            )

    for key, value in values.items():
        spec = spec_for(key)
        if spec is None or spec.target != "backend" or spec.locked:
            continue
        if key in {"JWT_SECRET_KEY", "ENCRYPTION_KEY", "SECRET_KEY"}:
            continue
        if value == "":
            continue
        if any(problem.key == key for problem in report.problems):
            continue
        try:
            validate_value(spec, value)
        except EnvValueError as exc:
            report.problems.append(ConfigProblem(key, str(exc)))
    return report


def validate_frontend_config(values: dict[str, str]) -> ValidationReport:
    report = ValidationReport()
    for key, value in values.items():
        spec = frontend_specs().get(key)
        if spec is None or not value:
            continue
        if spec.key == "BACKEND_ORIGIN" or spec.kind == "origin":
            parsed = urlparse(value)
            if parsed.scheme not in {"http", "https"} or not parsed.netloc:
                report.problems.append(
                    ConfigProblem(key, "Enter an http:// or https:// origin, for example http://127.0.0.1:8000.")
                )
            continue
        if action := _frontend_check(spec, value):
            report.problems.append(ConfigProblem(key, action))
    return report


def _frontend_check(spec: EnvSpec, value: str) -> str | None:
    if spec.kind == "boolean":
        if value.strip().lower() not in BOOLEAN_TRUE | BOOLEAN_FALSE:
            return "Enter true or false."
        return None
    if spec.kind == "url" and value.strip().startswith(("http://", "https://")):
        parsed = urlparse(value.strip())
        if not parsed.netloc:
            return "Enter a valid URL."
        return None
    if spec.kind == "url" and value.strip().startswith("/"):
        return None
    if spec.kind == "url":
        return "Enter an http:// or https:// URL, or a path starting with /."
    try:
        validate_value(spec, value)
    except EnvValueError as exc:
        return str(exc)
    return None


_SECRET_ECHO_RE = re.compile(
    r"(sk-[A-Za-z0-9]|ghp_|github_pat_|-----BEGIN|postgres(?:ql)?\+asyncpg://[^@]*:)"
)


def _safe_message(message: str) -> str:
    """Strip anything that could echo a submitted value back to the client."""
    text = re.sub(r"input_value=.*", "", str(message)).strip()
    text = text.split("\n")[0]
    if _SECRET_ECHO_RE.search(text) or "Input should be" in text:
        return "Invalid value for this setting."
    return text[:200]
