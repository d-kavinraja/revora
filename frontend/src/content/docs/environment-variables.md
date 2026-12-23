---
id: environment-variables
title: Environment Variable Reference
slug: /environment-variables
description: Every supported backend and frontend variable, which files they come from, and which changes need a restart or rebuild.
section: Administration
order: 11
---

# Environment Variable Reference

There are three environment files, and they are read by different processes on
purpose:

| File | Read by | Used for |
|---|---|---|
| `backend/.env` | The backend process (launcher, bare `uvicorn`, systemd) | Platform configuration, security keys, GitHub, storage |
| `frontend/.env.local` | The Next.js server and build | API transport, public site metadata |
| `.env` at the repository root | `docker compose` only | Compose interpolation (`POSTGRES_*`, secrets, GitHub) |

The templates are `backend/.env.example`, `frontend/.env.example`, and
`compose.env.example`; the backend's `Settings` (`backend/app/core/config.py`)
accepts a wider set than the template ships. The Admin Portal renders its editor
from the shared registry (`backend/app/core/env_registry.py`), so every supported
key is present there even when the template omits an advanced one:

| Marker | Meaning |
|---|---|
| **Secret** | Masked in the UI and API; written but never returned |
| **Locked** | Not editable in the portal; change it with the CLI |
| **Deprecated** | Preserved for upgrades; the current code does not read it |
| **Rebuild** | `NEXT_PUBLIC_*` inlined at build time; a restart is not enough in production |
| **Manual restart** | Moving storage or the runtime profile; the launcher will not apply it silently |

## Backend (`backend/.env`)

### Application

| Variable | Default | Purpose |
|---|---|---|
| `APP_NAME` | `Revora` | Displayed service name |
| `APP_ENV` | `development` | `development`, `testing`, or `production`. Production refuses the SQLite fallback and disables `/docs` |

### Security keys

| Variable | Default | Purpose |
|---|---|---|
| `SECRET_KEY` | generated | **Locked.** Required by `Settings`, reserved at runtime: no consumer reads it in this release |
| `JWT_SECRET_KEY` | generated | **Locked.** Signs user session tokens; at least 32 bytes recommended. Rotating it signs every user out |
| `ENCRYPTION_KEY` | generated | **Locked.** Fernet key that encrypts stored provider credentials and local paths. Rotating it makes existing credentials unreadable |
| `ENV_KEY_MODE` | — | **Deprecated.** Legacy key-storage mode; not read by the current backend |

A key missing from an existing installation is never regenerated silently; the
launcher proves the original against stored ciphertext or asks for explicit
confirmation. `python scripts/env_manager.py rotate-key` is the supported path.

### Storage

| Variable | Default | Purpose |
|---|---|---|
| `DATABASE_URL` | empty | Empty = local-first SQLite/JSON. A PostgreSQL URL selects the server. Removing it after PostgreSQL was used triggers the migration guard |
| `REVORA_LOCAL_DATA_DIR` | `~/.revora/local-workspace` | Workspace root for `revora.db`, JSON documents, `storage_state.json`, `backups/` |
| `REDIS_URL` | empty | Optional shared cache/queue instead of the in-process ones |

### GitHub OAuth (sign-in)

| Variable | Required | Purpose |
|---|---|---|
| `GITHUB_CLIENT_ID` | For GitHub login | OAuth App client id |
| `GITHUB_CLIENT_SECRET` | For GitHub login | **Secret.** OAuth App client secret |

### GitHub App (repositories and reviews)

| Variable | Required | Purpose |
|---|---|---|
| `GITHUB_APP_ID` | For PR reviews | App id |
| `GITHUB_APP_PRIVATE_KEY` | For PR reviews | **Secret.** App private key with `\n` line breaks |
| `GITHUB_WEBHOOK_SECRET` | For PR reviews | **Secret.** HMAC secret for `/api/v1/webhooks/github` |

### Admin bootstrap

| Variable | Purpose |
|---|---|
| `ADMIN_BOOTSTRAP_USERNAME` | Creates this administrator at startup only when no account with that username exists |
| `ADMIN_BOOTSTRAP_PASSWORD` | **Secret.** Plaintext alternative to the in-app setup form |
| `ADMIN_BOOTSTRAP_PASSWORD_HASH` | **Secret.** Bcrypt hash alternative to the plaintext password |

### CORS

| Variable | Purpose |
|---|---|
| `CORS_ORIGINS` | Comma-separated frontend origins. Required in production; localhost ports are allowed automatically in development |

### Deployment and local repositories

| Variable | Default | Purpose |
|---|---|---|
| `DEPLOYMENT_MODE` | `self_hosted` | `cloud`, `self_hosted`, or `local`; gates deployment-dependent capabilities |
| `ALLOW_LOCAL_REPOSITORIES` | `false` | Enable registering checkouts from the backend host |
| `LOCAL_NO_AUTH_MODE` | `true` | Allow the zero-sign-in local workspace |
| `LOCAL_REPO_ROOTS` | empty | Comma-separated roots a checkout must resolve inside; `~`, `$HOME`, and `%USERPROFILE%` are expanded |
| `LOCAL_REPO_ALLOW_UNC` | `false` | Allow UNC paths |
| `LOCAL_REPO_FOLLOW_SYMLINKS` | `false` | Follow symlinks while indexing |
| `LOCAL_REPO_MAX_FILES` | `20000` | Indexed file cap |
| `LOCAL_REPO_MAX_BYTES` | `262144000` | Indexed byte cap |
| `LOCAL_REPO_MAX_PATH_DEPTH` | `32` | Path depth cap |

### Model endpoints

| Variable | Default | Purpose |
|---|---|---|
| `OPENAI_COMPATIBLE_ENABLED` | `false` | Allow user-defined OpenAI-compatible endpoints |
| `ALLOW_PRIVATE_MODEL_ENDPOINTS` | `false` | Allow private/loopback targets in self-hosted or local deployments; refused in Cloud |
| `MODEL_ENDPOINT_ALLOWLIST` | empty | Extra allowed hosts |
| `MODEL_ENDPOINT_TIMEOUT_S` | `10` | Probe timeout |
| `MODEL_ENDPOINT_MAX_REDIRECTS` | `0` | Redirect following |

### kLLM (optional local inference)

| Variable | Default | Purpose |
|---|---|---|
| `KLLM_ENABLED` | `false` | Enable the server-owned `kllm` provider and dashboard |
| `KLLM_SERVER_URL` | `http://127.0.0.1:8080` | Local server URL; loopback needs no gateway key |
| `KLLM_GATEWAY_API_KEY` | empty | **Secret.** Only when the gateway requires one |

### kLLM Cloud (optional managed relay)

| Variable | Default | Purpose |
|---|---|---|
| `KLLM_CLOUD_ENABLED` | `false` | Enable the relay; models still need administrator approval |
| `KLLM_CLOUD_BASE_URL` | empty | HTTPS-only relay base URL |
| `KLLM_CLOUD_API_KEY` | empty | **Secret.** Relay key |
| `KLLM_CLOUD_ALLOW_HTTP` | `false` | Permit plain HTTP (development only) |
| `KLLM_CLOUD_INPUT_COST_PER_1K` | `0` | Cost accounting |
| `KLLM_CLOUD_OUTPUT_COST_PER_1K` | `0` | Cost accounting |

### Workers

| Variable | Default | Purpose |
|---|---|---|
| `REVIEW_WORKER_CONCURRENCY` | `5` | In-process review workers (maximum 5) |
| `REVIEW_PROMPT_TOKEN_BUDGET` | `16000` | Prompt/context budget for PR reviews, clamped to 4000–64000. Read directly by the review pipeline, not a `Settings` field |

Additional pool, retention, sync, chat-limit, and worker settings are accepted
from `backend/.env`, grouped under **Advanced** in the portal, and keep their
defaults unless you add them. They are deliberately not in the shipped template;
`backend/app/core/config.py` lists every name and default.

## Frontend (`frontend/.env.local`)

| Variable | Default | Purpose |
|---|---|---|
| `NEXT_PUBLIC_USE_API_PROXY` | `true` | Browser calls this origin and Next rewrites `/api/v1` to `BACKEND_ORIGIN`. Keep true; the HttpOnly session cookie depends on it |
| `BACKEND_ORIGIN` | `http://127.0.0.1:8000` | Server-only backend origin used by the rewrite and BFF routes. Never reaches browser JavaScript |
| `NEXT_PUBLIC_API_URL` | `http://localhost:8000/api/v1` | Used only when the proxy is disabled |
| `NEXT_PUBLIC_SITE_URL` | empty | Canonical origin for metadata, robots, and sitemap |
| `NEXT_PUBLIC_DOCS_URL` | `/docs` | Where documentation links point |
| `GOOGLE_SITE_VERIFICATION` | empty | Server-side Search Console token |

`NEXT_PUBLIC_*` values are inlined at build time. In development a restart is
enough; in a production build you must run `npm run build` again.

`NEXT_PUBLIC_GITHUB_REDIRECT_URI` may exist in an older file. It is preserved for
upgrades but **not read**: the OAuth redirect URI is derived from the browser
origin as `<origin>/auth/callback`.

## Compose (repository-root `.env`)

| Variable | Required | Purpose |
|---|---|---|
| `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB` | Yes | Database container; must match the Compose `DATABASE_URL` |
| `SECRET_KEY`, `JWT_SECRET_KEY`, `ENCRYPTION_KEY` | Yes | Same meaning and rules as above |
| `GITHUB_CLIENT_ID`, `GITHUB_CLIENT_SECRET`, `GITHUB_APP_ID`, `GITHUB_APP_PRIVATE_KEY`, `GITHUB_WEBHOOK_SECRET` | For GitHub | Same meaning as above |
| `KLLM_*` | No | Optional, commented out by default |

Compose never reads `backend/.env`. Provider API keys are not environment
variables at all: they are entered in the app and encrypted at rest.

## Related reading

- [Admin Portal](/docs/admin-portal) — editing these through the UI
- [Storage & migrations](/docs/storage-and-migrations)
- [First run & recovery](/docs/first-run-setup)
