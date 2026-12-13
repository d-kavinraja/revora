---
id: launcher-reference
title: Cross-Platform Launcher Guide
slug: /launcher-reference
section: Reference
order: 13
description: run.bat, run.ps1, run.sh and run.command flags, ports, logging, and the Ctrl+C Y/N lifecycle.
---

# Cross-Platform Launcher Guide

Four entry points, one supervisor:

| File | Platform | Role |
|---|---|---|
| `run.bat` | Windows | Thin `cmd.exe` entry point that hands over to `run.ps1` in the same window |
| `run.ps1` | Windows | The supervisor: preflight, migrations, processes, ports, prompt |
| `run.sh` | macOS / Linux | The supervisor for POSIX shells |
| `run.command` | macOS | Finder entry point that `exec`s `run.sh` |

## What the launcher does

Six reported steps:

1. **Environment & runtimes** — Python 3.11+, Node 22.18+, `backend/.env`
   (created from `.env.example` if missing), frontend dependencies.
2. **Local workspace & storage** — resolves `REVORA_LOCAL_DATA_DIR`, detects
   SQLite/JSON or PostgreSQL, and handles a required storage migration prompt.
3. **Database migrations** — PostgreSQL only: `alembic upgrade head`. With an
   empty `DATABASE_URL` the backend creates and verifies the embedded SQLite
   schema itself, so Alembic is skipped.
4. **Background workers/subsystems** — reported; they run inside the backend.
5. **Backend API** on port **8000**.
6. **Frontend Web UI** on port **3000**.

## Flags

| Windows (`run.ps1` / `run.bat`) | macOS/Linux (`run.sh`) | Effect |
|---|---|---|
| `-NoBrowser` / `--no-browser` | `--no-browser` | Don’t open the browser |
| `-Check` / `--check` | `--check` | Steps 1–3 only, then exit |
| `-Reload` / `--reload` | `--reload` | Uvicorn `--reload` for the backend |
| `-Force` / `--force` | `--force` | Kept for compatibility; occupied 8000/3000 are always cleared |
| `-NoAnim` / `--no-anim` | `--no-anim` | Skip the logo animation |
| `-NoInput` / `--no-input` | `--no-input` | Never prompt (fail with instructions if a migration is due) |
| `-StorageUrlFile PATH` / `--storage-url-file PATH` | `--storage-url-file PATH` | Read the previous PostgreSQL URL from a file |
| `-BackendPort N -FrontendPort N` | `REVORA_BACKEND_PORT=N REVORA_FRONTEND_PORT=N` | Custom ports |
| `-Help` / `-h` | `--help` / `-h` | Help |

## Ports are cleared before restart

If 8000 or 3000 is already occupied when you start the launcher, it logs the
owner and stops that process tree before continuing:

```text
[INFO] Port 8000 is already in use (PID 12345); stopping existing service before restart...
[ OK ] Port 8000 released
```

- **Windows:** `taskkill /F /T` on the owner, then polls until the port is free.
- **macOS/Linux:** `SIGTERM` to the process group, grace wait, then `SIGKILL`,
  then polls until free.

Re-running the launcher therefore restarts the stack instead of aborting. Only
ports this run actually started are swept during shutdown.

## Ctrl+C: the Y/N prompt

Both shells ask before stopping:

```text
Stop all Revora services and exit? [Y/N]:
```

- **Y** (`y`): stops both service trees, verifies ports 8000 and 3000 are
  released, and exits cleanly (code 0).
- **N** (`n`) or **Enter**: cancels, keeps both services running, and resumes the
  live log from the current offset.

On Windows the services are spawned in their own process groups (via
`CreateProcessW` with `CREATE_NEW_PROCESS_GROUP`) and assigned to a Win32 Job
Object created with `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`. During supervision,
Ctrl+C is read as an ordinary keystroke (`TreatControlCAsInput`), so neither
`cmd.exe` nor PowerShell can hijack it. Closing the terminal window still tears
everything down through the job object.

On macOS/Linux each service is its own process group (`setsid` on Linux, job
control on macOS), so `SIGINT` reaches the supervisor only.

## Logs and workspace

| Item | Location |
|---|---|
| Logs | `~/.revora/logs` (Windows: `%LOCALAPPDATA%\Revora\logs`), streamed live with `[api]` / `[web]` prefixes |
| Local workspace | `REVORA_LOCAL_DATA_DIR` or `~/.revora/local-workspace` |
| Backups | `<workspace>/backups/` before storage transitions |

`REVORA_COLOR_MODE` (`truecolor` / `256` / `16` / `none`) overrides colour
detection; `NO_COLOR` disables it.

## Development helpers

`scripts/dev-backend.ps1` starts the backend on Windows with the reload supervisor
(`scripts/dev_uvicorn.py`), which isolates the Uvicorn child in its own process
group so reload restarts never signal the launcher’s console. Production never
uses it.
