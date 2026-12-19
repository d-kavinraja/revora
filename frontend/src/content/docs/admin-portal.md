---
id: admin-portal
title: Admin Portal & Environment Manager
slug: /admin-portal
description: The admin console's navigation, the environment editor's contract, and restart versus rebuild.
section: Administration
order: 9
---

# Admin Portal & Environment Manager

The admin console lives at **`/admin`** and is separate from the user dashboard:
it has its own sign-in at `/admin/login`, its own HttpOnly session cookie, and
its own navigation.

## Navigation

| Group | Pages |
|---|---|
| **Monitor** | Overview, Reviews, Audit, Review workspace |
| **Manage** | Users, Repositories, Installations |
| **System** | Providers, Models, kLLM, kLLM Cloud, Features, Custom endpoints, Platform, Environment, Maintenance, Announcements |

Every page is reachable while the app is in maintenance mode: the console is the
way out of a failed configuration, so it must stay up when the dashboard does
not.

## The Environment page

**System → Environment** edits the real files the launcher and backend read.
There is one tab per file:

| Tab | File |
|---|---|
| Backend | `backend/.env` (`COMPOSE` installs read the project-root `.env` instead) |
| Frontend | `frontend/.env.local` |

The page shows, per variable: group, description, state (configured / empty /
custom / locked / deprecated), whether it is a secret, and whether a change
needs a backend restart, a frontend restart, or a frontend rebuild. Secret
**values are never sent back to the browser**; they are described as configured
and can only be replaced or cleared.

### Editing contract

- `GET /api/v1/admin/environment` returns the variables, groups, the file
  revision, any pending-restart marker, and the backup list.
- `PUT /api/v1/admin/environment/{backend|frontend}` accepts
  `{expected_revision, changes}`. `null` clears an optional variable.
- `GET|POST /api/v1/admin/environment/{target}/template-sync` previews and
  applies newly added template variables without touching existing values.

The write path is fixed:

1. Validate the whole candidate file — unknown names, locked keys, per-key
   kind/range/choices, and a real `Settings` construction for the backend. Any
   problem rejects the entire save with `422` and per-key `problems`; nothing
   partial is written.
2. A stale `expected_revision` is refused with `409`, so a second editor cannot
   silently overwrite a file that changed underneath it.
3. The current file is copied to
   `<local data dir>/backups/env/<target>/<file>.<timestamp>.bak`.
4. A temporary file is written, fsynced, then atomically replaced with mode
   `0600`.
5. Changed keys are recorded in `.runtime/pending-restart.json`, which survives
   a backend restart.
6. An `admin.environment_updated` audit entry records key names only.

Comments, ordering, empty values, and custom variables are preserved. The API
never edits custom variables and never accepts a path.

### Why a variable can be read-only

- **Protected keys** — `SECRET_KEY`, `JWT_SECRET_KEY`, `ENCRYPTION_KEY` are
  managed by the bootstrap/CLI tooling. Change them with
  `python scripts/env_manager.py rotate-key`, never by hand.
- **Process-environment override** — Pydantic gives exported variables
  precedence over the file. Under the launcher, the managed restart scrubs the
  file's keys from the process environment, so the file is authoritative and
  editing stays available. Under a bare `uvicorn`, systemd, or a container, the
  field is locked and the save is refused instead of writing a permanently
  shadowed value.
- **Containers** — Compose passes values through the compose file, so the page
  is read-only there. Apply changes from the repository root with
  `docker compose up -d --build`.

## Restart, rebuild, or redeploy

The backend cannot restart itself. It delegates to the launcher that owns the
process:

- `GET /api/v1/admin/system/restart` reports `managed`, `available`, the
  pending restart, and the last outcome.
- `POST /api/v1/admin/system/restart` answers `202` with a request id. A second
  request while one is open gets `409`.
- The launcher stops the services it started, starts the backend, waits for
  `/readyz` (falling back to `/livez`), then starts the frontend. Only after
  both answer does it record `completed` and clear `pending-restart.json`.
- If the new configuration fails to start, the launcher restores the newest
  backup for each changed file and reports `rolled_back`. If that also fails it
  reports `failed` and stops so the log and the bad value stay visible.

| Change | What is required |
|---|---|
| Backend variable (`backend/.env`) | Backend restart |
| Frontend server-only variable (`BACKEND_ORIGIN`) | Frontend restart |
| `NEXT_PUBLIC_*` variable | Development: restart. Production build: `npm run build`, then start the server again |
| `APP_ENV`, `DEPLOYMENT_MODE`, `DATABASE_URL`, `REDIS_URL`, `REVORA_LOCAL_DATA_DIR` | Manual restart — they move where Revora stores or how it runs |

The portal never claims a rebuild happened when only a restart ran. Outside a
supported launcher, `available` is `false` and the page explains how to restart
manually instead of offering a button that cannot work.

## The rest of the console

- **Features** — runtime feature flags. Flags gate surfaces such as review
  initiation; they do not replace deployment-mode capability checks.
- **Providers / Models** — provider registry, model sync, per-model approval.
- **kLLM / kLLM Cloud** — server-owned managed providers; both need the server
  flag and an administrator enabling the provider.
- **Maintenance** — puts the product into maintenance mode while the console
  stays reachable.
- **Announcements** — operator messages shown to users.
- **Audit** — administrative actions, including environment saves, restarts,
  recovery issuance, and password resets.

## Related reading

- [First run & recovery](/docs/first-run-setup)
- [Environment variables](/docs/environment-variables)
- [Storage & migrations](/docs/storage-and-migrations)
- [Launcher guide](/docs/launcher-reference)
