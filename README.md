<div align="center">
  <img src="docs/assets/images/logo-terminal.gif" alt="Revora logo" width="1200" />


  <p><strong>Self-hosted AI code review that indexes your whole repo before commenting on your PR.</strong></p>

  <p>Revora clones the repository, builds a whole-repo index, retrieves the context that matters
  for the diff, and asks <em>your</em> chosen LLM for findings — then a verification engine re-checks
  every finding against the code before anything is published to GitHub.</p>

  <p>
    <a href="https://github.com/d-kavinraja/revora/blob/main/LICENSE"><img alt="License: MIT" src="https://img.shields.io/badge/License-MIT-6366f1?style=flat-square" /></a>
    <img alt="Python 3.11+" src="https://img.shields.io/badge/Python-3.11+-3776ab?style=flat-square&logo=python&logoColor=white" />
    <img alt="Node 22.18+" src="https://img.shields.io/badge/Node-22.18%2B-339933?style=flat-square&logo=node.js&logoColor=white" />
    <a href="https://github.com/d-kavinraja/revora/releases"><img alt="Latest release" src="https://img.shields.io/github/v/release/d-kavinraja/revora?style=flat-square&label=release" /></a>
    <img alt="Docker Compose" src="https://img.shields.io/badge/Docker-Compose-2496ed?style=flat-square&logo=docker&logoColor=white" />
    <img alt="Stack: FastAPI + Next.js + SQLite/PostgreSQL" src="https://img.shields.io/badge/stack-FastAPI%20%C2%B7%20Next.js%20%C2%B7%20SQLite%2FPostgreSQL-8b5cf6?style=flat-square" />
  </p>

  <p>
    <a href="#quick-start">Quick start</a> ·
    <a href="#first-run-and-administration">First run</a> ·
    <a href="#github-app-setup">GitHub App setup</a> ·
    <a href="#ai-providers--models">AI providers</a> ·
    <a href="#architecture">Architecture</a> ·
    <a href="docs/README.md">Docs</a>
  </p>
</div>

![Revora — repository-aware AI code reviews](banner/revora-banner.png)

## Contents

- [About](#about)
- [Features](#features)
- [Architecture](#architecture)
- [Technology stack](#technology-stack)
- [Quick start](#quick-start)
- [First run and administration](#first-run-and-administration)
- [GitHub App setup](#github-app-setup)
- [Configuration](#configuration)
- [Storage and migrations](#storage-and-migrations)
- [AI providers & models](#ai-providers--models)
- [Chat](#chat)
- [Review lifecycle & history](#review-lifecycle--history)
- [Platform administration](#platform-administration)
- [Deployment](#deployment)
- [Development](#development)
- [Security & privacy](#security--privacy)
- [Project status](#project-status)

## About

Most AI review bots see only the diff. Revora is built around the idea that useful review
comments need **repository context**: on every pull request it clones the repo, builds an index
(import, call, module, file, API, config, DB and test code graphs), retrieves the
diff-relevant files, compresses them into a budgeted prompt, and only then calls the LLM.
A verification pass re-checks the model's findings against the actual code before anything is
posted, so the review that lands in your PR thread is grounded, ranked, and de-duplicated.

Revora is **self-hosted** and **bring-your-own-key**: you run the stack (Docker Compose or the
no-Docker launchers), you own the data (local SQLite/JSON by default, PostgreSQL optional),
and every review executes strictly under the provider, model and API key you configured —
there is no Revora-hosted quota and no silent model switching.

> [!NOTE]
> Revora also ships an AI chat workspace (temporary & persistent chat), managed local inference
> with [kLLM](https://github.com/d-kavinraja/kllm), an optional managed relay pool (kLLM Cloud), and
> a full admin console — all described below.

## Features

### 🧠 Repository-aware code reviews

- **Whole-repo indexing per PR** — 8 code graphs (import, call, module, file, API, config, DB, test) plus repo-intelligence analysis (language, framework, architecture, database, dependencies, testing, build, CI/CD, security, cloud, queues, secrets, complexity, duplication, dead code, metrics).
- **Context engineering pipeline** — retrieval with a fallback chain (graph traversal → knowledge base → static analysis → diff-only → graceful degradation), multi-factor ranking, staged compression (dedup → import pruning → symbol merge → truncation; optional summarization), and token-budget presets from 4k to 128k.
- **Verified findings** — the verification engine re-checks AI output against the codebase, removes hallucinations, de-duplicates, and ranks severity before publishing.
- **Clean PR threads** — a single top-level Revora summary comment per PR is created once and *edited* on reruns (never duplicated); inline findings are posted as PR review comments with a clear event signal (`APPROVE` / `REQUEST_CHANGES` / `COMMENT`).
- **Immutable execution context** — provider, model and API key are resolved once before the review starts and never switch mid-run. Explicit repository mappings are fail-fast; routed reviews allow transient-only retries. Repositories can opt into ranked fallback routes (`fallback_enabled`), which affect execution only — never the saved mapping.
- **Live progress** — review stages stream to the dashboard over Server-Sent Events; every execution is snapshotted with its context, tokens, cost and timeline.

### 💬 AI chat

- **Temporary Chat** — fully in-memory: prompts, responses and metadata are never persisted.
- **Persistent Chat** — stored, owner-scoped conversations with rename, edit, regenerate, revisions and per-conversation history (500 messages per conversation, 100 conversations per user, 20 MB stored text per user).
- Streaming responses with context trimming against the selected model's window, per-provider status banners, and a model picker.

### 🔌 Providers & models

- **Bring your own key** across Gemini, OpenAI, Claude, DeepSeek, Groq, NVIDIA NIM, OpenRouter, TrustedRouter, AI API (aiapi.network), Cohere, Mistral, xAI/Grok and Ollama Cloud via LiteLLM routing.
- **Managed inference**: [kLLM](https://github.com/d-kavinraja/kllm) for local inference on your own machine (server-owned provider with model readiness/autoload lifecycle), and kLLM Cloud, an optional Revora-managed relay in front of a pool of kLLM backends with deny-by-default per-model approval. Local kLLM is the primary path; kLLM Cloud is never required.
- **Model administration** — per-provider model discovery/sync, availability overrides, per-repository review mappings, user routing preferences, API-key CRUD with rotate/enable/disable/health, and per-feature route recommendations.

### 🛠 Platform

- **Review lifecycle** — cancel running reviews; rerun, retry or restart completed ones; inspect per-review history and stage timelines. One review row per pull request, one execution row per run.
- **Admin console** (`/admin`) — users, repositories, reviews, providers, keys, models, kLLM, kLLM Cloud, chat modes, installations, maintenance, usage analytics, announcements, environment editor and an audit log.
- **Feature flags** — live toggles for Chat, Reviews, usage/analytics, guide and more; flips apply immediately with no redeploy and never delete stored data.
- **Unified repository sources** — GitHub App repositories and host-local filesystem checkouts share one repository model, owner scoping, and review history. Local access is opt-in, path-confined, read-only, and disabled in Cloud.
- **OpenAI-compatible endpoints** — BYOK credentials can target a custom `base_url` (LAN Ollama, a gateway, or another OpenAI-compatible server) with deployment-aware SSRF and private-network policy.
- **Interactive review workspace** — filter findings, record acknowledge/false-positive/resolved feedback with notes, follow a story-mode chapter view, and inspect deterministic test-coverage intelligence. Per-repository review policy selects a persona, strictness, specialist agents, skills, categories, ignore patterns, and custom instructions.
- **Authentication** — GitHub OAuth with single-use login-CSRF state relayed through a same-origin BFF, HttpOnly cookie sessions, local registration/login, and rate limiting on sensitive endpoints.

## Architecture

```mermaid
graph TD
    GH["GitHub PR event"] -->|"webhook (HMAC-verified)"| API["FastAPI backend"]
    UI["Next.js frontend + BFF"] -->|"/api/v1 proxy · HttpOnly cookie session"| API
    API --> Q["Review job queue"]
    Q --> W["Review worker (embedded or dedicated, up to 5 concurrent)"]
    W --> IDX["Clone + index (code graphs + intelligence)"]
    IDX --> RET["Retrieval · ranking · compression · token budget"]
    RET --> PROMPT["Prompt builder"]
    PROMPT --> LLM["LLM orchestrator (immutable execution context)"]
    LLM --> BYOK["BYOK providers via LiteLLM"]
    LLM --> KLLM["kLLM (managed local inference)"]
    LLM --> CLOUD["kLLM Cloud (managed relay)"]
    LLM --> VER["Verification engine"]
    VER -->|"summary comment + PR review (upsert)"| GH
    VER -->|SSE progress| UI
    API --> DB[("SQLite local-first (default) or PostgreSQL")]
    API --> REDIS[("Redis (optional)")]
```

### Review pipeline

```mermaid
graph LR
    A["Webhook / manual run"] --> B["Clone & index"]
    B --> C["Repo intelligence"]
    C --> D["Context retrieval"]
    D --> E["Ranking"]
    E --> F["Compression"]
    F --> G["Token budget"]
    G --> H["Prompt build"]
    H --> I["LLM call (BYOK / managed)"]
    I --> J["Verification"]
    J --> K["Publish to GitHub"]
    K --> L["Snapshot + SSE"]
```

Most stages degrade gracefully: a failure in one stage narrows the context instead of failing the
review, and publish errors never swallow a generated summary. Repository isolation and verification
do not degrade into an approval: a missing/unavailable repository workspace fails closed, and an
unparseable/truncated model response, verification error or instruction-like untrusted PR content
withholds APPROVE (reported as incomplete/withheld).
Reviews run inside the backend process behind a bounded concurrency gate
(`REVIEW_WORKER_CONCURRENCY`, default 5, max 5) with atomic job claiming, so multiple backend
processes are safe.

## Technology stack

| Layer | Technology |
|---|---|
| Backend | Python 3.11+ · FastAPI · SQLAlchemy (async) · Alembic · Pydantic |
| Frontend | Next.js (React) · TypeScript · Tailwind CSS · Zustand |
| AI | LiteLLM routing · kLLM local inference · kLLM Cloud relay |
| Data | SQLite (default, local-first) · PostgreSQL 15 (optional) · Redis 7 (optional) |
| Integrations | GitHub App (webhooks, OAuth, PR reviews) |
| Ops | Docker Compose (dev + prod) · PgBouncer (prod) · health checks on `/readyz` |

## Quick start

**Prerequisites:** Python 3.11+ · Node.js 22.18+ (24 recommended) · git. Docker is only needed
for the Compose path; PostgreSQL and Redis are optional. A GitHub App is only needed for
automated PR reviews — local-only mode works without one. AI provider keys are added in the app
after launch (**Settings → Providers** and **Settings → API keys**); you do not need to prepare
them before starting.

Two short animated walkthroughs, one per way of running Revora:

**GitHub App & live PR reviews** — create your own GitHub App, expose the backend with ngrok,
and review pull requests locally.

![GitHub App and live PR review setup](docs/assets/images/setup-github-pr-guide.gif)

**Local-only mode** — no GitHub App and no GitHub sign-in: connect a local checkout and start
reviewing.

![Local-only setup without a GitHub App](docs/assets/images/setup-local-guide.gif)

Revora has two supported setup paths. They read **different** env files on purpose:

- **Docker Compose** reads the project-root `.env` (for `${VAR}` interpolation and container env).
- **No-Docker launchers** (`run.sh`, `run.ps1`, `run.bat`, `run.command`) read `backend/.env`; the
  launcher creates it from `backend/.env.example` on first run.

### Option A — Docker Compose

```bash
git clone https://github.com/d-kavinraja/revora.git
cd revora

# 1. Compose environment: database password, signing/encryption secrets, GitHub App
cp compose.env.example .env

# 2. Frontend config (server-only backend origin and public URLs)
cp frontend/.env.example frontend/.env.local

# 3. Edit .env and fill POSTGRES_PASSWORD, SECRET_KEY, JWT_SECRET_KEY,
#    ENCRYPTION_KEY and the GitHub App credentials (see Configuration)

# 4. Start everything
docker compose up --build
```

`backend/.env` is **not** read by Compose. It is the file used by the no-Docker launcher and by a
direct `uvicorn` run.

### Option B — no Docker (launcher)

```bash
git clone https://github.com/d-kavinraja/revora.git
cd revora
./run.sh                # Linux / macOS
# .\run.bat or .\run.ps1  on Windows
```

The launcher is a supervisor, not an installer script. It creates `backend/.env` and
`frontend/.env.local` from their templates when missing, generates the mandatory internal keys
once, installs `backend/venv` and `frontend/node_modules` only if absent, prepares storage, and
starts the backend on port `8000` and the UI on port `3000`. Storage defaults to local
SQLite/JSON, so no database server is required.

Per-OS prerequisites and start commands:

| OS | Prerequisites | Start |
|---|---|---|
| **Windows** | Python 3.11+ and Node.js 22.18+ on `PATH` | `run.bat` (or `.\run.ps1`) |
| **Linux** | Python 3.11+ and Node.js 22.18+ | `./run.sh` |
| **macOS** | Python 3.11+ and Node.js 22.18+ | `./run.sh`, or double-click `run.command` in Finder |

If the shell refuses to run the script: `chmod +x run.sh run.command` (Linux/macOS) or
`Set-ExecutionPolicy -Scope Process Bypass` for the current PowerShell window (Windows).

Useful launcher flags:

```bash
./run.sh --check        # steps 1-3 only: preflight, storage and migrations, then exit
./run.sh --no-browser   # do not open the web UI automatically
./run.sh --no-anim      # skip the logo animation
```

```powershell
.\run.ps1 -Check
.\run.ps1 -NoBrowser -Reload
.\run.ps1 -NoAnim
```

The launcher reports six steps as it runs: environment and runtimes, local workspace and
storage, database migrations, background workers, the backend API on port `8000`, and the
web UI on port `3000`. It then prints a ready summary with the web URL, the API docs URL and
the local workspace path. `run.sh --help` / `.\run.ps1 -Help` is authoritative; the full flag
list is in [the CLI reference](docs/reference/cli.md).

* **Zero-config storage** — with `DATABASE_URL` empty, data lives in
  `~/.revora/local-workspace` (override with `REVORA_LOCAL_DATA_DIR`) on the local filesystem
  plus an embedded SQLite database. Set `DATABASE_URL` in `backend/.env` to use PostgreSQL.
* **Self-bootstrapping** — the launcher creates `backend/.env` and `frontend/.env.local` from
  their templates, appends template variables that a newer release added (existing values,
  comments and custom variables are preserved), and installs `backend/venv` /
  `frontend/node_modules` only when missing. On a genuinely fresh install it generates
  `SECRET_KEY`, `JWT_SECRET_KEY` and `ENCRYPTION_KEY` once. If a key is missing on an existing
  install it opens terminal-only recovery instead: the original `ENCRYPTION_KEY` is proven
  against stored ciphertext (local SQLite or read-only PostgreSQL) before it is saved, and
  replacing `JWT_SECRET_KEY` / `SECRET_KEY` requires explicit, default-No confirmation.
* **Managed restart** — while the launcher supervises the stack, **System → Environment** in the
  Admin Portal can restart it (stop → start → health check → report). The backend never restarts
  itself, and an in-app restart never claims to control Docker containers: Compose reads the root
  `.env`, so a change there needs `docker compose up -d --build`.
* **Ports** — backend `8000`, frontend `3000` (`-BackendPort` / `-FrontendPort`, or
  `REVORA_BACKEND_PORT` / `REVORA_FRONTEND_PORT`). A port left occupied by a previous run is
  cleared before starting; the launcher never kills an unrelated process it did not start.
* **Bind address** — `REVORA_BIND_HOST` (default `0.0.0.0`). Use `127.0.0.1` to keep the API
  reachable only from this machine.
* **Logs** — `~/.revora/logs` (Windows: `%LOCALAPPDATA%\Revora\logs`), also streamed live
  in the terminal with `[api]` / `[web]` prefixes.
* **Banner** — an animated Revora-blue wordmark (~0.7s). It is skipped automatically when the
  output is piped or `NO_COLOR` is set; pass `--no-anim` (`-NoAnim`) to skip it on a terminal.
  `REVORA_COLOR_MODE` (`truecolor` / `256` / `16` / `none`) overrides colour detection.

## First run and administration

A brand-new installation has **no account**. Until an administrator exists, the edge proxy sends
every page route to `/setup`, where you choose a username, password, and confirmation. The account
is created through the normal admin auth pipeline and signed in with the usual HttpOnly admin
session cookie; the browser lands on **System → Environment**.

- Setup is decided by the **database**, not by a file: no `admin_users` row means `required`; at
  least one row means `complete` and the form is never rendered again. A stale completion marker
  without an account reopens setup instead of locking you out.
- The setup endpoint answers `409` once an administrator exists. It never recreates, resets, or
  overwrites an account.
- Administrators sign in at **`/admin/login`** — separate from end-user GitHub OAuth sign-in.
- Local-first installs need no GitHub OAuth, GitHub App, AI provider key, kLLM credential,
  PostgreSQL, or Redis to reach this point.

If the password is lost, recovery is terminal-first. On the machine running Revora:

```bash
cd backend
python scripts/admin_cli.py recovery-token <username>
```

The code is printed **once**, expires in 15 minutes, is stored only as a SHA-256 hash, and is
consumed by **`/recover`** together with a new password. A successful recovery replaces the
password hash, clears the lockout, deletes the code, and revokes every existing admin session.
The recovery endpoint issues no cookie — sign in at `/admin/login` afterwards.

Optional automation can seed the first administrator with `ADMIN_BOOTSTRAP_USERNAME` plus
`ADMIN_BOOTSTRAP_PASSWORD` or `ADMIN_BOOTSTRAP_PASSWORD_HASH`; an existing account is never
overwritten. The in-app form is preferred because it never puts a plaintext password in a file.

Details: [first-run setup](docs/getting-started/first-run-setup.md) and
[administrator recovery](docs/operations/admin-recovery.md).

Open `http://localhost:3000`. For automated PR reviews, sign in with GitHub (optional; local mode
needs no sign-in), install the app on a repository, and open a pull request — the first review
lands as PR comments plus live progress in the dashboard. Auto-generated API docs live at
`http://localhost:8000/docs` (development only).

## GitHub App setup

Revora is GitHub-native: PR events arrive at `POST /api/v1/webhooks/github` (HMAC-verified) and
login uses the app's OAuth credentials.

1. GitHub → **Settings → Developer settings → New GitHub App**. Note the **App ID**, **Client ID**, **Client secret**, generate a **private key**, and set a **webhook secret**.
2. Permissions: **Contents — Read-only** (clone for indexing), **Pull requests — Read & write** (reviews + comments) and **Checks — Read & write** (check runs). The backend refuses an installation that is missing any of these (`backend/app/services/sync_engine.py`). The **Issues** permission is not required.
3. Subscribe to events: **Pull request** (opened, synchronize, reopened, closed) and **Installation** / **Installation repositories**.
4. Webhook URL: `https://<your-host>/api/v1/webhooks/github` (for local trials, expose port 8000 via a tunnel — localhost cannot receive GitHub webhooks). OAuth callback URL: `http://localhost:3000/auth/callback`.

   Local trial with ngrok (only the backend needs exposing, not the frontend):

   ```bash
   ngrok http 8000
   # then use: https://<ngrok-host>/api/v1/webhooks/github
   ```
5. Install the app on the repositories you want reviewed.
6. Put the credentials in `backend/.env` (`GITHUB_APP_ID`, `GITHUB_APP_PRIVATE_KEY`, `GITHUB_WEBHOOK_SECRET`, `GITHUB_CLIENT_ID`, `GITHUB_CLIENT_SECRET`), then restart. The frontend derives the OAuth callback from its own origin; it does not need the Client ID in `frontend/.env.local`.

## Configuration

### Backend — `backend/.env` (never committed)

This file holds **platform-level configuration and infrastructure secrets** (database, session
signing, encryption, GitHub App/OAuth credentials). Your personal AI provider keys are not a
required part of it: add them in the running app under **Settings → Providers** and
**Settings → API keys**, where they are encrypted at rest and can be rotated or disabled.

| Variable | Required | Purpose |
|---|---|---|
| `DATABASE_URL` | No | PostgreSQL URL. **Empty = local-first SQLite/JSON** under `REVORA_LOCAL_DATA_DIR`; under Compose it is overridden to the `db` service |
| `REVORA_LOCAL_DATA_DIR` | No | Local workspace directory (default `~/.revora/local-workspace`) |
| `POSTGRES_PASSWORD` | Compose | Project-root `.env` (see `compose.env.example`); must match the Compose `DATABASE_URL` credentials |
| `SECRET_KEY`, `JWT_SECRET_KEY`, `ENCRYPTION_KEY` | Yes | Sessions, JWTs, and Fernet encryption of stored provider keys. Generated once on a genuinely fresh install; a missing key on an existing install requires terminal recovery (`python scripts/bootstrap_env.py --repair`), never silent replacement. `SECRET_KEY` is currently reserved: required by `Settings` but unused at runtime. Read-only in the Admin Portal (`backend/scripts/env_manager.py` rotates them) |
| `GITHUB_CLIENT_ID`, `GITHUB_CLIENT_SECRET` | Only for GitHub login | GitHub OAuth login; local mode and the first-run admin setup do not need it |
| `GITHUB_APP_ID`, `GITHUB_APP_PRIVATE_KEY`, `GITHUB_WEBHOOK_SECRET` | Only for GitHub reviews | Repo access, clone auth, webhook signature verification |
| `CORS_ORIGINS` | Production | Explicit frontend origins (localhost ports are allowed automatically in development) |
| `DEPLOYMENT_MODE` | No | `cloud`, `self_hosted` (default), or `local`; gates deployment-dependent capabilities |
| `ALLOW_LOCAL_REPOSITORIES`, `LOCAL_REPO_ROOTS` | No | Opt in to host-local checkouts and confine them to comma-separated absolute roots |
| `LOCAL_REPO_ALLOW_UNC`, `LOCAL_REPO_FOLLOW_SYMLINKS` | No | Additional local-path opt-ins, both off by default |
| `OPENAI_COMPATIBLE_ENABLED` | No | Allow user-defined OpenAI-compatible model endpoints |
| `ALLOW_PRIVATE_MODEL_ENDPOINTS`, `MODEL_ENDPOINT_ALLOWLIST` | No | Permit private/LAN model endpoints in self-hosted/local deployments; never in Cloud |

Optional, off by default — enable only what you use:

| Area | Variables | Notes |
|---|---|---|
| kLLM (local inference) | `KLLM_ENABLED`, `KLLM_SERVER_URL`, `KLLM_GATEWAY_API_KEY` | [kLLM](https://github.com/d-kavinraja/kllm) runs on your machine (default `http://127.0.0.1:8080`); needs the flag **and** an admin enabling the seeded `kllm` provider. Loopback needs no gateway key. |
| kLLM Cloud (managed relay) | `KLLM_CLOUD_ENABLED`, `KLLM_CLOUD_BASE_URL`, `KLLM_CLOUD_API_KEY`, cost/timeout tuning | Optional Revora-managed relay in front of a pool of kLLM backends; HTTPS-only base URL; models are administrator-approved, deny-by-default. Not required for local kLLM. |

`backend/.env.example` documents the keys a normal installation needs;
`backend/app/core/config.py` is the authoritative list of every accepted name and
default, including the advanced pool, worker, retention, and rate-limit settings
the Admin Portal groups under **Advanced**. The complete reference is
[docs/reference/environment-variables.md](docs/reference/environment-variables.md).

Both files can be edited from **Admin Portal → System → Environment** instead of by hand: the
page validates the whole file, keeps a timestamped backup, preserves comments, ordering and custom
variables, masks secrets, and reports exactly what has to restart (or be rebuilt) before a change
is live. Secret values are never sent back to the browser. The write path, the restart protocol and
the operator CLI are documented in
[docs/operations/environment-manager.md](docs/operations/environment-manager.md).

Deployment modes, capability gates, local repository ownership, model endpoint
rules, and review workspace behavior are documented in
[docs/architecture/unified-deployment.md](docs/architecture/unified-deployment.md).

### Frontend — `frontend/.env.local`

| Variable | Purpose |
|---|---|
| `BACKEND_ORIGIN` | Server-only backend origin used by the Next rewrite and BFF routes (`http://127.0.0.1:8000` locally); never reaches browser JavaScript |
| `NEXT_PUBLIC_USE_API_PROXY` | Same-origin `/api/v1` proxy (**default `true`**). Set `false` to opt into direct mode |
| `NEXT_PUBLIC_API_URL` | Backend base URL used only when the proxy is disabled (`http://localhost:8000/api/v1` locally) |
| `NEXT_PUBLIC_SITE_URL` | Public origin for canonical URLs / sitemap |
| `NEXT_PUBLIC_DOCS_URL` | Where documentation links point (default `/docs`, the bundled in-app docs) |

`NEXT_PUBLIC_*` values are inlined at build time: a development server picks them up on restart,
but a production build needs `npm run build` again.

## Storage and migrations

Revora starts with **no database server**. With `DATABASE_URL` empty it is local-first; adding a
PostgreSQL URL later moves the same records into PostgreSQL, and removing it moves them back.

| | Local-first (default) | PostgreSQL |
|---|---|---|
| Location | `REVORA_LOCAL_DATA_DIR` (default `~/.revora/local-workspace`; Windows `C:\Users\<you>\.revora\local-workspace`) | `DATABASE_URL` |
| Records | Embedded SQLite database plus JSON documents (`repositories.json`, `reviews.json`, `users.json`, `settings.json`, `providers_and_keys.json`, `usage_events.json`) | The same records in PostgreSQL tables |
| Required services | None | PostgreSQL 15+ |
| Redis | Optional | Optional |

`storage_state.json` in the local workspace records the active backend (plus a non-secret
`sha256(host:port/database)` fingerprint, never a connection string). The backend and worker write
through one storage layer, so a review, its execution and its findings are persisted regardless of
the backend. Backups are taken before every transition, and the local workspace must never be
committed.

| Situation | What happens |
|---|---|
| No `DATABASE_URL`, never used PostgreSQL | Runs on local storage: embedded SQLite plus the JSON mirror under `~/.revora/local-workspace`. Nothing to install. |
| `DATABASE_URL` added later | On the next start the launcher backs up the local workspace (SQLite file, JSON documents, analysis runs, checksums), snapshots a non-empty PostgreSQL destination, then copies every relational table into PostgreSQL by primary key and verifies every row. Existing destination rows are **reconciled by `updated_at`, not blindly overwritten**; a differing row with no ordering timestamp stops the copy with `migration-conflicts.json` unless `--allow-unresolved` is passed. Only then is PostgreSQL recorded as the active backend. |
| `DATABASE_URL` removed after using PostgreSQL | **The launcher stops at step 2**, before either server starts, and asks for the previous URL in the terminal (masked input). `/login`, `/local-repositories` and the dashboard show the same prompt if you get past it another way. |
| Previous URL supplied | A read-only connection exports the JSON mirror **and restores every relational table** (users, administrators and the setup marker, repositories, pull requests, reviews, comments, chats, settings, analysis runs, usage, ...) into the same SQLite database the backend opens. Every row is verified before the state switches to `json`. The source database is never written to. |
| Migration interrupted | Progress is in `migration_checkpoint.json`; re-running resumes from the last completed table with no duplicates. The pre-migration backup is kept. |

Both directions keep primary keys, foreign keys, ownership, timestamps, JSON payloads and encrypted
values. The `ENCRYPTION_KEY` in `backend/.env` must stay the same across a transition: the migration
verifies that copied ciphertext can still be decrypted and refuses to switch backends otherwise.

**In the terminal** (`run.bat`, `run.ps1`, `./run.sh`, `run.command`) the sequence is:

```
   Revora will not start: your PostgreSQL data has not been exported yet
   ...
   Paste the previous PostgreSQL connection URL (input is hidden).
   postgresql://user:password@host:5432/db >
```

Input is masked, the URL is piped to the migration CLI on **stdin** (never argv, never a
log), and progress streams as each table is exported. `postgresql://`, `postgres://` and
`postgresql+asyncpg://` are all accepted and normalized to the asyncpg driver.
`run.sh`/`run.ps1` stop with instructions instead of hanging when there is no terminal
— under `--check`, in CI, or with piped stdin — unless `REVORA_STORAGE_URL` or
`--storage-url-file PATH` supplies the URL. An explicit `--stdin`/`--storage-url-file`
value always wins over `REVORA_STORAGE_URL`. Run the migration by hand with
`python -m app.storage.cli migrate-from-postgres --stdin` (or
`migrate-to-postgres` for the reverse direction). Inspect the result with
`python -m app.storage.cli status` and `python -m app.storage.cli schema`.

Endpoints: `GET /api/v1/storage/status`, `POST /api/v1/storage/migrate-from-postgres`,
`POST /api/v1/storage/migrate-to-postgres`. While a migration is outstanding every data route
returns `503 MIGRATION_REQUIRED` (health, liveness and the storage routes stay reachable).
Errors are sanitized: a driver message that quotes the DSN never reaches the browser, the logs
or `storage_state.json`. The operator procedure, backup names and conflict policies are in
[docs/operations/storage-transition-runbook.md](docs/operations/storage-transition-runbook.md)
and the design in
[docs/architecture/storage-and-database.md](docs/architecture/storage-and-database.md).

## AI providers & models

![Integrated AI providers](docs/assets/images/revora-ai-providers-banner.png)

### Bring your own key

Providers are configured in-app with your own API keys and routed through LiteLLM. Verified
working: **Gemini**, **OpenAI**, **Claude (Anthropic)**, **DeepSeek**, **Groq** (first-class),
**NVIDIA NIM**, **OpenRouter**, **Cohere**, **Mistral**, **xAI/Grok**, **Ollama Cloud**.
**TrustedRouter** and **AI API (aiapi.network)** are seeded too. Any other LiteLLM-supported provider works the same way; the
in-app Providers page is the source of truth for what your deployment offers. Keys are encrypted
at rest, can be rotated, enabled/disabled, and have per-key health checks.

### Managed providers

| Provider | Scope | Enablement | Notes |
|---|---|---|---|
| **kLLM** | Reviews + Chat | `KLLM_ENABLED` **and** admin enables the seeded provider | Local inference via [kLLM](https://github.com/d-kavinraja/kllm) on your own machine (loopback needs no gateway key); model readiness/autoload lifecycle, telemetry and activity views. Primary managed-inference path. |
| **kLLM Cloud** | Reviews + Chat (per approved model) | `KLLM_CLOUD_ENABLED`, admin enables provider **and** approves each model | Optional Revora-managed relay in front of a pool of kLLM backends, not a single model provider. Only `/v1/models`, `/health`, `/v1/chat/completions` are used; readiness is pool-wide ("some backend warm") and requests may queue. Chat and Review eligibility are independent, per-model flags. |

kLLM is an independent project: **https://github.com/d-kavinraja/kllm**.

### Routing & execution semantics

- **MODE 1 — explicit repository mapping:** provider/model/key pinned per repository; fail-fast, zero fallback.
- **MODE 2 — user routing preferences:** single resolved provider with transient-only retries.
- **MODE 3 — nothing configured:** the review stops with an actionable error. It never executes with a model you did not resolve.
- Optional **repository fallback** (`fallback_enabled`) tries up to two ranked alternatives from the router, one attempt each; the saved mapping is never rewritten.
- Managed models are **approved by administrators (deny-by-default)** and can be overridden to *disabled* per model; revoking approval removes them from future routing immediately.

> [!IMPORTANT]
> **Data flow:** review and chat content is sent to whichever provider executes the request —
> your own provider account (BYOK), your own kLLM host, or the kLLM Cloud relay when you
> explicitly enable it. Revora does not claim zero retention or encryption beyond
> what each upstream provider documents; check your provider's policy before enabling it.

## Chat

| | Temporary Chat | Persistent Chat |
|---|---|---|
| Storage | In-memory only — nothing persisted | Stored per user in the active storage backend (SQLite or PostgreSQL) |
| History | Session only | Conversations with rename, edit, regenerate, revisions |
| Limits | Context trimmed to the model window | 500 messages/conversation · 100 conversations/user · 20 MB text/user |
| Availability | Feature flag `chat` | Feature flag `chat` + admin chat-mode toggle (can be read-only) |
| Providers | kLLM, kLLM Cloud, BYOK | Same |

## Review lifecycle & history

- **One review row per pull request (or local change set), one execution row per run.** Rerun,
  retry, and restart reuse the existing review row and append a new execution; the row is never
  duplicated for the same PR.
- **Review history** with per-review detail: findings, verification results, provider/model used, token usage and cost.
- **Execution snapshots** — each run records its immutable execution context (provider, model, key source), the reviewed diff snapshot, and a stage-by-stage timeline.
- **Actions** — cancel a `queued`/`pending`/`running` review; **rerun** a `completed` one; **retry** a `failed`/`timed_out` one; **restart** a `stopped`/`cancelled` one. An action outside its allowed status answers `400`; a rerun while a newer review for the same PR is active answers `409`. Cancel is `POST /api/v1/reviews/{id}/cancel`.
- **PR hygiene** — reruns edit the existing summary comment and PR review in place, so a PR never accumulates duplicate Revora comments.

Full semantics: [docs/features/review-lifecycle.md](docs/features/review-lifecycle.md).

## Platform administration

The admin console at `/admin` (separate admin sign-in) manages:

- **First-run setup** — a brand-new install shows one form (admin username, password, confirmation) and signs you in; no public registration is added, and an existing administrator is never recreated. Password recovery uses a terminal-issued, single-use code at `/recover`.
- **Environment** — the supported `backend/.env` / `frontend/.env.local` variables, with validation, backups, secret masking, template sync and a managed restart where the launcher supports it.
- **Users & installations** — accounts (including disable/enable), GitHub installations.
- **Repositories & reviews** — sync runs, per-repo review configuration, review oversight.
- **Providers, keys & models** — provider registry (enable/disable, model sync), key management, model approvals and availability overrides.
- **kLLM / kLLM Cloud** — lifecycle, readiness and per-surface gating of managed inference.
- **Feature flags** — canonical flags (`chat`, `reviews`, `review_initiation`, `api_keys_add`, `routing_mapping`, `usage`, `analytics`, `guide`, `kllm_page`, `kllm_cloud_page`) with live status/messages; a missing flag row means *enabled*.
- **Operations** — maintenance mode (admin routes stay operable), announcements (draft/published, scheduled), usage analytics, and an audit log of admin actions.

Details: [docs/features/admin-platform.md](docs/features/admin-platform.md).

## Deployment

Two Compose files ship in the repo:

| File | Use | Characteristics |
|---|---|---|
| `docker-compose.yml` | Development | `db`, `redis`, `backend`, `worker`, `frontend`; reads project-root `.env`; source bind mounts, exposed DB/Redis ports |
| `docker-compose.prod.yml` | Production | Pinned images, no reload/bind mounts, PgBouncer in front of Postgres, no exposed DB/Redis ports, resource limits, health checks on `/readyz` |

Key deployment facts (verified against the compose/Docker files; confirm the PgBouncer tag on
Docker Hub before the first production deploy):

- **Migrations run on start** — the backend container runs `alembic upgrade head` before serving.
- **Development stack:** PostgreSQL 15, Redis 7, backend (FastAPI), a dedicated `worker` service, and the Next.js frontend. The backend runs with `REVIEW_WORKER_ENABLED=false` so exactly one worker claims jobs, and the frontend uses direct mode (`NEXT_PUBLIC_USE_API_PROXY=false`) because the browser reaches the backend through the published port rather than the Docker network.
- **Production stack:** PostgreSQL 15, Redis 7, PgBouncer, backend (FastAPI, non-root user, embedded review worker), and the Next.js production build. There is no separate `worker` service; the API process runs the worker.
- **Health checks** gate dependent services (`pg_isready`, `redis-cli ping`, `curl /readyz`).
- **Frontend networking:** the browser calls same-origin `/api/v1`; the Next.js server reaches the backend over the Docker network — internal hostnames are never exposed to the browser.
- **Resource limits** are set per service (512 MB–1 GB) and `backend/start.sh` (the container entrypoint) is tuned for small hosts.

**Verification after deploy:** open `http://<host>:3000`, create or sign in to the administrator
account, confirm `/readyz` returns 200, install the GitHub App on a test repo and open a PR.
Common issues: webhook URL not reachable from GitHub (use a tunnel for local trials),
`GITHUB_WEBHOOK_SECRET` mismatch, missing `ENCRYPTION_KEY`/`JWT_SECRET_KEY` in production, or
`CORS_ORIGINS` not listing the frontend origin.

## Development

```
revora/
├── backend/              # FastAPI service (requires-python >=3.11)
│   ├── app/
│   │   ├── ai/           # LiteLLM wrapper + model registry + discovery
│   │   ├── api/v1/       # REST surface incl. webhooks, auth, chat, admin namespace
│   │   ├── pipeline/     # Review orchestration (stages, publish, upsert)
│   │   ├── retrieval/    # retrieval · ranking · compression · token budgets
│   │   ├── verification/ # finding verification engine
│   │   ├── indexing/     # code-graph builders (+ Tree-Sitter module, in development)
│   │   ├── intelligence/ # repo-intelligence detectors & engines
│   │   ├── orchestrator/ # immutable execution context + LLM orchestration
│   │   ├── queue/        # review job queue + embedded worker
│   │   ├── services/     # routing, keys, platform settings, managed providers…
│   │   └── github/ github_review/ prompt_engine/ knowledge/ sse/ security/ …
│   ├── alembic/          # migrations (PostgreSQL; run on container start)
│   └── tests/            # pytest (SQLite, asyncio-mode=auto)
├── frontend/             # Next.js app (Node 22.18+)
│   ├── scripts/          # build-docs-content.mjs (in-app docs generator)
│   └── src/
│       ├── app/          # (home), (auth), (dashboard), admin console, auth/callback
│       ├── content/docs/ # in-app docs source (frontmatter → generated registry)
│       └── lib/          # API transport, state, colocated *.test.mjs
├── docs/                 # as-built docs: getting-started/, architecture/, features/, providers/, operations/, development/, reference/, archive/ (index in docs/README.md)
├── tests/e2e/            # end-to-end scenario tests
├── scripts/              # dev helpers (migrations, backend, frontend)
└── docker-compose[.prod].yml
```

**Workflow** (see [CONTRIBUTING.md](CONTRIBUTING.md) for the full conventions):

- Backend: `pytest` green before pushing; `python scripts/check_ruff_baseline.py` must stay at baseline.
- Frontend: `npx tsc --noEmit` clean, `npm run lint` clean, `npm test` green, `npm run build` succeeds.
- In-app docs: edit `frontend/src/content/docs/*.md`, then `npm run docs:build`; `npm run docs:check` verifies the generated registry is current.
- Conventional Commits; keep PRs scoped.

**Docs deep dives** (full index in [docs/README.md](docs/README.md)): [installation](docs/getting-started/installation.md) · [first-run setup](docs/getting-started/first-run-setup.md) · [architecture overview](docs/architecture/overview.md) · [review engine](docs/architecture/review-engine.md) · [context engine](docs/architecture/context-engine.md) · [storage & database](docs/architecture/storage-and-database.md) · [providers & routing](docs/architecture/providers-and-routing.md) · [auth & security](docs/architecture/auth-and-security.md) · [deployment modes](docs/architecture/unified-deployment.md) · [chat](docs/features/chat.md) · [Local Review](docs/features/local-review.md) · [review lifecycle](docs/features/review-lifecycle.md) · [admin platform](docs/features/admin-platform.md) · [environment manager](docs/operations/environment-manager.md) · [admin recovery](docs/operations/admin-recovery.md) · [review worker](docs/operations/review-worker.md) · [troubleshooting](docs/operations/troubleshooting.md) · [testing](docs/development/testing.md) · [backend reference](docs/reference/backend.md) · [environment variables](docs/reference/environment-variables.md) · [CLI reference](docs/reference/cli.md) · [frontend guide](frontend/README.md)

## Security & privacy

- **Credential handling** — provider API keys are encrypted at rest (Fernet, `ENCRYPTION_KEY`) and never returned by any API; managed-service URLs/tokens (`KLLM_*`, `REVORA_*`) stay server-side.
- **Webhook authenticity** — every GitHub webhook is HMAC-verified against `GITHUB_WEBHOOK_SECRET` (mandatory in non-development environments).
- **Auth** — GitHub OAuth uses a single-use login-CSRF state minted through the same-origin BFF; sessions are HttpOnly cookies; sensitive endpoints are rate-limited. Administrator recovery codes are single-use, 15-minute, stored only as a SHA-256 hash, and revoke every admin session on use.
- **Least privilege** — containers run as non-root with dropped capabilities; only the services the app needs publish ports.
- **AI data flow** — review/chat content goes to the provider that executes the request (your BYOK provider, your kLLM host, or an enabled managed relay). No blanket privacy or zero-retention claims are made on behalf of upstream providers.
- **Reporting** — please use [private vulnerability reporting](SECURITY.md); do not open public issues for security-sensitive findings.

## Project status

Revora is under active development — expect breaking changes on feature branches. Honest notes on
what is complete today versus emerging:

| Area | Status |
|---|---|
| Review pipeline, verification, PR publishing, lifecycle | ✅ Implemented |
| Chat (temporary + persistent), BYOK providers, admin console | ✅ Implemented |
| First-run setup, environment manager, managed restart, admin recovery | ✅ Implemented |
| kLLM local inference | ✅ Implemented (disabled by default; enable the flag and the seeded provider) |
| kLLM Cloud relay | 🧪 Implemented behind flags; pool-wide readiness and per-model approval. See [providers & routing](docs/architecture/providers-and-routing.md) for the current routing behaviour |
| Tree-Sitter semantic indexing | 🚧 In development (current indexing is regex-based; the module ships with placeholder graphs) |

---

<p align="center">
  <a href="CONTRIBUTING.md">Contributing</a> ·
  <a href="SECURITY.md">Security policy</a> ·
  <a href="LICENSE">MIT License</a>
</p>
