---
id: environment-setup
title: Environment, Storage & Database Setup
slug: /environment-setup
description: Configure backend/.env and frontend/.env.local, choose local-first or PostgreSQL storage, and understand migrations.
---

# Environment, Storage & Database Setup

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

AI provider keys are **not** read from this file. Add them in the running app
under **Settings → Providers** and **Settings → API keys**; they are encrypted at
rest with `ENCRYPTION_KEY` and never returned by the API.

Optional backend settings:

| Variable | Purpose |
|---|---|
| `REVIEW_WORKER_CONCURRENCY` | Review workers in-process (default 5, max 5) |
| `REDIS_URL` | Shared cache/queue instead of the in-process ones |
| `REVORA_BIND_HOST` | Backend bind address (default `0.0.0.0`; use `127.0.0.1` to stay local) |
| `CORS_ORIGINS` | Explicit frontend origins in production |
| `DEPLOYMENT_MODE` | `cloud`, `self_hosted` (default) or `local` |

## `frontend/.env.local` essentials

```ini
# Same-origin proxy mode is the default: the browser calls /api/v1
# Server-only backend origin used by the rewrite and BFF routes:
BACKEND_ORIGIN=http://localhost:8000

# Only for direct mode (explicit local-development opt-out):
# NEXT_PUBLIC_USE_API_PROXY=false
# NEXT_PUBLIC_API_URL=http://localhost:8000/api/v1

NEXT_PUBLIC_GITHUB_CLIENT_ID=...
NEXT_PUBLIC_SITE_URL=https://revora-pr.vercel.app

# Where the Docs links point (defaults to http://localhost:3001 in development)
# NEXT_PUBLIC_DOCS_URL=https://docs.example.com
```

`BACKEND_ORIGIN` is server-only and must never reach the browser.

## Storage: local-first by default

With `DATABASE_URL` empty, Revora needs **no database server**:

| | Local-first (default) | PostgreSQL |
|---|---|---|
| Location | `REVORA_LOCAL_DATA_DIR` (default `~/.revora/local-workspace`; Windows `C:\Users\<you>\.revora\local-workspace`) | `DATABASE_URL` |
| Records | Embedded SQLite plus JSON documents (`repositories.json`, `reviews.json`, `users.json`, `settings.json`, `providers_and_keys.json`, `usage_events.json`) | Same records |
| State | `storage_state.json` records the active backend | Same |
| Backups | `backups/` before every storage migration | Same |

Never commit the local workspace.

### Switching between JSON and PostgreSQL

- **Adding `DATABASE_URL` later:** on the next start the launcher reports a pending
  upgrade, writes `backups/pre-pg-<timestamp>/`, and copies every local record into
  PostgreSQL by id. Re-running is safe (upserts).
- **Removing `DATABASE_URL` after PostgreSQL was used:** the launcher stops at
  step 2 before either server starts and asks for the previous URL with masked
  input. The same prompt appears on `/login`, `/local-repositories` and the
  dashboard if you bypass the terminal. The URL is never echoed or logged.
- The source database is read-only during export; interrupted migrations resume
  from `migration_checkpoint.json`.

Non-interactive environments can pass the URL from a file:
`--storage-url-file PATH` (`-StorageUrlFile` on Windows), or `--no-input`
(`-NoInput`) to fail instead of prompting.

## Migrations

Alembic owns the schema. The launcher runs `alembic upgrade head` as step 3
before starting any server. To run it yourself from `backend/`:

```bash
alembic upgrade head
```

Schema changes always ship as a revision under `backend/alembic/versions/`; an
applied migration is never edited. The same migrations run against SQLite
(local-first) and PostgreSQL.

## Docker Compose configuration

Compose reads the project-root `.env`:

```bash
cp compose.env.example .env
cp frontend/.env.example frontend/.env.local
docker compose up --build
```

Fill `POSTGRES_PASSWORD`, `SECRET_KEY`, `JWT_SECRET_KEY`, `ENCRYPTION_KEY` and the
GitHub App credentials before starting. `backend/.env` is ignored by Compose.
