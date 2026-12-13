# Troubleshooting

Symptom-first fixes for the failures that show up most often. Commands assume
the repository root unless noted.

## Health and readiness

| Endpoint | Meaning |
| --- | --- |
| `GET /api/v1/health` | Static: the process is up. Always healthy when reachable. |
| `GET /livez` | Liveness: the process is running. |
| `GET /readyz` | Readiness: connectivity **and** schema compatibility **and** representative application reads. |

`/readyz` is the probe used by Docker Compose and orchestrators. A `200` means
all four of these hold, checked in order with the first failure deciding the
`503` body:

1. the configured database is the one actually selected
   (`reason: configured_database_not_selected`);
2. it accepts a connection (`reason: database_unreachable`);
3. the schema matches this build, or the Alembic revision is head
   (`schema: out_of_date`, `schema: migrations_required`);
4. one row from each essential table (`review_executions`, `reviews`,
   `repositories`, `users`, ...) can be read through the models
   (`reason: essential_query_failed`).

A `200` from `GET /api/v1/health` only means the process is up; it says nothing
about the database. Use `/readyz` for that.

## "Failed to load reviews" / "Failed to load some dashboard data"

These two banners — plus "Failed to load this repository's review history" and
"Failed to load review" — come from `GET /api/v1/reviews`,
`GET /api/v1/reviews/{id}` and `GET /api/v1/repositories/local/{id}/reviews`.
When all three fail together, the cause is usually the database schema, not the
frontend.

Diagnose with the CLI (read-only):

```bash
cd backend
python -m app.storage.cli schema
```

The JSON reports `missing_columns`, `incompatible_columns`, `missing_indexes`
and an `essential_queries` block naming the table that cannot be read. The
historical case was:

```text
missing_columns: ["review_executions.diff_text (TEXT)", "review_executions.diff_digest (VARCHAR(64))"]
essential_queries.failures: [{"table": "review_executions", "error": "no such column: review_executions.diff_text"}]
```

Repair an embedded SQLite workspace with the additive upgrade (a file backup is
written under `<local workspace>/backups/` first):

```bash
python -m app.storage.cli schema --apply
```

The backend also performs this upgrade itself at startup, so a restart is
usually enough. On PostgreSQL the same report means a pending Alembic revision:
run `alembic upgrade head` (the launchers already do).

Note that a restart alone does **not** fix a stale SQLite schema on builds
before this change: `Base.metadata.create_all()` never adds a column to an
existing table.

## `503 MIGRATION_REQUIRED`

Every data route returns:

```json
{ "code": "MIGRATION_REQUIRED", "status": "migration_required", "message": "..." }
```

This is intentional. It means PostgreSQL was the active backend and
`DATABASE_URL` is now empty, so serving an empty local store would look like
data loss.

Recovery options:

1. Put the previous PostgreSQL URL back and restart.
2. Export PostgreSQL → local storage:
   - Launcher: choose the export path and enter the URL when prompted (masked).
   - UI: `POST /api/v1/storage/migrate-from-postgres`.
   - CLI: `cd backend && python -m app.storage.cli migrate-from-postgres --stdin`.

   The export restores both the JSON mirror and every relational table into
   the local SQLite database, verifies every row, and only then switches the
   active backend. If the encryption key does not match the copied ciphertext,
   the migration stops and asks you to restore the original `ENCRYPTION_KEY`
   instead of switching.

While the flag is set, `storage`, `health`, `livez`, `readyz`, `/docs`, `/redoc`
and `/openapi.json` stay reachable. See
[storage-and-database.md](../architecture/storage-and-database.md).

## The launcher asks for a PostgreSQL URL

Paste the URL of the database Revora used before, for example
`postgresql://postgres:password@localhost:5432/revora_db`. All three forms are
accepted: `postgresql://`, `postgres://` and `postgresql+asyncpg://` (any case,
surrounding whitespace, quotes, or a copied `DATABASE_URL=` prefix are handled).
The migration always connects with the asyncpg driver.

- If the password contains `@`, `#`, `/`, `?`, `%` or a space, percent-encode it
  in the URL (`@` → `%40`).
- In PowerShell use single quotes so `$` in a password is not expanded:
  `$env:REVORA_STORAGE_URL = 'postgresql://...'`.
- `--storage-url-file PATH` reads a UTF-8 file (a BOM is fine); this is the
  safest non-interactive option on Windows.
- An explicit `--stdin` / `--storage-url-file` value wins over
  `REVORA_STORAGE_URL`.

## Adding DATABASE_URL after using local storage

The backend copies the complete local SQLite database into PostgreSQL before it
serves traffic, verifies it, and only then switches the active backend. Rows
PostgreSQL does not have are inserted; a row that exists on both sides is
reconciled by `updated_at` (`created_at` when absent), so newer local work is
not shadowed by an older PostgreSQL snapshot and a newer PostgreSQL row is kept
and reported. A difference that no timestamp can order stops the run and
reports the table, the primary keys, and the differing column names. Resolve it
by hand, or re-run keeping the destination rows:

```bash
cd backend
python -m app.storage.cli migrate-to-postgres --conflict-policy merge
```

PostgreSQL-only rows are never deleted. Never delete PostgreSQL data by hand
without a backup. Full procedure:
[storage-transition-runbook.md](storage-transition-runbook.md).

## Local reviews are missing after moving to PostgreSQL

Symptom: the Reviews page or the dashboard shows fewer reviews than the local
installation had, often exactly the newest ones; `review_executions` is short by
a similar amount; a review that was completed locally still shows `cancelled`.

Cause (fixed): the startup upgrade copied the JSON **mirror** instead of the
embedded database, and the mirror is written only by a PostgreSQL export. Rows
created after that export, and tables with no mirror document at all, never
arrived.

What the current build does: the transition reads `revora.db` directly,
reconciles every table by timestamp with `conflict_policy="source_wins"`, and
fails closed on a difference it cannot order. Re-running it is idempotent.

Check and repair:

1. Stop Revora, keep `DATABASE_URL` set, and start it again. The next boot
   re-runs the copy — `storage_state.sqlite_needs_sync()` compares a
   fingerprint of the local database with the marker written by the last
   successful copy.
2. If the run stops with `Some rows differ and carry no comparable timestamp`,
   the message names the table, the primary keys, and the differing *column
   names*. Compare those rows on both sides, or re-run with
   `python -m app.storage.cli migrate-to-postgres --allow-unresolved` to keep the
   destination values.
3. Confirm with `curl -s http://127.0.0.1:8000/api/v1/storage/status` and the
   Reviews page. Every copy keeps a pre-migration backup under
   `~/.revora/local-workspace/backups/`.

## Worker is not picking up reviews

- Check `REVIEW_WORKER_ENABLED`. The launchers run the worker in-process
  (`true`). The development Compose stack runs a dedicated `worker` service and
  sets the API to `false`; if you start only the backend container, nothing
  claims jobs.
- Check `/api/v1/reviews` for the job status. `queued` with no claim means no
  worker; `running` that never finishes means a stuck provider call.
- Concurrency: `REVIEW_WORKER_CONCURRENCY` is capped at 5 per process. More
  parallel reviews need more worker processes, not a higher value.
- Stale `running` jobs are recovered after the heartbeat timeout (max 3
  retries); stale `queued` jobs are failed by the recovery pass.
- Cancelled jobs are aborted by the worker's status watcher; if a cancel seems
  ignored, confirm the worker process is still alive.

Details: [WORKER_CONCURRENCY.md](WORKER_CONCURRENCY.md).

## SSE progress stalls or disconnects

- The stream is `GET /api/v1/reviews/{review_id}/stream`. It polls the database;
  a slow DB shows up as stalled progress without a dropped connection.
- The SSE route resolves auth with `get_current_user_for_stream`, so a missing
  or expired cookie closes the stream rather than returning a JSON 401.
- Proxies and load balancers can buffer SSE. Disable response buffering for the
  stream path and keep the read timeout above the review duration.
- Reconnecting replays from the last event id; a full reload re-reads the
  execution snapshot.

## Provider or model resolution fails

- An explicit repository mapping is fail-fast: it never falls back. The error
  names the mapping; fix it in **Settings → Routing**.
- With no mapping, the user route is used; with nothing configured, the review
  stops with an actionable error instead of guessing a model.
- Check **Settings → Providers** and **Settings → API keys**: a disabled
  provider or an invalid key removes all of its candidates.
- `fallback_enabled` tries at most two ranked alternatives, one attempt each; it
  does not rewrite the saved mapping.
- Run `POST /api/v1/api-keys/probe` for a bounded `/models` probe against a
  custom OpenAI-compatible endpoint.

See [providers-and-routing.md](../architecture/providers-and-routing.md).

## Chat requests fail

- `chat` feature flag disabled, or chat mode set to `disabled`/`read-only` by an
  admin. The backend enforces this; the UI hiding the button is not the only
  control.
- Persistent chat limits: 100 conversations per user, 500 messages per
  conversation, 20 MB stored text per user.
- No usable provider/model: same resolution rules as reviews.

See [chat.md](../features/chat.md).

## Docker Compose fails before the app starts

- Compose reads the **project-root** `.env`, never `backend/.env`. Create it
  from `compose.env.example`:

  ```bash
  cp compose.env.example .env
  ```

- `POSTGRES_PASSWORD` must match the credentials in the Compose `DATABASE_URL`.
- Missing `SECRET_KEY`, `JWT_SECRET_KEY`, or `ENCRYPTION_KEY` fails at import
  time, before the health endpoint is up.
- Validate the file without starting containers:

  ```bash
  docker compose config
  ```

- Production uses `docker-compose.prod.yml` and `${VAR}` interpolation from the
  same root `.env`; confirm the PgBouncer image tag on Docker Hub before the
  first deploy.

## Webhooks do not arrive

- The GitHub App webhook URL must be publicly reachable and end in
  `/api/v1/webhooks/github`. For local work, use a tunnel and register the
  tunnel URL in the GitHub App settings.
- `GITHUB_WEBHOOK_SECRET` must match GitHub's; signatures are HMAC-verified and
  a mismatch is rejected.
- A `403`/`401` from GitHub usually means the App is not installed on that
  repository, or the installation was revoked.

## Rerun is blocked by "GitHub App installation is configuration_error"

Two different integrations are involved, and a working OAuth sign-in proves
nothing about the second one:

| Integration | Settings | Used for |
| --- | --- | --- |
| GitHub OAuth | `GITHUB_CLIENT_ID`, `GITHUB_CLIENT_SECRET` | User sign-in only |
| GitHub App | `GITHUB_APP_ID`, `GITHUB_APP_PRIVATE_KEY`, `GITHUB_WEBHOOK_SECRET` | Installation tokens, diff/clone access, webhooks |

The rerun gate (`ReviewLifecycleService._ensure_review_target_usable_after_recheck`
in `backend/app/services/review_lifecycle.py`) re-probes the installation
metadata once before blocking, so a stale persisted status recorded while
credentials were missing or invalid recovers by itself after the credentials
are fixed and the backend is restarted (environment edits only take effect on
restart — Admin Portal → Environment reports the pending restart). The error
text names the concrete cause:

- **Missing settings** — the message lists the exact variable names to set
  under Admin Portal → Environment → GitHub App configuration.
- **Rejected credentials** — `GITHUB_APP_PRIVATE_KEY` is not a valid RSA key
  for `GITHUB_APP_ID`, or GitHub rejected the App JWT. Re-check both values
  belong to the same GitHub App, then restart.
- **Different GitHub App** — the installation belongs to another App than the
  configured `GITHUB_APP_ID` (including legacy rows whose `app_id` was never
  recorded; the recheck backfills it when the App matches). Point
  `GITHUB_APP_ID` at the owning App or reinstall the correct App.
- **Suspended / inaccessible / missing permissions** — the message says which;
  unsuspend, reinstall, or reauthorize with contents read, pull_requests
  write, and checks write permissions.

Completed GitHub reviews whose execution stored its diff (executions after
the `rrdiff001` migration, diffs up to 2 MiB) rerun from that verified stored
copy with no live GitHub access at all; only the result publishing step is
skipped while the installation is unreachable, and the review still persists
locally. Reviews without a stored diff validate live access first and are
never queued when it is unavailable. Local Reviews never depend on the
GitHub App in either case. Admins can inspect per-installation status,
`last_auth_error_category`, and `retry_after` under
Admin Portal → Installations.

## Local repository is rejected

- Local repositories require `ALLOW_LOCAL_REPOSITORIES=true` and an absolute
  path to a Git checkout.
- Private or loopback paths are fine locally; cloud deployments reject them.
- Connecting the same owner + normalized path twice returns `409 Conflict`
  instead of creating a duplicate.
- The path must be a Git work tree; a plain directory fails validation.

See [unified-repository-sources.md](../architecture/unified-repository-sources.md).

## Frontend cannot reach the backend

- Same-origin proxy is the default: the browser calls `/api/v1` and Next
  rewrites it to `BACKEND_ORIGIN` (server-only; required in production, defaults
  to `127.0.0.1:8000` in development).
- Direct mode is an explicit opt-out: `NEXT_PUBLIC_USE_API_PROXY=false` **and**
  `NEXT_PUBLIC_API_URL=http://localhost:8000/api/v1`. CORS is needed only in
  this mode. The development Compose stack sets exactly this pair, because its
  browser reaches the backend through the published port while the Next server
  runs in a container; the production stack uses proxy mode with
  `BACKEND_ORIGIN=http://backend:8000`.
- A login loop usually means the BFF cookie is not reaching the browser (wrong
  domain, HTTPS/Secure mismatch) or `frontend/.env.local` is missing the OAuth
  client id.

## First-run setup does not appear, or shows the wrong state

The decision comes from the database, not from files
(`app/services/setup.py::get_setup_status`):

- `GET /api/v1/setup/status` returns `required` whenever there is no
  `admin_users` row, even if a stale `setup.admin_bootstrap` marker remains;
  the browser is redirected to `/setup` automatically.
- If an administrator already exists, setup is `complete` and the browser goes to
  `/admin/login`. That is correct behavior for an existing install, including one
  restored from a backup.
- A stale marker (marker present, no administrator) reopens the setup form; a
  successful submit repairs the marker in the same transaction. The terminal
  recovery path (`cd backend && python scripts/admin_cli.py create`) remains
  available as a fallback.
- `unavailable` means the database could not be read (bad `DATABASE_URL`, missing
  schema). With an empty `DATABASE_URL` the backend creates the embedded SQLite
  schema at startup, so this points at the local workspace, not at Alembic. With
  an external database, fix `DATABASE_URL` and run `alembic upgrade head`
  (`run.ps1` / `run.sh` run that step for you when `DATABASE_URL` is set).

## Setup is rejected with 422 / 409

- `422` lists the field problems: username 3–64 characters from `a-z0-9._-` with
  no leading/trailing space, password at least 12 characters and at most 72 bytes
  (bcrypt), and the confirmation must match.
- `409` means setup was already completed (another tab, another browser, or a CLI
  recovery). Reload `/setup`; it switches to the login state.
- `429` is the rate limit on the create endpoint: wait a minute.

## Forgotten administrator username or password

The admin login page links to **Forgot administrator credentials?**
(`/recover`). That page never reveals usernames and never resets a password
on its own — recovery always starts from a terminal on this machine:

```powershell
cd backend
python scripts/admin_cli.py list              # usernames + status (no hashes)
python scripts/admin_cli.py reset-password    # pick account, hidden prompt
python scripts/admin_cli.py recovery-token    # one-time code for /recover
```

- `reset-password` (alias of the original `set-password <user>`) hashes the
  new password with the existing bcrypt implementation, clears lockout, and
  revokes every session of that account. There is deliberately no command to
  reveal an old password: only its hash is stored.
- `recovery-token` prints a code **once** (valid 15 minutes, single use).
  Only its SHA-256 hash is stored. Entering it on `/recover` with a new
  password resets the account, consumes the code, and revokes its sessions.
- Write commands announce the configured storage backend first; for a
  PostgreSQL target you must type the database name to confirm. The CLI uses
  the same `DATABASE_URL`/local-workspace selection as the app.

## Administrator deleted or replaced

```powershell
python scripts/admin_cli.py create            # prompt or ADMIN_BOOTSTRAP_* env
python scripts/admin_cli.py delete            # type username + DELETE to confirm
```

- Deleting an admin invalidates its sessions immediately; a browser still
  holding the old cookie gets `401`, the cookie is cleared, and navigation
  redirects to `/setup` (the database — no admin row — is the source of
  truth, stale marker or not).
- Deleting the **last** administrator removes the setup marker, so the next
  browser visit lands on first-run setup. Other admins, users, and data are
  untouched, and deletions/resets are written to the audit log (no secrets).

## An internal key is missing but the installation already exists

Deleting `backend/.env` does not lose the workspace, but Revora will refuse to
invent a replacement key over it. Recovery is terminal-only and the same on
Windows and Linux/macOS (`run.ps1` / `run.sh` call
`backend/scripts/bootstrap_env.py --repair`; by hand it is
`python backend/scripts/bootstrap_env.py --repair` or
`python scripts/env_manager.py doctor`).

- `ENCRYPTION_KEY` — choose to paste the original (hidden input) or point at a
  backup `.env` file, or abort. The candidate must be a Fernet key **and** must
  decrypt real stored ciphertext: the local SQLite workspace first, otherwise
  the configured PostgreSQL, read-only, before any migration copies a row. A
  key that cannot be proven is not written. Every other setting in
  `backend/.env` is preserved.
- `JWT_SECRET_KEY` — restore the original, or explicitly confirm a replacement
  (default **No**). A replacement signs out every user session; no stored data
  is lost.
- `SECRET_KEY` — restore the original, or explicitly confirm a replacement. It
  is required by `Settings` but has no runtime consumer in this release, so a
  replacement affects no data. Treat it as reserved.

Non-interactive runs (`--check`, `--no-input`, pipes, CI) never prompt and stop
with a structured report and exit code `2` instead. Nothing is written until
every decision is resolved and validated, so an aborted recovery leaves the
file byte-for-byte unchanged and creates no backup. If the original
`ENCRYPTION_KEY` is permanently lost, the encrypted values cannot be recovered
by password reset or any other means; start a separate empty workspace (new
`REVORA_LOCAL_DATA_DIR`) for a fresh install with newly generated keys.

PostgreSQL → JSON exports additionally refuse a URL whose
`host:port/database` fingerprint does not match the server this installation
last used, before reading any rows.

## A saved environment change is not live

- Check **Configuration → Environment**: variables saved but not applied are
  listed as "Saved, waiting for a restart", and the marker survives a backend
  restart (`.runtime/pending-restart.json`).
- Backend values need a backend restart. `NEXT_PUBLIC_*` values are compiled into
  the frontend bundle: in a production build run `npm run build` again; a restart
  alone cannot change them and the UI says so.
- In Docker Compose the page is read-only by design (Compose reads the root
  `.env`). Apply changes from the repo root:

  ```bash
  docker compose up -d --build
  ```

## Restart Revora is disabled

- `available: false` with "Revora was not started by a supported launcher" means
  the API cannot see `.runtime/manager.json` (bare `uvicorn`, container, or a
  custom supervisor). Start Revora with `run.ps1` / `run.sh`, or restart it
  yourself.
- A `409` on `POST /api/v1/admin/system/restart` means a restart is already
  queued or running.
- A restart that reports `rolled_back` worked: Revora failed to start with the new
  values, the launcher restored the newest backup and is running on the previous
  configuration. `failed` means the rollback did not start either — read the
  launcher window and `backend/.env`.
- Manual recovery: `cd backend && python scripts/env_manager.py backups` then
  `python scripts/env_manager.py restore --target backend --yes`.

## Where logs live

| Run path | Logs |
| --- | --- |
| Launchers | The terminal running `run.sh` / `run.ps1` / `run.bat` |
| Docker Compose | `docker compose logs -f backend` (and `worker`) |
| Local workspace | `REVORA_LOCAL_DATA_DIR` holds the state file, backups, and migration checkpoint |

Secrets are redacted by `app/security/error_sanitizer.py`; if you need raw
detail, raise the log level locally rather than disabling redaction.
