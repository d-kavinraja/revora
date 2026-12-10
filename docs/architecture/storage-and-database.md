# Storage and database

Revora is local-first. A fresh checkout starts with **no database server**: it
uses embedded SQLite plus JSON documents under a local workspace. Setting
`DATABASE_URL` switches the same records to PostgreSQL without changing the
schema or the review engine.

This page is the as-built storage contract. It replaces the outdated claim that
PostgreSQL and Redis are required for every deployment.

## Modes

| Mode | Trigger | Where data lives |
| --- | --- | --- |
| `json` | `DATABASE_URL` empty | SQLite (`revora.db`) + JSON documents under `REVORA_LOCAL_DATA_DIR` |
| `postgres` | `DATABASE_URL` set | PostgreSQL |
| `migration_required` | PostgreSQL was used, `DATABASE_URL` is now empty | Nothing is served on data routes until the previous URL is supplied |

`APP_ENV` matters: production (`APP_ENV` not `development`/`testing`) refuses
the SQLite fallback and requires `DATABASE_URL`. Redis is optional in every
mode.

Source: `backend/app/core/config.py`, `backend/app/db/session.py`,
`backend/app/storage/storage_state.py`.

## Local workspace

Default location: `~/.revora/local-workspace` (Windows:
`C:\Users\<you>\.revora\local-workspace`). Override with
`REVORA_LOCAL_DATA_DIR`.

| Path | Contents |
| --- | --- |
| `revora.db` | Embedded SQLite database: repositories, reviews, executions, findings, users, settings, usage |
| `repositories.json` | Local repository documents |
| `reviews.json` | Review documents |
| `users.json` | User documents |
| `settings.json` | Platform settings |
| `providers_and_keys.json` | Provider snapshot (keys remain encrypted) |
| `usage_events.json` | Usage events |
| `storage_state.json` | Active backend (`json` or `postgres`) and a non-secret fingerprint |
| `backups/pre-pg-<timestamp>/` | Snapshot written before JSON → PostgreSQL |
| `backups/pre-json-<timestamp>/` | Snapshot written before PostgreSQL → JSON |
| `migration_checkpoint.json` | Resume state for an interrupted migration |
| `analysis_runs/` | Local analysis-run documents |

Never commit this directory. The launchers print its path on startup.

## PostgreSQL

Set `DATABASE_URL` to an async SQLAlchemy URL, for example:

```text
postgresql+asyncpg://revora:password@localhost:5432/revora_db
```

Under Docker Compose the URL is supplied by the Compose environment and points
at the `db` service. Production Compose routes through PgBouncer.

Pool settings (`DATABASE_POOL_SIZE`, `DATABASE_MAX_OVERFLOW`,
`DATABASE_POOL_TIMEOUT`, `DATABASE_POOL_RECYCLE`) are optional and applied only
when set.

## Transitions

`backend/app/storage/coordinator.py` decides the authoritative backend at
startup and performs the transition before data routes read anything.

### JSON → PostgreSQL

When `DATABASE_URL` appears on a local-first install:

1. A backup is written to `backups/pre-pg-<timestamp>/`.
2. Local records are copied into PostgreSQL by id; writes are upserts, so
   re-running is safe.
3. `storage_state.json` records the PostgreSQL backend and a non-secret
   fingerprint (`sha256(host:port/database)`), never the URL.

### PostgreSQL → JSON

When `DATABASE_URL` disappears after PostgreSQL was used:

1. The app enters `migration_required` before either server starts.
2. The previous URL must be supplied (masked input in the launcher, or the
   storage endpoint in the UI).
3. A read-only connection exports users, repositories, reviews, comments,
   analysis runs, usage events, and settings into local JSON.
4. Counts and referential integrity are validated, a backup is written to
   `backups/pre-json-<timestamp>/`, and the state switches to `json`.
5. The source database is never written to.

Progress is checkpointed in `migration_checkpoint.json`; an interrupted run
resumes from the last completed table.

## HTTP behavior during migration

- `GET /api/v1/storage/status`
- `POST /api/v1/storage/migrate-from-postgres`
- `POST /api/v1/storage/migrate-to-postgres`

While a migration is outstanding, every data route returns
`503 MIGRATION_REQUIRED`. Health, liveness, readiness, the storage routes, and
the API docs remain reachable. The frontend pages still load so they can render
the recovery prompt.

Middleware: `backend/app/middleware/storage_gate.py`.

## Migrations

- Alembic revisions live in `backend/alembic/versions/`.
- Docker containers run `alembic upgrade head` before serving.
- Local-first installs may have no Alembic step; `app/db/local_seed.py` seeds
  the provider catalogue on startup when needed.
- Tests use in-memory SQLite (`backend/tests/conftest.py`) with an explicit
  SQLite compatibility layer in `app/db/session.py`.
- Never edit an applied migration. Add a new revision that works on both SQLite
  and PostgreSQL.

## Ownership and integrity

- `Repository` is the single source of truth for GitHub and local sources;
  `source_kind` is `github` or `local_fs`.
- A user can access a repository when they own it directly (`owner_id`) or own
  the GitHub installation backing it. Local rows are always directly owned.
- Reviews, executions, findings, feedback, chat conversations, and usage rows are
  owner-scoped. Do not add a query that crosses owners.
- Duplicate local connections for the same owner and normalized path return
  `409 Conflict`.
- Historical `local_analysis_runs` / `analysis_events` rows are retained; nothing
  writes them any more.

See [unified-repository-sources.md](unified-repository-sources.md) and
[local-review.md](../features/local-review.md).

## Backup and restore

- Backups are directories written by `storage_state.backup_local_workspace()`
  before a transition.
- Restore by stopping the app, restoring the desired backup directory, and
  starting again; the state file must agree with the restored backend.
- Never hand-edit `storage_state.json` to force a mode. Use the migration CLI or
  the storage endpoints.

CLI:

```bash
cd backend
python -m app.storage.cli migrate-from-postgres --stdin
```
