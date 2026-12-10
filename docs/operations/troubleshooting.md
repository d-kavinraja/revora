# Troubleshooting

Symptom-first fixes for the failures that show up most often. Commands assume
the repository root unless noted.

## Health and readiness

| Endpoint | Meaning |
| --- | --- |
| `GET /api/v1/health` | Static: the process is up. Always healthy when reachable. |
| `GET /livez` | Liveness: the process is running. |
| `GET /readyz` | Readiness: runs `SELECT 1` against the configured database. Returns `503` with `{"status":"not_ready","database":"disconnected"}` when it cannot connect. |

`/readyz` is the probe used by Docker Compose and orchestrators. If it fails,
the backend is up but its database is not reachable — check `DATABASE_URL`, the
`db` container, and PgBouncer (production).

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
2. Export PostgreSQL → local JSON:
   - Launcher: choose the export path and enter the URL when prompted (masked).
   - UI: `POST /api/v1/storage/migrate-from-postgres`.
   - CLI: `cd backend && python -m app.storage.cli migrate-from-postgres --stdin`.

While the flag is set, `storage`, `health`, `livez`, `readyz`, `/docs`, `/redoc`
and `/openapi.json` stay reachable. See
[storage-and-database.md](../architecture/storage-and-database.md).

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

## Where logs live

| Run path | Logs |
| --- | --- |
| Launchers | The terminal running `run.sh` / `run.ps1` / `run.bat` |
| Docker Compose | `docker compose logs -f backend` (and `worker`) |
| Local workspace | `REVORA_LOCAL_DATA_DIR` holds the state file, backups, and migration checkpoint |

Secrets are redacted by `app/security/error_sanitizer.py`; if you need raw
detail, raise the log level locally rather than disabling redaction.
