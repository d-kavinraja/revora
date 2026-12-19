"""Application configuration.

All secrets are required via environment variables.
No hardcoded defaults for security-sensitive values.
"""

from pathlib import Path

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# ``backend/.env``, resolved from this file rather than from the process working
# directory. Launchers, Alembic and ``python -m app`` are started from different
# directories; a relative env_file made the backend silently use a different
# (or no) configuration depending on where it was launched from.
BACKEND_ROOT = Path(__file__).resolve().parents[2]
ENV_FILE = BACKEND_ROOT / ".env"


def _kllm_gcp_config_defaults() -> tuple[str, str | None]:
    try:
        import json
        from pathlib import Path
        p = Path.home() / ".config" / "kllm-gcp" / "config.json"
        if p.is_file():
            data = json.loads(p.read_text(encoding="utf-8"))
            relay = str(data.get("relay_url") or "").strip()
            key = str(data.get("api_key") or "").strip() or None
            return relay, key
    except Exception:
        pass
    return "", None



class Settings(BaseSettings):
    """Application settings loaded from environment variables."""

    # App Settings
    APP_NAME: str = "Revora"
    APP_ENV: str = "development"

    # CORS
    CORS_ORIGINS: list[str] = [
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "http://localhost:3001",
        "http://127.0.0.1:3001",
        "http://localhost:3002",
        "http://127.0.0.1:3002",
    ]

    # Optional regex for additional allowed origins. In development this
    # defaults to any localhost/127.0.0.1 port so Vite/Next can pick an
    # arbitrary port without a 400 preflight. Never set this to a wildcard
    # in production.
    CORS_ORIGIN_REGEX: str | None = Field(
        default=None,
        description="Optional regex for allowed CORS origins.",
    )

    # Security - REQUIRED, no defaults for secrets
    SECRET_KEY: str = Field(
        ...,
        description='Application secret key. Generate with: python -c "import secrets; print(secrets.token_urlsafe(32))"',
    )
    JWT_SECRET_KEY: str = Field(
        ...,
        description='JWT signing key. Generate with: python -c "import secrets; print(secrets.token_urlsafe(32))"',
    )
    ENCRYPTION_KEY: str = Field(
        ...,
        description='Fernet encryption key. Generate with: python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"',
    )

    # Database - REQUIRED
    DATABASE_URL: str = Field(
        default="",
        description=(
            "PostgreSQL async connection string. Empty on a local-first install: "
            "the app then runs on embedded SQLite inside REVORA_LOCAL_DATA_DIR."
        ),
    )
    REVORA_LOCAL_DATA_DIR: str = Field(
        default="",
        description=(
            "Directory for the local workspace (SQLite database, usage log, "
            "analysis runs). Defaults to ~/.revora/local-workspace."
        ),
    )

    # Database pool (optional; only applied when set)
    DATABASE_POOL_SIZE: int | None = Field(
        default=None, description="SQLAlchemy pool size (None = driver default)"
    )
    DATABASE_MAX_OVERFLOW: int | None = Field(
        default=None, description="SQLAlchemy max overflow (None = driver default)"
    )
    DATABASE_POOL_TIMEOUT: float | None = Field(
        default=None, description="SQLAlchemy pool checkout timeout seconds (None = default)"
    )
    DATABASE_POOL_RECYCLE: int | None = Field(
        default=None,
        description="SQLAlchemy pool recycle seconds (None = default; set e.g. 300 for Neon)",
    )

    # Security
    ALLOW_HTTP_SELF_HOSTED: bool = Field(
        default=False,
        description="Allow HTTP for self-hosted providers like Ollama. Set to true only for local development.",
    )

    # kLLM managed local inference (server-owned provider).
    # Disabled by default: every routing, mapping, execution and dashboard
    # path stays gated until an operator opts in. The seeded `kllm` provider
    # row is also disabled, so enabling requires BOTH this flag and an admin
    # enabling the provider (never a half-enabled state).
    KLLM_ENABLED: bool = Field(
        default=False,
        description="Enable the managed local kLLM provider and dashboard",
    )
    KLLM_SERVER_URL: str = Field(
        default="http://127.0.0.1:8080",
        description="Server-side base URL of the kLLM relay (never sent to clients)",
    )
    # Optional server-side gateway key for non-loopback kLLM deployments.
    # Local (127.0.0.1) requests need no key. Never exposed by the API.
    KLLM_GATEWAY_API_KEY: str | None = Field(
        default=None,
        description="Optional server-side kLLM gateway key (never exposed)",
    )
    KLLM_STATE_TIMEOUT_S: float = Field(
        default=8.0, ge=1.0, description="Timeout for kLLM state/backends reads"
    )
    KLLM_TELEMETRY_TIMEOUT_S: float = Field(
        default=5.0, ge=1.0, description="Timeout for kLLM telemetry reads"
    )

    # kLLM Cloud (Revora-managed remote kLLM relay over the GCP gateway).
    # A completely separate provider from the local managed kLLM: its own
    # namespace (kllm-cloud:<model>), its own relay, its own credentials and
    # its own per-model approval catalogue. Disabled by default; enabling needs
    # BOTH this flag and an admin enabling the `kllm-cloud` provider row.
    # Only three relay endpoints are ever used: GET /v1/models (catalogue +
    # liveness), GET /health (backend-warm probe) and POST /v1/chat/completions.
    KLLM_CLOUD_ENABLED: bool = Field(
        default=False,
        description="Enable the Revora-managed kLLM Cloud provider",
    )
    KLLM_CLOUD_BASE_URL: str = Field(
        default="",
        description="Server-side origin of the kLLM Cloud relay (never sent to clients)",
    )
    KLLM_CLOUD_API_KEY: str | None = Field(
        default=None,
        description="Optional server-side gateway key for the kLLM Cloud relay (never exposed)",
    )
    KLLM_CLOUD_DEFAULT_MODEL: str = Field(
        default="qwen3.8-27b",
        description="Fallback default model for kLLM Cloud when no approved model is chosen",
    )
    KLLM_CLOUD_TIMEOUT: float = Field(
        default=300.0,
        ge=1.0,
        description="Read timeout backstop for kLLM Cloud inference and probe requests",
    )
    KLLM_CLOUD_CONNECT_TIMEOUT_S: float = Field(
        default=10.0, ge=1.0, description="Connect timeout for kLLM Cloud requests"
    )
    KLLM_CLOUD_CONCURRENCY_LIMIT: int = Field(
        default=4, ge=1, description="Global cap on concurrent kLLM Cloud inference requests"
    )
    KLLM_CLOUD_QUEUE_TIMEOUT_S: float = Field(
        default=30.0, ge=0.0, description="Max time a kLLM Cloud request waits for a permit"
    )
    # Cloud-only stream deadlines (seconds). These are service-level deadlines,
    # distinct from the per-read transport timeout KLLM_CLOUD_TIMEOUT. They are
    # deliberately Cloud-specific so local kLLM / Hosted Ollama keep their
    # existing behaviour. The prefill deadline is absolute from request start and
    # is NOT reset by relay keepalives or by status events.
    KLLM_CLOUD_FIRST_TOKEN_TIMEOUT_S: float = Field(
        default=120.0,
        ge=1.0,
        le=600.0,
        description="Absolute prefill deadline for a kLLM Cloud request (seconds)",
    )
    KLLM_CLOUD_IDLE_TIMEOUT_S: float = Field(
        default=60.0,
        ge=1.0,
        le=600.0,
        description="Content-idle deadline for a kLLM Cloud request (seconds)",
    )
    KLLM_CLOUD_TOTAL_TIMEOUT_S: float = Field(
        default=180.0,
        ge=1.0,
        le=600.0,
        description="Absolute total deadline for a kLLM Cloud request (seconds)",
    )
    KLLM_CLOUD_STATUS_INTERVAL_S: float = Field(
        default=15.0,
        ge=1.0,
        le=120.0,
        description="Minimum interval between client-visible Cloud waiting status events",
    )
    KLLM_CLOUD_DIAGNOSTICS: bool = Field(
        default=False,
        description="Enable developer-only Cloud Chat timing diagnostics (no message content)",
    )
    KLLM_CLOUD_PROBE_TIMEOUT_S: float = Field(
        default=12.0,
        ge=2.0,
        le=60.0,
        description="Timeout for bounded model-readiness verification probes",
    )
    KLLM_CLOUD_CATALOG_CACHE_TTL: float = Field(
        default=60.0, ge=1.0, description="TTL for the kLLM Cloud catalogue snapshot"
    )
    KLLM_CLOUD_ALLOW_HTTP: bool = Field(
        default=False,
        description="Allow plain-HTTP kLLM Cloud relay URLs (development/testing only)",
    )
    # Cost policy for the Revora-managed relay. The relay billing model is not
    # documented in this repository, so the default follows the existing
    # managed-provider convention (kllm / ollama_cloud: zero marginal cost).
    # An operator billed per token sets the real rates here instead of relying
    # on the generic fallback used for unknown third-party providers.
    KLLM_CLOUD_INPUT_COST_PER_1K: float = Field(
        default=0.0,
        ge=0.0,
        description="Optional kLLM Cloud input cost per 1K tokens (USD)",
    )
    KLLM_CLOUD_OUTPUT_COST_PER_1K: float = Field(
        default=0.0,
        ge=0.0,
        description="Optional kLLM Cloud output cost per 1K tokens (USD)",
    )

    # Deployment and local-repository capability policy.
    #
    # One application serves Cloud, self-hosted and developer-local installs.
    # These switches decide which *capabilities* are offered in this deployment;
    # they never select a second runtime, backend or database.
    DEPLOYMENT_MODE: str = Field(
        default="self_hosted",
        description="Deployment profile: cloud, self_hosted, or local",
    )
    ALLOW_LOCAL_REPOSITORIES: bool = Field(
        default=False,
        description="Enable registration of repositories from local filesystem paths",
    )
    LOCAL_NO_AUTH_MODE: bool = Field(
        default=True,
        description=(
            "Allow a zero-sign-in local workspace session (POST /auth/local-session) "
            "so a self-hosted install can browse and analyse local checkouts without "
            "GitHub OAuth. Ignored in cloud deployments."
        ),
    )
    LOCAL_REPO_ROOTS: str = Field(
        default="",
        description=(
            "Comma-separated directories that local repositories must live under. "
            "Each entry may be absolute or use ~ / $HOME / %USERPROFILE% "
            "expansion, resolved on the host running the backend."
        ),
    )
    LOCAL_REPO_ALLOW_UNC: bool = Field(
        default=False,
        description="Allow Windows UNC repository roots (disabled by default)",
    )
    LOCAL_REPO_FOLLOW_SYMLINKS: bool = Field(
        default=False,
        description="Allow symlinks/junctions inside local repository roots",
    )
    LOCAL_REPO_MAX_FILES: int = Field(
        default=20000, ge=1, le=200000, description="Maximum files analysed in a local repository"
    )
    LOCAL_REPO_MAX_BYTES: int = Field(
        default=250 * 1024 * 1024,
        ge=1,
        description="Maximum repository bytes accepted for a local repository",
    )
    LOCAL_REPO_MAX_PATH_DEPTH: int = Field(
        default=32, ge=1, le=128, description="Maximum relative path depth inside a local repository"
    )
    LOCAL_ANALYSIS_CALL_BUDGET_MULTIPLIER: int = Field(
        default=2,
        ge=1,
        le=10,
        description=(
            "Maximum LLM calls a single local analysis run may make, as a "
            "multiple of its AI task count. Exceeding it degrades the run "
            "instead of fanning out and exhausting a daily provider quota."
        ),
    )
    LOCAL_ANALYSIS_MAX_PASSES: int = Field(
        default=2,
        ge=1,
        le=5,
        description=(
            "Maximum evidence passes one AI capability may take. An extra pass "
            "is only used when the model ceiling dropped evidence the task "
            "needs, and it is still charged to "
            "LOCAL_ANALYSIS_CALL_BUDGET_MULTIPLIER, so passes can never fan "
            "out past the run budget."
        ),
    )
    LOCAL_ANALYSIS_PROVIDER_TIMEOUT_SECONDS: float = Field(
        default=180.0,
        gt=0,
        allow_inf_nan=False,
        description=(
            "Wall-clock ceiling for one provider completion call, covering the "
            "first attempt, every bounded repair and every evidence pass. A "
            "call that exceeds it is cancelled and reported as a provider "
            "timeout - never silently retried, and never left holding a worker."
        ),
    )

    # OpenAI-compatible model-endpoint policy. Private endpoints are never
    # reachable from Cloud unless an operator explicitly allowlists them;
    # self-hosted/local deployments may opt in for LAN Ollama and gateways.
    OPENAI_COMPATIBLE_ENABLED: bool = Field(
        default=False,
        description="Allow user-defined OpenAI-compatible endpoints",
    )
    ALLOW_PRIVATE_MODEL_ENDPOINTS: bool = Field(
        default=False,
        description="Allow model endpoints on private/loopback networks (self-hosted/local only)",
    )
    MODEL_ENDPOINT_ALLOWLIST: str = Field(
        default="",
        description="Comma-separated hostnames allowed as model endpoints in any deployment mode",
    )
    MODEL_ENDPOINT_TIMEOUT_S: float = Field(
        default=10.0, ge=1.0, le=60.0, description="Timeout for model endpoint discovery"
    )
    MODEL_ENDPOINT_MAX_REDIRECTS: int = Field(
        default=0, ge=0, le=3, description="Redirects allowed when probing model endpoints"
    )
    # Chat concurrency and lease lifecycle (in-process, per worker). A user may
    # stream a bounded number of chats at once; one chat stays single-flight and
    # other users are always isolated. Expired leases are recovered lazily on the
    # next admission, so a crashed worker cannot reserve capacity past the TTL.
    CHAT_MAX_CONCURRENT_REQUESTS_PER_USER: int = Field(
        default=2,
        ge=1,
        le=10,
        description="Maximum concurrent chat generations per user",
    )
    CHAT_LEASE_TTL_SECONDS: float = Field(
        default=900.0,
        ge=30.0,
        description="Chat lease TTL; an abandoned lease is recovered after this",
    )

    # Redis (optional)
    REDIS_URL: str | None = Field(
        default=None, description="Redis connection string for caching and queues"
    )

    # GitHub OAuth - REQUIRED for login
    GITHUB_CLIENT_ID: str | None = Field(
        default=None, description="GitHub OAuth App Client ID"
    )
    GITHUB_CLIENT_SECRET: str | None = Field(
        default=None, description="GitHub OAuth App Client Secret"
    )

    # GitHub App - REQUIRED for repository access
    GITHUB_APP_ID: str | None = Field(default=None, description="GitHub App ID")
    GITHUB_APP_PRIVATE_KEY: str | None = Field(
        default=None, description="GitHub App private key (PEM format)"
    )
    GITHUB_WEBHOOK_SECRET: str = Field(
        default="dev_webhook_secret",
        description="GitHub webhook signature verification secret",
    )

    # Usage & Analytics
    # Master flag for usage tracking and analytics subsystem.
    # Default True; admins may disable at runtime via the Admin Portal
    # (persisted in platform_settings['usage_analytics']).
    USAGE_ANALYTICS_ENABLED: bool = Field(
        default=True,
        description="Default master flag for usage tracking and analytics subsystem",
    )

    # Legacy usage-write switch (Phase 5). The new llm_request_log recorder is
    # the intended source for the Usage/Analytics dashboards, but the legacy
    # llm_token_usage table still feeds old readers and admin totals. This
    # switch only stops *new* legacy writes; it never gates llm_request_log
    # recording and never changes historical rows or readers. Default True
    # keeps every existing deployment on the current dual-write path. Set
    # LEGACY_USAGE_WRITES_ENABLED=false and restart the backend to stop new
    # legacy rows, and set it back to True (or remove the override) and restart
    # to resume them; no database restore or migration is needed either way.
    LEGACY_USAGE_WRITES_ENABLED: bool = Field(
        default=True,
        description=(
            "Write new rows to the legacy llm_token_usage table. Does not "
            "affect llm_request_log recording, historical rows, or readers."
        ),
    )

    # Rate Limiting
    RATE_LIMIT_LOGIN: int = Field(default=5, description="Login attempts per minute")
    RATE_LIMIT_REGISTER: int = Field(
        default=3, description="Registration attempts per minute"
    )

    # JWT
    JWT_ACCESS_TOKEN_EXPIRE_MINUTES: int = Field(
        default=1440, description="JWT token expiry in minutes"  # 1 day
    )

    # Admin console bootstrap (optional; values never committed).
    # If ADMIN_BOOTSTRAP_USERNAME is set and no admin with that username
    # exists, startup creates it from one of the password fields. An
    # existing admin is never overwritten or rotated implicitly.
    ADMIN_BOOTSTRAP_USERNAME: str | None = Field(
        default=None, description="Optional admin username provisioned at startup"
    )
    ADMIN_BOOTSTRAP_PASSWORD: str | None = Field(
        default=None, description="Bootstrap admin password (env only, never committed)"
    )
    ADMIN_BOOTSTRAP_PASSWORD_HASH: str | None = Field(
        default=None, description="Bcrypt hash alternative to ADMIN_BOOTSTRAP_PASSWORD"
    )

    # Real-time / background sync
    PR_STATE_SYNC_INTERVAL_MINUTES: int = Field(
        default=3,
        description="DEPRECATED — alias for SYNC_RECOVERY_INTERVAL_MINUTES (kept for back-compat)",
    )
    # Persistent operation worker (Render Free: runs inside the web process).
    OPERATION_WORKER_ENABLED: bool = Field(default=True, description="Enable the persistent operation worker")
    OPERATION_WORKER_CONCURRENCY: int = Field(default=1, description="Max concurrent operation jobs")
    OPERATION_POLL_INTERVAL_SECONDS: float = Field(default=1.0, description="Operation worker poll interval")
    OPERATION_LEASE_SECONDS: int = Field(default=90, description="Operation job lease duration")
    OPERATION_HEARTBEAT_SECONDS: int = Field(default=15, description="Operation job heartbeat interval")
    OPERATION_MAX_ATTEMPTS: int = Field(default=3, description="Maximum operation job attempts")
    OPERATION_RETRY_BACKOFF_SECONDS: int = Field(default=15, description="Base retry backoff")
    OPERATION_JOB_RETENTION_DAYS: int = Field(default=7, description="Finished operation job retention")
    ANALYSIS_EVENT_RETENTION_DAYS: int = Field(
        default=30,
        description="Analysis SSE event retention after its job finished",
    )

    # Review worker (PostgreSQL-backed job queue). When REVIEW_WORKER_ENABLED is
    # False the FastAPI lifespan does not start an in-process worker (use this
    # when a dedicated worker service/container runs instead). Concurrency is
    # the maximum number of review jobs executed simultaneously by one worker
    # process; keep the default at 1 for backward compatibility.
    REVIEW_WORKER_ENABLED: bool = Field(
        default=True, description="Start the review worker inside this process"
    )
    REVIEW_WORKER_CONCURRENCY: int = Field(
        default=5,
        ge=1,
        le=5,
        description="Max simultaneous review jobs per worker process (max 5)",
    )
    REVIEW_WORKER_POLL_INTERVAL_SECONDS: float = Field(
        default=2.0, ge=0.1, description="Review worker queue poll interval"
    )
    REVIEW_WORKER_SHUTDOWN_TIMEOUT_SECONDS: int = Field(
        default=300,
        ge=10,
        description="Graceful shutdown window for active reviews on worker stop",
    )

    # Per-provider LLM concurrency. Each provider gets its own semaphore so
    # that N concurrent reviews do not overwhelm a single provider's rate
    # limit. Applies to the LLM call only, not the whole review.
    PROVIDER_CONCURRENCY_LIMIT: int = Field(
        default=3, ge=1, le=5, description="Max concurrent LLM calls per provider (max 5)"
    )
    # Tier 1: repos with open PRs / new repos — every N minutes.
    SYNC_RECOVERY_INTERVAL_MINUTES: int = Field(
        default=3,
        description="Minutes between background sync passes for active repos (0 disables)",
    )
    # Tier 2: repos updated in the last SYNC_TIER2_ACTIVE_DAYS days.
    SYNC_TIER2_INTERVAL_MINUTES: int = Field(
        default=15,
        description="Minutes between sync passes for recently-updated repos (0 disables)",
    )
    # Tier 3: everything else.
    SYNC_TIER3_INTERVAL_MINUTES: int = Field(
        default=60,
        description="Minutes between sync passes for remaining repos (0 disables)",
    )
    SYNC_TIER2_ACTIVE_DAYS: int = Field(
        default=7,
        description="A repo counts as 'recently updated' if synced within this many days",
    )

    GIT_CLONE_TIMEOUT_S: int = Field(
        default=120, description="Hard timeout for a single git clone operation"
    )
    GIT_CLONE_MAX_MB: int = Field(
        default=250, description="Maximum on-disk size of a cloned repository"
    )

    model_config = SettingsConfigDict(
        env_file=str(ENV_FILE),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @field_validator("DEPLOYMENT_MODE")
    @classmethod
    def _validate_deployment_mode(cls, value: str) -> str:
        mode = (value or "").strip().lower().replace("-", "_")
        if mode not in {"cloud", "self_hosted", "local"}:
            raise ValueError("DEPLOYMENT_MODE must be cloud, self_hosted, or local.")
        return mode

    def deployment_mode(self) -> str:
        """Normalized deployment profile."""
        return (self.DEPLOYMENT_MODE or "self_hosted").strip().lower().replace("-", "_")

    def local_repo_root_list(self) -> list[str]:
        """Configured allowed roots, accepting commas or newlines as separators."""
        raw = (self.LOCAL_REPO_ROOTS or "").replace("\n", ",")
        return [item.strip() for item in raw.split(",") if item.strip()]

    def model_endpoint_allowlist(self) -> set[str]:
        """Normalized hostnames explicitly allowed for model discovery."""
        raw = (self.MODEL_ENDPOINT_ALLOWLIST or "").replace("\n", ",")
        return {
            item.strip().lower().rstrip(".")
            for item in raw.split(",")
            if item.strip()
        }

    @model_validator(mode="after")
    def validate_secrets(self) -> "Settings":
        # Ensure a real webhook secret is set in production
        if self.APP_ENV not in ("development", "testing"):
            if self.GITHUB_WEBHOOK_SECRET == "dev_webhook_secret":
                raise ValueError(
                    "GITHUB_WEBHOOK_SECRET must be set in non-development environments."
                )
            import logging

            # PyJWT's HS256 expects at least a 256-bit key; a shorter key only
            # produces an InsecureKeyLengthWarning and still signs, but it
            # should not be the norm in production.
            if len(self.JWT_SECRET_KEY.encode("utf-8")) < 32:
                logging.getLogger(__name__).warning(
                    "JWT_SECRET_KEY is %d bytes long (minimum 32 recommended for "
                    "HS256). Generate with: python -c \"import secrets; "
                    "print(secrets.token_urlsafe(32))\"",
                    len(self.JWT_SECRET_KEY.encode("utf-8")),
                )
        return self

    @model_validator(mode="after")
    def validate_kllm_cloud_stream_deadlines(self) -> "Settings":
        if not self.KLLM_CLOUD_BASE_URL:
            gcp_relay, gcp_key = _kllm_gcp_config_defaults()
            if gcp_relay:
                self.KLLM_CLOUD_BASE_URL = gcp_relay
            if not self.KLLM_CLOUD_API_KEY and gcp_key:
                self.KLLM_CLOUD_API_KEY = gcp_key
        # Cloud-only stream deadlines must form a sane, enforceable ordering:
        # prefill < total, and idle is positive. Keepalives/status events can
        # never extend any of them (enforced in chat_service, not here).
        if self.KLLM_CLOUD_IDLE_TIMEOUT_S <= 0:
            raise ValueError("KLLM_CLOUD_IDLE_TIMEOUT_S must be positive.")
        if self.KLLM_CLOUD_TOTAL_TIMEOUT_S <= self.KLLM_CLOUD_FIRST_TOKEN_TIMEOUT_S:
            raise ValueError(
                "KLLM_CLOUD_TOTAL_TIMEOUT_S must be greater than "
                "KLLM_CLOUD_FIRST_TOKEN_TIMEOUT_S."
            )
        if self.KLLM_CLOUD_STATUS_INTERVAL_S > self.KLLM_CLOUD_FIRST_TOKEN_TIMEOUT_S:
            raise ValueError(
                "KLLM_CLOUD_STATUS_INTERVAL_S must not exceed "
                "KLLM_CLOUD_FIRST_TOKEN_TIMEOUT_S."
            )
        return self


settings = Settings()
