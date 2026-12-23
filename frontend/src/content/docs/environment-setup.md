---
id: environment-setup
title: Environment & Database Setup
slug: /environment-setup
section: Getting Started
order: 3
description: Configure backend/.env and frontend/.env.local and choose the storage mode.
---

# Environment & Database Setup

Revora has two supported setup paths, and they read **different** env files on
purpose:

| Path | Reads |
|---|---|
| Docker Compose | Project-root `.env` (plus `frontend/.env.local`) |
| No-Docker launchers (`run.bat`, `run.ps1`, `run.sh`, `run.command`) | `backend/.env` |

The launcher creates `backend/.env` from `backend/.env.example` on first run.

## `backend/.env` essentials

```ini
# Security (REQUIRED)
SECRET_KEY=...
JWT_SECRET_KEY=...
ENCRYPTION_KEY=...

# Storage: leave empty for local-first, or set PostgreSQL
# DATABASE_URL=postgresql+asyncpg://revora:changeme@localhost:5432/revora_db
# REVORA_LOCAL_DATA_DIR=

# GitHub OAuth (needed for GitHub sign-in)
GITHUB_CLIENT_ID=...
GITHUB_CLIENT_SECRET=...

# GitHub App (needed for repository access and PR reviews)
GITHUB_APP_ID=...
GITHUB_APP_PRIVATE_KEY="-----BEGIN RSA PRIVATE KEY-----\n...\n-----END RSA PRIVATE KEY-----"
GITHUB_WEBHOOK_SECRET=...
```

Generate the three secrets:

```bash
python -c "import secrets; print(secrets.token_urlsafe(32))"                 # SECRET_KEY / JWT_SECRET_KEY
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"  # ENCRYPTION_KEY
```

The launcher does this for you on a genuinely fresh install; a key missing from
an existing installation requires explicit recovery instead of silent
replacement.

AI provider keys are **not** read from this file. Add them in the running app
under **Settings → Providers** and **Settings → API keys**; they are encrypted at
rest with `ENCRYPTION_KEY` and never returned by the API.

Optional backend settings:

| Variable | Purpose |
|---|---|
| `REVIEW_WORKER_CONCURRENCY` | Review workers in-process (default 5, max 5) |
| `REVIEW_PROMPT_TOKEN_BUDGET` | Prompt/context budget for PR reviews in tokens (default 16000, 4000–64000) |
| `REDIS_URL` | Shared cache/queue instead of the in-process ones |
| `CORS_ORIGINS` | Explicit frontend origins in production |
| `DEPLOYMENT_MODE` | `cloud`, `self_hosted` (default) or `local` |

The full list, including every supported key and its default, is in
[Environment variables](/docs/environment-variables).

## `frontend/.env.local` essentials

```ini
# Same-origin proxy mode is the default: the browser calls /api/v1
# Server-only backend origin used by the rewrite and BFF routes:
BACKEND_ORIGIN=http://127.0.0.1:8000

# Only for direct mode (explicit local-development opt-out):
# NEXT_PUBLIC_USE_API_PROXY=false
# NEXT_PUBLIC_API_URL=http://localhost:8000/api/v1

# Canonical public origin (empty = auto-detect on Vercel / localhost in dev)
NEXT_PUBLIC_SITE_URL=https://revora.example.com

# Where the Docs links point (empty uses the bundled /docs route)
# NEXT_PUBLIC_DOCS_URL=/docs
```

`BACKEND_ORIGIN` is server-only and must never reach the browser.

GitHub sign-in needs `GITHUB_CLIENT_ID` and `GITHUB_CLIENT_SECRET` in
`backend/.env` only. The frontend derives the OAuth callback from its own origin
(`<origin>/auth/callback`); no client id is inlined into the browser bundle.

## Choose the storage mode

- **Local-first** (default): leave `DATABASE_URL` empty. Revora uses an embedded
  SQLite database plus JSON documents under `REVORA_LOCAL_DATA_DIR`. No database
  server and no Redis are required.
- **PostgreSQL**: set `DATABASE_URL` to a reachable server. Production refuses
  the SQLite fallback.

Switching between the two, backups, schema sync, and the storage CLI are covered
in [Storage, backups & migrations](/docs/storage-and-migrations).

## Docker Compose configuration

Compose reads the project-root `.env`:

```bash
cp compose.env.example .env
cp frontend/.env.example frontend/.env.local
docker compose up --build
```

Fill `POSTGRES_PASSWORD`, `SECRET_KEY`, `JWT_SECRET_KEY`, `ENCRYPTION_KEY` and the
GitHub App credentials before starting. `backend/.env` is ignored by Compose.

## Next step

Start the stack, then create the administrator:
[First run & recovery](/docs/first-run-setup).
