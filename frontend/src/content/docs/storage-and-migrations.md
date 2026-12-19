---
id: storage-and-migrations
title: Storage, Backups & Migrations
slug: /storage-and-migrations
description: Local SQLite/JSON vs PostgreSQL, the transition guard, backups, schema sync, and the storage CLI.
section: Administration
order: 10
---

# Storage, Backups & Migrations

Revora runs with **no database server** by default. PostgreSQL is optional
outside production, and the app is honest about which backend is authoritative
at any moment.

## The two modes

| | Local-first (default) | PostgreSQL |
|---|---|---|
| Trigger | `DATABASE_URL` empty | `DATABASE_URL` set |
| Location | `REVORA_LOCAL_DATA_DIR` (default `~/.revora/local-workspace`; Windows `C:\Users\<you>\.revora\local-workspace`) | The configured server |
| Structure | Embedded SQLite `revora.db` plus JSON documents (`repositories.json`, `reviews.json`, `users.json`, `settings.json`, `providers_and_keys.json`, `usage_events.json`) | The same records as tables |
| Required services | None | PostgreSQL 15+ |
| Redis | Optional | Optional |

`storage_state.json` in the local workspace records the active backend. The
`storage` mode is cached per process and recomputed from disk; a completed
migration flips it without a restart.

Never commit the local workspace.

## The transition guard

Removing `DATABASE_URL` after PostgreSQL was used does **not** silently switch
to SQLite. `storage_state.detect_mode()` returns `migration_required`, and the
storage-gate middleware answers `503` with:

```json
{
  "status": "migration_required",
  "code": "MIGRATION_REQUIRED",
  "detail": "<sanitized reason>"
}
```

Data routes stop; the setup, health, and maintenance surfaces stay reachable so
the operator can finish the move. The launcher does the same before either
server starts: it asks for the previous PostgreSQL URL with hidden input, or
reads it from `--storage-url-file PATH` / `REVORA_STORAGE_URL`. Non-interactive
runs use `--no-input` and fail with instructions instead of prompting.

The URL is never echoed, logged, or returned by an API. Driver errors pass
through `storage_state.sanitize_error` before they reach the browser.

## Moving between backends

### Local → PostgreSQL

Setting `DATABASE_URL` on a local installation triggers an automatic upgrade on
the next start: the launcher reports the pending change, writes
`backups/pre-sqlite-to-pg-<timestamp>/`, copies every local row into PostgreSQL
by primary key, and switches the recorded backend. Re-running is safe —
`source_wins` reconciliation compares `updated_at` and keeps the newer row.

By hand, from `backend/`:

```bash
python -m app.storage.cli migrate-to-postgres
```

| Flag | Effect |
|---|---|
| `--conflict-policy source_wins` (default) | Keep the newer row by `updated_at` |
| `--conflict-policy fail` | Stop on the first differing row |
| `--conflict-policy merge` | Keep the destination row and report the conflict |
| `--allow-unresolved` | Keep the destination row when no timestamp can order the two |

Conflicting rows are written to `migration-conflicts.json` in the local
workspace.

### PostgreSQL → local

```bash
python -m app.storage.cli migrate-from-postgres --stdin
```

The launcher uses exactly this command. The source database is read-only during
export, a `pre-pg` backup is written first, and an interrupted run resumes from
`migration_checkpoint.json`. `--url-file PATH` reads the URL from a file that is
readable only by the operator.

## Inspecting state

```bash
python -m app.storage.cli status
```

Prints the detected mode, the reason, the previous backend, and the five most
recent backups as JSON. Backups are directories under
`<workspace>/backups/`: `pre-json`, `pre-sqlite-to-pg`, and `pre-pg`.

## Schema and migrations

The two backends get their schema differently, and the documentation should not
pretend otherwise:

- **PostgreSQL** — Alembic owns the schema. When `DATABASE_URL` is set, the
  launcher runs `alembic upgrade head` as step 3 before starting either server.
  Schema changes ship as revisions under `backend/alembic/versions/`; an applied
  revision is never edited.
- **SQLite (local-first)** — the backend creates and verifies its own schema at
  startup (`Base.metadata.create_all` plus the additive
  `app/db/schema_sync.py` sync). Alembic is skipped for an empty
  `DATABASE_URL` on purpose: the historical migration chain is not batch-mode
  safe on SQLite, so running it would fail a fresh local install while changing
  nothing the application relies on.

`/readyz` reports drift instead of hiding it. If a table or column the app
reads is missing, the health check answers `503` with a reason code
(`schema_missing`, `schema_drift`, `database_unreachable`, and similar), and the
startup log names the failed probe.

To inspect (and, on SQLite only, additively repair) the schema:

```bash
python -m app.storage.cli schema          # report only
python -m app.storage.cli schema --apply  # SQLite: add missing columns/indexes
```

`--apply` never drops or rewrites anything, and PostgreSQL is never altered by
this command — run Alembic there.

## Backups before every transition

No transition overwrites the only copy:

1. The workspace is copied to a timestamped backup directory first.
2. The copy targets primary keys, so a re-run upserts rather than duplicates.
3. The recorded backend changes only after the copy and verification succeed.
4. Backups are never deleted automatically.

Recovery is a file operation: stop Revora, restore the backup directory over the
workspace, remove `DATABASE_URL` (or restore the previous one), and start
again. The repository's `docs/operations/storage-transition-runbook.md` covers
the same procedure with the operator checks.

## Related reading

- [Environment variables](/docs/environment-variables)
- [Troubleshooting](/docs/troubleshooting) — migration and health errors
- [Admin Portal](/docs/admin-portal) — environment editing and restart
