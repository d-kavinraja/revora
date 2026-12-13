# Installation

Two supported ways to run Revora, one backend and one frontend. Both end at the
same place: `http://localhost:3000`, an empty database, and the first-run
administrator form.

Modules and files named here: `run.sh`, `run.ps1`, `run.bat`, `run.command`,
`backend/scripts/bootstrap_env.py`, `docker-compose.yml`,
`docker-compose.prod.yml`, `compose.env.example`, `backend/.env.example`,
`frontend/.env.example`, `backend/app/main.py`.

## Requirements

| Component | Minimum | Notes |
|---|---|---|
| Python | 3.11+ | The backend and every CLI script |
| Node.js | 22.18+ | 24 recommended; the frontend test runner requires it |
| Docker | Optional | Only for the Compose path |
| PostgreSQL | Optional | 15+; production requires it |
| Redis | Optional | Shared cache/queue only |
| git | Required | Clone/index and local repository inspection |

No AI provider key is needed to start. Keys are entered in the running app.

## Option A — Docker Compose

Compose reads the **repository-root** `.env`, not `backend/.env`:

```bash
cp compose.env.example .env
cp frontend/.env.example frontend/.env.local
docker compose up --build
```

Fill `POSTGRES_PASSWORD`, `SECRET_KEY`, `JWT_SECRET_KEY`, `ENCRYPTION_KEY`, and
the GitHub values you use. The development stack also sets
`NEXT_PUBLIC_USE_API_PROXY=false` with `NEXT_PUBLIC_API_URL`, because the browser
reaches the backend through the published port while Next runs in a container.
The production stack (`docker-compose.prod.yml`) uses proxy mode with
`BACKEND_ORIGIN=http://backend:8000`.

`docker compose config` validates interpolation without starting anything.

## Option B — the no-Docker launcher

```bash
# Windows
run.bat            # or: .\run.ps1

# macOS / Linux
./run.sh           # or double-click run.command on macOS
```

The launcher is a supervisor, not an installer script. It runs six reported
steps:

| Step | What happens |
|---|---|
| 1 | Environment and runtimes: Python/Node versions, `backend/.env` created from the template if missing, frontend dependencies installed only when absent |
| 2 | Local workspace and storage: resolves `REVORA_LOCAL_DATA_DIR`, detects SQLite/JSON vs PostgreSQL, and handles a required storage migration |
| 3 | Database migrations: `alembic upgrade head` **only when `DATABASE_URL` is set**; the embedded SQLite schema is created by the backend |
| 4 | Background workers and subsystems: reported; they run inside the backend process |
| 5 | Backend API on port 8000 |
| 6 | Frontend on port 3000 |

Useful flags: `--check` (`-Check`) runs steps 1–3 and exits, `--no-browser`,
`--no-anim`, `--force` (kept for compatibility; occupied ports are always
cleared), `--no-input`, and `--storage-url-file PATH`. `run.sh --help` /
`.\run.ps1 -Help` is authoritative; [the CLI reference](../reference/cli.md)
lists every supported flag.

### Environment bootstrap

`backend/scripts/bootstrap_env.py` runs before anything starts and is
idempotent:

- a missing `backend/.env` is copied byte-for-byte from
  `backend/.env.example`; an existing file is never replaced;
- template variables added by a newer release are appended with their default
  under a marker comment, preserving comments, ordering, empty values, and
  custom variables;
- the three internal keys are handled differently on a fresh and an existing
  install (see [environment manager](../operations/environment-manager.md));
- nothing is written until every recovery decision is resolved and the candidate
  passes validation.

`--check` reports without writing; `--json` emits a machine-readable report;
`--repair` is the explicit interactive recovery path. Exit code `2` means an
operator action is required.

## Verify the installation

```bash
curl http://localhost:8000/livez     # process alive
curl http://localhost:8000/readyz    # storage + schema ready
```

`/readyz` answers `503` with a reason code when the database is unreachable, the
schema is out of date, or PostgreSQL is behind the Alembic head. See
[the backend reference](../reference/backend.md#health-and-readiness).

Open `http://localhost:3000`. Until an administrator exists, every page route is
redirected to `/setup`; the next step is
[first-run setup](first-run-setup.md).

## Where state lives

| Item | Location |
|---|---|
| Local workspace | `REVORA_LOCAL_DATA_DIR` (default `~/.revora/local-workspace`) |
| Logs | `~/.revora/logs` (Windows: `%LOCALAPPDATA%\Revora\logs`) |
| Launcher control files | `<repo>/.runtime` unless `REVORA_CONTROL_DIR` is set |
| Backups | `<workspace>/backups/` before every storage transition |

Never commit `.env`, `frontend/.env.local`, or the local workspace.

## Related

- [First-run setup](first-run-setup.md)
- [Environment manager](../operations/environment-manager.md)
- [Storage and database](../architecture/storage-and-database.md)
- [Testing](../development/testing.md)
