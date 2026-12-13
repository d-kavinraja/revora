# Storage transition runbook (JSON ⇄ SQLite ⇄ PostgreSQL)

Operator procedure for moving a Revora installation between the embedded
workspace and PostgreSQL without losing reviews, repositories, or user activity.
The behavior described here is implemented in
`backend/app/storage/coordinator.py`,
`backend/app/storage/json_pg_migrate.py`,
`backend/app/storage/relational_migrate.py`,
`backend/app/storage/storage_state.py`, and `backend/app/db/schema_sync.py`.
The design is documented in
[storage-and-database.md](../architecture/storage-and-database.md).

## Before you touch anything

1. Quit Revora, including the worker. Two processes must not start a transition
   at the same time.
2. Copy the whole local workspace somewhere safe:

   ```text
   ~/.revora/local-workspace/      →  ~/.revora/local-workspace.manual-<date>/
   ```

   That directory holds `revora.db` (the application's data when
   `DATABASE_URL` is empty), the JSON mirror, `storage_state.json`, and
   `backups/`.
3. Write down the PostgreSQL URL you are moving to or from. Store it in a
   password manager or an untracked file — never in the repository.
4. Do **not** regenerate `ENCRYPTION_KEY`. Encrypted columns (provider keys,
   local repository paths) can only be read back with the key that wrote them.

## Which database is authoritative?

| `DATABASE_URL` in `backend/.env` | Data lives in | `active_backend` |
| --- | --- | --- |
| empty | `~/.revora/local-workspace/revora.db` | `json` |
| set | the PostgreSQL database in the URL | `postgres` |

`storage_state.json` records the mode the app last completed a transition into.
It is not a second copy of the data: the relational database is the data, and
the JSON documents are an inspectable mirror. If the two disagree, the
relational database wins and the JSON mirror is refreshed from it.

## Step 1 — return to local storage (SQLite)

Use this when you want everything back on the machine, for example before
reconfiguring PostgreSQL.

1. Quit Revora.
2. Leave `DATABASE_URL` empty in `backend/.env` (or remove the line).
3. Start Revora. With a previous PostgreSQL installation the launcher (or the
   storage gate in the UI) asks for the URL you used before. Paste it; it is
   needed to read the data back. The fingerprint of the server must match the
   recorded one, otherwise the app refuses and changes nothing.
4. The app exports PostgreSQL into the embedded SQLite database, verifies every
   row, and records `active_backend: json`.

By hand (the launcher uses exactly this path):

```bash
cd backend
python -m app.storage.cli migrate-from-postgres --stdin
# or, non-interactively, from a file only you can read:
python -m app.storage.cli migrate-from-postgres --url-file /secure/revora.url
```

The source database is read-only during export. A `pre-pg-<timestamp>` backup of
the workspace is written first, and an interrupted run resumes from
`migration_checkpoint.json`.

Verify:

```bash
curl -s http://127.0.0.1:8000/readyz          # 200 {"status":"ready", ...}
```

Open **Reviews** and **Dashboard** in the UI. The counts must match what you had
on PostgreSQL. `python -m app.storage.cli schema` (run from `backend/`) prints
the schema drift and the result of the representative application reads.

## Step 2 — switch to PostgreSQL and let it migrate automatically

1. Quit Revora.
2. Set the URL in `backend/.env`:

   ```text
   DATABASE_URL=postgresql://user:password@host:5432/revora_db
   ```

   Percent-encode special characters in the password (`@` → `%40`). Prefer a
   file the app reads, or the launcher's prompt, over a shell command that
   leaves the value in your history.
3. Start Revora (`./run.sh`, `.\run.ps1`, `start.sh`, or `docker compose up`).
   Before serving, the backend brings PostgreSQL to the Alembic head and then
   copies the embedded database into it. You do not run the migration by hand.
   The automatic startup copy uses `source_wins` reconciliation.
4. Watch the copy finish. It is complete when `storage_state.json` records
   `active_backend: postgres`.

The copy is incremental by timestamp, not by "destination is empty":

- a local row PostgreSQL does not have is inserted;
- a local row whose `updated_at` is newer replaces the PostgreSQL value (this is
  the case that used to lose a review: local `completed` was reported while
  PostgreSQL still said `cancelled`);
- a PostgreSQL row that is newer is kept and listed in the report;
- a row that exists only in PostgreSQL is never deleted;
- a difference that no timestamp can order **stops the run** with
  `RelationalMigrationError` and writes nothing further.

`relational_migrate.CONFLICT_POLICIES` defines the choices:

| Policy | Behaviour |
|---|---|
| `source_wins` (automatic startup and CLI default) | Reconcile duplicate rows by `updated_at`, keep the newer value |
| `fail` | Stop on the first differing row |
| `merge` | Keep the destination row and report the conflict |
| `--allow-unresolved` | With a policy that would stop, keep the destination row instead |

Conflicting rows are listed in `migration-conflicts.json` in the local
workspace. Running it a second time inserts and updates nothing.

## Verify after either direction

```bash
cd backend
python -m app.storage.cli schema                 # drift + essential reads
python -m app.storage.cli status                 # mode, reason, recent backups
curl -s http://127.0.0.1:8000/readyz             # ready
curl -s http://127.0.0.1:8000/api/v1/storage/status
```

Then in the UI: Reviews list opens (no `500`), a review detail page renders its
diff, and the dashboard tiles are populated. A `503 MIGRATION_REQUIRED` here
means the state file and the environment disagree — see
[troubleshooting.md](troubleshooting.md#503-migration_required).

## If a run stops

Nothing is lost: the run aborts before recording the new backend.

- **Unresolved conflict** — the message names the table, the primary keys, and
  the differing *column names* (never values). Compare those rows on both sides
  and decide by hand, or re-run keeping the destination rows:

  ```bash
  cd backend
  python -m app.storage.cli migrate-to-postgres --conflict-policy merge
  ```

- **Duplicate rows in the destination** — the report lists the primary keys.
  Resolve them by deleting or merging there; the source is untouched.
- **A missing column or a pending Alembic revision** — the app reports
  `migrations_required`; run the migration path (`alembic upgrade head`) rather
  than adding the column by hand.
- **Something is wrong with the local database** — restore the workspace copy
  you took in "Before you touch anything" while Revora is stopped, and start
  again. `schema_sync` re-applies any additive upgrade on boot.

## Never do this

- Hand-edit `storage_state.json` to force a mode. Use the migration CLI or the
  storage endpoints; the coordinator writes backups around every transition.
- Delete `revora.db` to "start clean". It is the data.
- Copy JSON documents into `~/.revora/local-workspace` and expect the app to
  read them: the relational database is authoritative, and a stale mirror is
  exactly what made earlier transitions drop data.
- Run two installations against one PostgreSQL database.

## Related

- [Storage and database](../architecture/storage-and-database.md) — modes, schema sync, backups.
- [Environment manager](environment-manager.md) — editing `DATABASE_URL` safely.
- [CLI reference](../reference/cli.md) — every storage command and flag.
- [Troubleshooting](troubleshooting.md) — health and gate errors.
