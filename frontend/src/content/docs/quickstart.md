---
id: quickstart
title: 5-Minute Quickstart
slug: /quickstart
section: Getting Started
order: 2
description: Clone Revora, start the stack with one launcher command, and verify ports 3000 and 8000.
---

# 5-Minute Quickstart

import Tabs from '@theme/Tabs';
import TabItem from '@theme/TabItem';

This is the shortest path from a clone to a running Revora. Provider keys are
added **after** it starts; you do not need one to launch.

## Prerequisites

- **Python 3.11+**
- **Node.js 22.18+** (24 recommended)
- Optional: **Docker** (only for the Compose path), a **GitHub App** (only for PR
  reviews), **PostgreSQL 15** and **Redis 7** (both optional).

## 1. Clone the repository

```bash
git clone https://github.com/d-kavinraja/revora.git
cd revora
```

## 2. Start the stack with the launcher

The launcher creates `backend/.env` from `backend/.env.example` when missing,
installs `backend/venv` and `frontend/node_modules` only if absent, runs
migrations, and starts both servers.

<Tabs groupId="os">
<TabItem value="windows" label="Windows">

```bat
run.bat
```

Or from PowerShell:

```powershell
.\run.ps1
```

If script execution is blocked:
`Set-ExecutionPolicy -Scope Process Bypass`.

</TabItem>
<TabItem value="macos" label="macOS">

```bash
./run.sh
```

Or double-click `run.command` in Finder (the same launcher in this Terminal
window). If the shell refuses: `chmod +x run.sh run.command`.

</TabItem>
<TabItem value="linux" label="Linux">

```bash
./run.sh
```

If the shell refuses: `chmod +x run.sh`.

</TabItem>
</Tabs>

Useful launcher flags:

| Goal | Windows | macOS / Linux |
|---|---|---|
| Preflight + migrations only | `.\run.ps1 -Check` | `./run.sh --check` |
| Don’t open the browser | `.\run.ps1 -NoBrowser` | `./run.sh --no-browser` |
| Skip the logo animation | `.\run.ps1 -NoAnim` | `./run.sh --no-anim` |
| Custom ports | `-BackendPort 8100 -FrontendPort 3100` | `REVORA_BACKEND_PORT=8100 REVORA_FRONTEND_PORT=3100 ./run.sh` |

## 3. Verify it is up

The launcher prints `REVORA IS READY` with both URLs. Check them yourself:

```bash
curl http://localhost:8000/livez     # backend process alive
curl http://localhost:8000/readyz    # backend + storage ready
```

Open **http://localhost:3000**. On a fresh install the first visit goes to
`/setup`; see the next step. Auto-generated API docs live at
**http://localhost:8000/docs** (development only).

Expected launcher shape:

```text
[1/6] Environment & Runtimes
[2/6] Local Workspace & Storage
[3/6] Database Migrations
[4/6] Background Workers & Subsystems
[5/6] Backend API Server (Port 8000)
[6/6] Frontend Web UI (Port 3000)

REVORA IS READY
Web UI            http://localhost:3000
API docs          http://localhost:8000/docs
```

## 4. Create the administrator

The first visit opens the setup form, because no administrator exists yet. Choose
a username and password; that account signs in at `/admin/login` and lands in
the Admin Portal. Setup never runs again once an administrator exists.

See [First run & recovery](/docs/first-run-setup) for the setup states, the
optional `ADMIN_BOOTSTRAP_*` variables, and the terminal recovery code if the
password is lost.

## 5. Choose how you sign in

- **GitHub:** sign in with the account that installed `Revora-PR` (see
  [GitHub App setup](/docs/github-app-setup)).
- **Local workspace:** if `ALLOW_LOCAL_REPOSITORIES=true` and
  `LOCAL_NO_AUTH_MODE=true`, use “Use a local repository” on the sign-in page.

## 6. Add a model

Open **Settings → Providers** and **Settings → API keys** to connect a provider,
or use `kLLM` for local inference. See
[AI providers & kLLM](/docs/providers-and-kllm).

## Stopping

Press **Ctrl+C**. The launcher asks
`Stop all Revora services and exit? [Y/N]`:

- **N** keeps both services running and resumes the live log.
- **Y** stops both process trees, verifies ports 8000 and 3000 are free, and
  exits.

Re-running the launcher later automatically stops whatever still owns the
ports before starting fresh servers.

## Docker alternative

```bash
cp compose.env.example .env
cp frontend/.env.example frontend/.env.local
# fill in POSTGRES_PASSWORD, SECRET_KEY, JWT_SECRET_KEY, ENCRYPTION_KEY, GitHub App values
docker compose up --build
```

Compose reads the project-root `.env`; the launchers read `backend/.env`.
