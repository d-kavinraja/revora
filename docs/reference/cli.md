# CLI reference

Every command runs against the same code and configuration the app uses. Run the
Python commands from `backend/` with the backend virtual environment so
`DATABASE_URL` and `REVORA_LOCAL_DATA_DIR` resolve identically.

## Launcher

Files: `run.sh`, `run.ps1` (and the thin `run.bat` / `run.command` entry points).

| POSIX | Windows | Effect |
|---|---|---|
| `--check` | `-Check` | Run steps 1–3 and exit (preflight, storage, migrations) |
| `--no-browser` | `-NoBrowser` | Do not open the browser |
| `--reload` | `-Reload` | Uvicorn `--reload` for the backend |
| `--force` | `-Force` | Kept for compatibility; occupied 8000/3000 are always cleared |
| `--no-anim` | `-NoAnim` | Skip the logo animation |
| `--no-input` | `-NoInput` | Never prompt; fail with instructions if a migration is due |
| `--storage-url-file PATH` | `-StorageUrlFile PATH` | Read the previous PostgreSQL URL from a file |
| `--help`, `-h` | `-Help`, `-h` | Usage |
| `REVORA_BACKEND_PORT`, `REVORA_FRONTEND_PORT` | `-BackendPort`, `-FrontendPort` | Custom ports |

Environment inputs: `REVORA_STORAGE_URL` (scripted previous URL),
`REVORA_CONTROL_DIR` (control files, default `<repo>/.runtime`),
`REVORA_COLOR_MODE` (`truecolor`, `256`, `16`, `none`), `NO_COLOR`.

The launcher starts six reported steps, clears occupied ports before starting,
and asks `Stop all Revora services and exit? [Y/N]` on Ctrl+C. Only ports this
run started are swept on shutdown.

## Environment bootstrap

`backend/scripts/bootstrap_env.py`

| Flag | Effect |
|---|---|
| (none) | Create/upgrade `backend/.env` and `frontend/.env.local` |
| `--check` | Report what would change; write nothing |
| `--json` | Machine-readable report on stdout; never prompts |
| `--repair` | Interactive recovery/replacement of missing security keys (terminal only) |

Exit code `2` means operator action is required (for example a missing key on an
existing install). Nothing is written until every decision is resolved.

## Environment manager

`backend/scripts/env_manager.py`

| Command | Effect |
|---|---|
| `show [--target backend\|frontend]` | Which internal keys are set (values never printed) |
| `backups [--target …]` | List automatic backups |
| `restore --target … [--backup NAME] [--yes]` | Restore the current file from a backup, after backing it up |
| `rotate-key --key SECRET_KEY\|JWT_SECRET_KEY\|ENCRYPTION_KEY [--yes]` | Generate a new key |
| `check` | JSON summary for scripts |
| `doctor` | Interactive key recovery (same flow as `bootstrap_env.py --repair`) |

`--allow-credential-loss` is required for `ENCRYPTION_KEY`; every stored
provider credential becomes unreadable.

## Administrator CLI

`backend/scripts/admin_cli.py`

| Command | Effect |
|---|---|
| `create [username]` | Create an administrator |
| `set-password <username>` | Rotate the password and revoke sessions |
| `reset-password [username]` | Interactive reset |
| `delete [username]` | Delete with typed confirmations |
| `recovery-token [username]` | Mint a one-time browser recovery code (15 min, shown once) |
| `deactivate <username>` | Disable and revoke sessions |
| `activate <username>` | Re-enable and clear lockout |
| `list` | List administrators |
| `cleanup` | Purge stale admin sessions |
| `maintenance off` | Leave maintenance mode |

## Storage

`python -m app.storage.cli <command>`

| Command | Effect |
|---|---|
| `migrate-from-postgres --stdin` | Export PostgreSQL into the local workspace (launcher default) |
| `migrate-from-postgres --url-file PATH` | Same, URL from a private file |
| `migrate-to-postgres [--conflict-policy source_wins\|fail\|merge] [--allow-unresolved]` | Copy the local workspace into `DATABASE_URL` |
| `status` | Print detected mode, reason, previous backend, recent backups |
| `schema [--apply]` | Report drift; `--apply` additively fixes SQLite only |

Never run two transitions at once. Stop Revora, including the worker, first.
See [the storage transition runbook](../operations/storage-transition-runbook.md).

## Development helpers

| Command | Purpose |
|---|---|
| `scripts/dev-backend.ps1` | Windows backend with the reload supervisor |
| `scripts/dev_uvicorn.py` | Runs Uvicorn in its own process group so reload never signals the console |
| `alembic upgrade head` | Apply migrations to PostgreSQL |
| `alembic revision --autogenerate -m "…"` | New revision (review it; keep SQLite compatibility) |

Production never uses the development helpers.

## Related

- [Installation](../getting-started/installation.md)
- [Environment manager](../operations/environment-manager.md)
- [Storage and database](../architecture/storage-and-database.md)
- [Testing](../development/testing.md)
