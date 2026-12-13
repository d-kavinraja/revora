# Environment manager

The Admin Portal edits the real environment files. This page is the contract for
that editor, the restart protocol it depends on, and the operator CLI behind it.

Modules and files: `backend/app/api/v1/endpoints/admin/environment.py`,
`backend/app/services/environment_config.py`, `backend/app/schemas/admin_env.py`,
`backend/app/core/env_registry.py`, `backend/app/core/env_files.py`,
`backend/app/services/runtime_control.py`,
`backend/app/api/v1/endpoints/admin/system.py`,
`backend/scripts/env_manager.py`, `run.ps1`, `run.sh`.

## Two files, one page

| Target | File | Read by |
|---|---|---|
| `backend` | `backend/.env` | The backend process |
| `frontend` | `frontend/.env.local` | The Next.js server and build |

Under Docker Compose the portal is read-only: values come from the
repository-root `.env` through Compose, and applying them means
`docker compose up -d --build` from the repo root. The page explains that and
disables the restart button rather than pretending to own containers.

## Endpoints

| Route | Purpose |
|---|---|
| `GET /api/v1/admin/environment` | Variables, groups, file revision, pending restart, backups |
| `PUT /api/v1/admin/environment/{backend\|frontend}` | Save `{expected_revision, changes}` |
| `GET /api/v1/admin/environment/{target}/template-sync` | Preview variables the template added since this file was created |
| `POST /api/v1/admin/environment/{target}/template-sync` | Apply that preview |

`changes` maps a variable name to a string value, or `null` to clear an optional
variable. Secret values are never returned: the read model reports
`secret`, `configured`, `masked`, and a `value` that is `null` for secrets and
absent variables.

## The write path

`save_environment()` is deliberately boring and ordered:

1. **Validate the whole candidate file.** Unknown names, locked keys, kind
   (boolean/integer/enum/url/json/text), bounds, choices, and a real `Settings`
   construction for the backend. Any problem rejects the entire save with `422`
   and a per-key `problems` list; nothing partial is written.
2. **Check the revision.** A stale `expected_revision` is `409`, so a second
   editor cannot overwrite a file that changed underneath it.
3. **Back up.** The current file is copied to
   `<local data dir>/backups/env/<target>/<file>.<timestamp>.bak`.
4. **Write atomically.** Temporary file, `fsync`, `os.replace`, mode `0600`.
5. **Record the restart.** Changed keys go into
   `.runtime/pending-restart.json`, which survives a backend restart.
6. **Audit.** `admin.environment_updated` records key names only.

Comments, ordering, empty values, and custom variables are preserved. The API
never accepts a path and never edits a custom variable.

## What can be read-only

| Reason | Meaning |
|---|---|
| Protected key | `SECRET_KEY`, `JWT_SECRET_KEY`, `ENCRYPTION_KEY` rotate only through `env_manager.py` |
| Process-environment override | Exported variables shadow the file under Pydantic; writing would create a permanently shadowed value |
| Container | Compose owns the values |
| Unknown key | Not in the registry; the editor does not invent variables |
| Deprecated key | Preserved for upgrades; the current code does not read it (`ENV_KEY_MODE`, `PR_STATE_SYNC_INTERVAL_MINUTES`) |

The process-environment rule has two cases:

- **Managed by the launcher** — `run.ps1` / `run.sh` scrub every key named in
  `backend/.env` from the environment before each backend respawn, so the file is
  authoritative after restart. The field stays editable.
- **External process** — a bare `uvicorn`, systemd, or a container has no such
  scrub. The field is locked and the save is refused.

Changing `APP_ENV`, `DEPLOYMENT_MODE`, `DATABASE_URL`, `REDIS_URL`, or
`REVORA_LOCAL_DATA_DIR` is flagged as a manual restart: it moves where Revora
stores or how it runs.

## Restart and rebuild

The backend cannot restart itself. Under the launcher it writes a request file
and lets the supervisor act:

1. `POST /api/v1/admin/system/restart` writes `restart.request.json` and answers
   `202`; a second request while one is open is `409`; outside a launcher it is
   `409` with an explanation.
2. The launcher stops the services it owns, starts the backend, waits for
   `/readyz` (falling back to `/livez`), then starts the frontend.
3. Only after both answer does it record `completed` and delete
   `pending-restart.json`.
4. The browser polls `GET /api/v1/admin/system/restart`, tolerating the window
   where the backend is down, and reports the launcher's actual outcome.

If the new configuration will not start, the launcher restores the newest backup
for each changed file, starts again, and reports `rolled_back`. If that also
fails it reports `failed` and stops, leaving the log and the broken value
visible. A half-successful start is never reported as success.

### Restart versus rebuild

| Variable | Requirement |
|---|---|
| Backend variable | Backend restart |
| Frontend server-only value (`BACKEND_ORIGIN`) | Frontend restart |
| `NEXT_PUBLIC_*` in development | Restart; Next re-reads it |
| `NEXT_PUBLIC_*` in a production build | `npm run build`, then start the server again |

The portal distinguishes `needs_frontend_restart` from
`needs_frontend_rebuild` and never claims a rebuild happened when only a restart
ran. A production build is outside the launcher's control.

## Template sync

`bootstrap_env.py` appends template variables that a newer release added.
The same operation is available in the portal: preview lists the missing names
with template defaults; apply writes only those, preserving everything else and
bumping the revision. It never overwrites an existing value.

## Operator CLI

`backend/scripts/env_manager.py`:

| Command | Effect |
|---|---|
| `show [--target backend\|frontend]` | Report which internal keys are set (never values) |
| `backups [--target …]` | List automatic file backups |
| `restore --target … [--backup NAME] [--yes]` | Restore the newest or a named backup (backs up the current file first) |
| `rotate-key --key SECRET_KEY\|JWT_SECRET_KEY\|ENCRYPTION_KEY [--yes]` | Generate a new key |
| `check` | Machine-readable JSON summary |
| `doctor` | Run the interactive key-recovery flow (`bootstrap_env.py --repair`) |

`ENCRYPTION_KEY` rotation requires `--allow-credential-loss`: every stored
provider credential becomes unreadable. Restore and rotate always back up the
current file first, so the operation is reversible.

## Related

- [Environment configuration](environment-configuration.md) — bootstrap and precedence rules
- [First-run setup](../getting-started/first-run-setup.md)
- [Environment variables](../reference/environment-variables.md)
- [Storage transition runbook](storage-transition-runbook.md)
