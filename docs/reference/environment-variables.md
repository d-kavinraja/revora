# Environment variable reference

The authoritative list is the code, not this page:
`backend/app/core/env_registry.py` derives one `EnvSpec` per `Settings` field,
adds frontend specs, and marks secrets, locked keys, deprecated keys, and
restart requirements. `BACKEND_TEMPLATE_KEYS` and `FRONTEND_TEMPLATE_KEYS` are
the sets that ship in the templates. The Admin Portal renders from the same
registry, so a key in the file without a spec shows as custom/unknown rather
than silently editable.

Templates: `backend/.env.example`, `frontend/.env.example`,
`compose.env.example`.

## Reading the tables

| Marker | Meaning |
|---|---|
| **secret** | Masked in the API and UI; never returned |
| **locked** | Not editable in the portal; rotate with `env_manager.py` |
| **deprecated** | Preserved for upgrades; the current code does not read it |
| **rebuild** | `NEXT_PUBLIC_*` is inlined at build time |
| **manual restart** | Moves storage or the runtime profile; not applied by an in-app restart |

## Backend template keys

### Application and security

| Key | Default | Notes |
|---|---|---|
| `APP_NAME` | `Revora` | Display name |
| `APP_ENV` | `development` | `development`, `testing`, `production`. **manual restart**; production disables `/docs` and refuses SQLite |
| `SECRET_KEY` | generated | **locked**, **secret**. Required by `Settings`, reserved at runtime |
| `JWT_SECRET_KEY` | generated | **locked**, **secret**. HS256 signing; 32+ bytes recommended |
| `ENCRYPTION_KEY` | generated | **locked**, **secret**. Fernet key for provider credentials and local paths |
| `ENV_KEY_MODE` | — | **deprecated**; not read |

### Storage

| Key | Default | Notes |
|---|---|---|
| `DATABASE_URL` | empty | **secret**, **manual restart**. Empty selects local-first |
| `REVORA_LOCAL_DATA_DIR` | `~/.revora/local-workspace` | **manual restart** |
| `REDIS_URL` | empty | **secret**, **manual restart**; optional shared cache/queue |

### GitHub

| Key | Notes |
|---|---|
| `GITHUB_CLIENT_ID` | OAuth sign-in |
| `GITHUB_CLIENT_SECRET` | **secret** |
| `GITHUB_APP_ID` | Repository access and reviews |
| `GITHUB_APP_PRIVATE_KEY` | **secret** |
| `GITHUB_WEBHOOK_SECRET` | **secret**; HMAC for `/api/v1/webhooks/github` |

### Administrator bootstrap

| Key | Notes |
|---|---|
| `ADMIN_BOOTSTRAP_USERNAME` | Creates that admin at startup only if absent |
| `ADMIN_BOOTSTRAP_PASSWORD` | **secret** |
| `ADMIN_BOOTSTRAP_PASSWORD_HASH` | **secret**; bcrypt alternative |

### CORS and deployment

| Key | Default | Notes |
|---|---|---|
| `CORS_ORIGINS` | empty | Comma-separated origins; required in production |
| `DEPLOYMENT_MODE` | `self_hosted` | `cloud`, `self_hosted`, `local`; **manual restart** |
| `ALLOW_LOCAL_REPOSITORIES` | `false` | Enable host checkouts |
| `LOCAL_NO_AUTH_MODE` | `true` | Zero-sign-in local workspace |
| `LOCAL_REPO_ROOTS` | empty | Allowed roots |
| `LOCAL_REPO_ALLOW_UNC` | `false` | UNC paths |
| `LOCAL_REPO_FOLLOW_SYMLINKS` | `false` | Symlink following |
| `LOCAL_REPO_MAX_FILES` | `20000` | Index cap |
| `LOCAL_REPO_MAX_BYTES` | `262144000` | Byte cap |
| `LOCAL_REPO_MAX_PATH_DEPTH` | `32` | Depth cap |

### Model endpoints

| Key | Default | Notes |
|---|---|---|
| `OPENAI_COMPATIBLE_ENABLED` | `false` | Allow custom endpoints |
| `ALLOW_PRIVATE_MODEL_ENDPOINTS` | `false` | Self-hosted/local only; Cloud refuses |
| `MODEL_ENDPOINT_ALLOWLIST` | empty | Extra hosts |
| `MODEL_ENDPOINT_TIMEOUT_S` | `10` | Probe timeout |
| `MODEL_ENDPOINT_MAX_REDIRECTS` | `0` | 0–3 |

### kLLM and kLLM Cloud

| Key | Default | Notes |
|---|---|---|
| `KLLM_ENABLED` | `false` | Managed local provider |
| `KLLM_SERVER_URL` | `http://127.0.0.1:8080` | Server-side only |
| `KLLM_GATEWAY_API_KEY` | empty | **secret** |
| `KLLM_CLOUD_ENABLED` | `false` | Optional relay |
| `KLLM_CLOUD_BASE_URL` | empty | HTTPS only |
| `KLLM_CLOUD_API_KEY` | empty | **secret** |
| `KLLM_CLOUD_ALLOW_HTTP` | `false` | Development only |
| `KLLM_CLOUD_INPUT_COST_PER_1K` | `0` | Accounting |
| `KLLM_CLOUD_OUTPUT_COST_PER_1K` | `0` | Accounting |

### Workers

| Key | Default | Notes |
|---|---|---|
| `REVIEW_WORKER_CONCURRENCY` | `5` | 1–5 per process |
| `REVIEW_PROMPT_TOKEN_BUDGET` | `16000` | Prompt/context budget for PR reviews, clamped to 4000–64000. Read directly by the pipeline (`app/pipeline/orchestrator.py`), not a `Settings` field |

`Settings` also exposes pool, retention, sync, chat-limit, and worker settings
(`DATABASE_POOL_*`, `OPERATION_*`, `SYNC_*`, `REVIEW_WORKER_*`, usage and
rate-limit keys). They appear under **Advanced** in the portal and are accepted
from `backend/.env`, but they are **not** in the shipped template: the template
lists the keys a normal installation needs, while these keep their `Settings`
defaults unless you add them deliberately. `backend/app/core/config.py` is the
authoritative list of names and defaults.

## Frontend template keys

| Key | Default | Notes |
|---|---|---|
| `NEXT_PUBLIC_USE_API_PROXY` | `true` | **rebuild**. Keep true for the HttpOnly cookie |
| `BACKEND_ORIGIN` | `http://127.0.0.1:8000` | Server-only |
| `NEXT_PUBLIC_API_URL` | `http://localhost:8000/api/v1` | **rebuild**; direct mode only |
| `NEXT_PUBLIC_SITE_URL` | empty | **rebuild**; canonical origin |
| `NEXT_PUBLIC_DOCS_URL` | `/docs` | **rebuild**; docs link target |
| `GOOGLE_SITE_VERIFICATION` | empty | Server-side meta tag |

`NEXT_PUBLIC_GITHUB_REDIRECT_URI` is preserved in older files but **not read**:
the redirect URI is derived from the browser origin. The frontend does not read
a GitHub client id at all; OAuth starts through `/api/auth/start`.

## Compose-only keys

The repository-root `.env` is interpolated by Compose, never read by the backend
service directly:

| Key | Notes |
|---|---|
| `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB` | Database container; must match Compose `DATABASE_URL` |
| `SECRET_KEY`, `JWT_SECRET_KEY`, `ENCRYPTION_KEY` | Same rules as the backend |
| `GITHUB_*` | Same rules as the backend |
| `KLLM_*` | Commented out by default |

## Checking parity

```bash
cd backend
python - <<'PY'
from app.core.env_registry import backend_specs, frontend_specs, BACKEND_TEMPLATE_KEYS
print(sorted(backend_specs()))
print(sorted(BACKEND_TEMPLATE_KEYS))
print(sorted(frontend_specs()))
PY
```

Compare that output with the tables above and the three templates when adding a
setting. A key without a spec is not exposed in the Admin Portal.

## Related

- [Environment manager](../operations/environment-manager.md)
- [Environment configuration](../operations/environment-configuration.md)
- [Storage and database](../architecture/storage-and-database.md)
