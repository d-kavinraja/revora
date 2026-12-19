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
startup. The relational database is the application's data; the JSON documents
are an inspectable mirror. A transition is only complete when the relational
copy is verified (`backend/app/storage/relational_migrate.py` copies every
table registered on `Base.metadata`, in foreign-key order, by primary key).

### SQLite → PostgreSQL (automatic on startup)

When `DATABASE_URL` appears on a local-first install, the next start copies the
embedded database into PostgreSQL without an operator step
(`coordinator.run_startup_transition` → `json_pg_migrate.migrate_sqlite_to_postgres`):

1. The launcher backs up the complete local workspace (`backups/pre-sqlite-to-pg-<timestamp>/`:
   SQLite database via the online backup API, JSON documents, analysis runs,
   SHA-256 manifest) and snapshots a non-empty PostgreSQL destination into
   `destination-<timestamp>/destination.db`.
2. The copy reads the **embedded database**, never the JSON mirror. The mirror is
   written by a PostgreSQL export, so copying it silently dropped every row
   created after that export and every table the mirror has no document for
   (review executions, findings, queue jobs). That was the reported symptom:
   one local review and seven executions missing from PostgreSQL after a move.
3. Every table is copied in foreign-key order with `conflict_policy="source_wins"`
   (see [Reconciliation on restart](#reconciliation-on-restart-source_wins));
   a run that cannot order a difference aborts instead of discarding a value.
4. Every source primary key is read back and compared field by field
   (normalized for SQLite/PostgreSQL type differences), encrypted values are
   checked against the current `ENCRYPTION_KEY`, and serial sequences are
   advanced past the copied ids.
5. Only after verification does `storage_state.json` record the PostgreSQL
   backend. An interrupted run resumes from `migration_checkpoint.json`.

### PostgreSQL → JSON

When `DATABASE_URL` disappears after PostgreSQL was used:

1. The app enters `migration_required` before either server starts.
2. The previous URL must be supplied (masked input in the launcher, or the
   storage endpoint in the UI). `postgresql://`, `postgres://` and
   `postgresql+asyncpg://` are normalized to the asyncpg driver. Before any
   read, `storage_state.fingerprint(url)` (`sha256(host:port/database)`, no
   credential) must match the `postgres_fingerprint` recorded for this
   installation; a different server is refused without changing anything.
3. A read-only connection proves the current `ENCRYPTION_KEY` against
   `api_keys.encrypted_key` and `repositories.local_path_encrypted` in the
   **source** (fail closed before a backup or checkpoint is written), exports
   the JSON mirror, then restores every relational table into the embedded
   SQLite database at `REVORA_LOCAL_DATA_DIR/revora.db` (the same file the
   backend opens). Administrator accounts and the
   `setup.admin_bootstrap` marker are ordinary rows, so they migrate too.
4. Counts and referential integrity are validated, the relational copy is
   verified row by row, and the state switches to `json`. This direction uses
   `conflict_policy="source_wins"` too: work done on PostgreSQL after the last
   local copy is newer, so it lands in SQLite and is not silently dropped.
5. The source database is never written to; the probe only runs `SELECT`.

The `review_jobs` queue table is PostgreSQL-native (`UUID`/`ENUM`/`JSONB`);
SQLite cannot render its DDL, so the local schema creates it with portable
column types and its rows are copied like any other table.

Progress is checkpointed in `migration_checkpoint.json`; an interrupted run
resumes from the last completed table. A successful run clears its checkpoint
and keeps the pre-migration backup.

Both automatic directions take a lock before writing: PostgreSQL uses
`app/db/migration_lock.py` (a session advisory lock), and the local direction
re-checks `storage_state.sqlite_needs_sync()` after the lock is held, so two
processes starting together cannot interleave a copy.

### Reconciliation on restart (`source_wins`)

The automatic transition, `POST /storage/migrate-to-postgres`, and the
`migrate-to-postgres` CLI all default to `conflict_policy="source_wins"`. The
library-level default in `relational_migrate.copy_all()` is `fail`, so a caller
that does not choose a policy stops on the first difference instead of
overwriting it; pass `--conflict-policy fail` to get that behaviour from the
CLI.

For a primary key that exists on both sides with different values
(`relational_migrate._reconcile_row`):

| situation | outcome |
| --- | --- |
| source `updated_at` (else `created_at`) is newer | the destination row is `UPDATE`d, counted as `updated` |
| destination timestamp is newer (written while on PostgreSQL) | the destination row is kept, counted as `destination_newer`, listed with the column names in `migration-conflicts.json` |
| timestamps match and one side is `NULL` | the side holding the value wins: a cascade-nulled foreign key is restored, never lost |
| timestamps match and both sides hold different values | the run fails closed (`RelationalMigrationError`) and nothing is written; `--allow-unresolved` keeps the destination rows instead |

Guarantees on every direction:

- **No delete-and-reinsert.** Rows are inserted, or updated in place by primary
  key; a row that exists only in the destination is never removed.
- **A unique key is not a primary key.** When a row matches an existing
destination row by a unique column (a seeded `feature_flags.key`, a
  `provider_registry` name) the destination keeps its own id and only the other
  columns are reconciled. A *partial* unique index
  (`uq_reviews_active_local_per_repository`) is not treated as row identity at
  all, so several completed local reviews of one repository stay distinct.
- **Idempotent.** A second start inserts and updates nothing; the count is
  reported as `inserted_total: 0, updated_total: 0`.

`storage_state.sqlite_needs_sync()` decides whether a copy is needed. It
fingerprints the embedded database (table row counts plus a digest) against
`sqlite_synced_at`/`sqlite_synced_signature` in `storage_state.json`, so a JSON
document alone never makes the app think there is something to copy, and a new
local row does.

### Copy fidelity

A copy is only useful if the destination is then readable by the same code:

- Enum columns are read as text and rewritten under the labels the application
  writes (`review_jobs.status` holds `completed`, not `COMPLETED`). Legacy rows
  that stored enum *names* are normalized on the way in; reading them through
  the Enum type raised `LookupError` and used to abort the whole copy.
- `UUID(as_uuid=False)` columns hold bare 32-character hex in SQLite and the
  dashed form in PostgreSQL; comparisons canonicalize both, so an identical
  foreign key is not reported as a conflict on every restart.
- Recreated indexes keep their partial `WHERE` clause
  (`schema_sync.index_predicate`), otherwise
  `uq_reviews_active_local_per_repository` would forbid a second local review
  of the same repository forever.

## HTTP behavior during migration

- `GET /api/v1/storage/status`
- `POST /api/v1/storage/migrate-from-postgres`
- `POST /api/v1/storage/migrate-to-postgres`

While a migration is outstanding, every data route returns
`503 MIGRATION_REQUIRED`. Health, liveness, readiness, the storage routes, and
the API docs remain reachable. The frontend pages still load so they can render
the recovery prompt.

Middleware: `backend/app/middleware/storage_gate.py`.

## Migrations and the schema contract

The two backends are kept at the same application version by two different
mechanisms, and `app/db/schema_sync.py` is the one place that decides whether a
database is able to serve the running build.

- **PostgreSQL** is owned by Alembic. Revisions live in
  `backend/alembic/versions/`; `start.sh`, the Compose backend command and
  `run.sh` (when `DATABASE_URL` is set) run `alembic upgrade head` before the API
  or worker serve traffic, serialized by a PostgreSQL advisory lock
  (`app/db/migration_lock.py`). The application never
  alters a PostgreSQL schema: at startup it inspects it and records
  `current` vs `head`. A pending revision or a missing column makes `/readyz`
  return `503` with `reason: migrations_required` / `schema: out_of_date`.
- **SQLite** is owned by `Base.metadata.create_all()` plus
  `schema_sync.sync_sqlite_schema()`. `create_all` only creates *missing
  tables*; it never adds a column to a table that already exists. Without the
  second step a model that gains a column leaves every existing local database
  permanently behind, and the failure appears later as a `500` on unrelated
  endpoints. In this repository that was
  `no such column: review_executions.diff_text`.
- `schema_sync.ESSENTIAL_TABLES` and the per-column requirements are derived
  from `Base.metadata`, never hand-listed, so a new column is covered as soon as
  its model is registered.
- `python -m app.storage.cli schema` prints the drift (tables, columns, indexes,
  types, pending Alembic revision) and the result of the representative
  application reads. Add `--apply` to perform the additive SQLite upgrade; it
  only runs `ALTER TABLE ... ADD COLUMN` and `CREATE INDEX`, taking a file
  backup first.
- A change SQLite cannot express with `ALTER TABLE` (an incompatible column
  type) is applied with a transactional table rebuild: create the new table from
  the model, `INSERT .. SELECT` the shared columns, drop, rename, recreate
  indexes. Any failure rolls back and the original table is untouched.
- Never edit an applied migration. Add a new revision that works on both SQLite
  and PostgreSQL.
- Index creation during the additive SQLite upgrade and during a table rebuild
  preserves a partial unique index's predicate (`schema_sync.index_predicate`).
- Alembic revisions that only add an index are still needed: a restored
  PostgreSQL dump can report `alembic_version` at head while a partial index is
  missing. `20261213_1200_rrfix001` recreates
  `uq_reviews_active_local_per_repository` idempotently and refuses to run while
  duplicate active local reviews exist (it never deletes a row).

### What upgrades on startup, and what does not

`sync_sqlite_schema()` is additive and runs on every boot of a local-first
install:

1. create missing tables (with dialect-portable column types);
2. add missing columns as `NULL` (or via the model's constant default when the
   column is `NOT NULL`);
3. create missing indexes and unique constraints;
4. rebuild a table whose declared column types cannot hold the model's values;
5. re-inspect and fail closed if anything required is still missing.

It never drops a column, rewrites a value, or changes a primary key. A required
column with no default cannot be filled safely, so it is reported instead of
invented, and the process records itself as `degraded` for `/readyz`.

### Migration destinations

`relational_migrate.copy_all()` calls `schema_sync.assert_compatible()` on the
**destination before writing any row**, and `probe_essential_queries()` after
verification. A migration therefore cannot report success while the destination
is unreadable by the application: the row count and the primary keys are not the
only evidence.

## Storage state authority

`app/db/session.py` owns the answer to "which database is this process on?":

- `resolved_backend()` — `"postgresql"` or `"sqlite"`, once the engine exists.
- `engine_state()` — backend, whether it came from `DATABASE_URL` ("configured")
  or the embedded workspace ("local"), plus `degraded` and the schema report.
- A configured but unreachable PostgreSQL is **never** replaced by the embedded
  SQLite workspace. Production raises at startup; other environments build the
  PostgreSQL engine anyway and report `degraded`, so `/readyz` says
  `configured_database_not_selected` / `database_unreachable` instead of the app
  silently reading a different, often empty, database.
- `dispose_engine()` is called after every storage transition, so the next
  request rebuilds the engine against the new backend instead of keeping the one
  opened at startup.

`GET /api/v1/storage/status` reports both the configured mode
(`active_backend`) and the observed connection (`connected_backend`,
`degraded`, `schema_report`, `migrations`).

### Readiness

`GET /readyz` proves four things in order and stops at the first failure:
the configured database is the one selected, it accepts a connection, the
schema matches (or the Alembic revision is head), and the representative
application reads execute. Checks 3 and 4 use a cached report and one-row
probes, so the cost is a handful of tiny queries rather than a scan.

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
