# Environment configuration and first-run setup

How a fresh checkout becomes a running Revora, and how an administrator changes
the supported variables afterwards. Modules: `backend/scripts/bootstrap_env.py`,
`backend/app/core/env_files.py`, `backend/app/core/env_registry.py`,
`backend/app/services/setup.py`, `backend/app/services/environment_config.py`,
`backend/scripts/env_manager.py`, `frontend/src/app/setup/page.tsx`,
`frontend/src/app/admin/(console)/environment/page.tsx`, `run.ps1`, `run.sh`.

## What the launcher does before anything starts

`run.ps1` and `run.sh` run the same bootstrap step, which is idempotent and safe
to run repeatedly:

1. If `backend/.env` is missing it is copied byte-for-byte from
   `backend/.env.example`; `frontend/.env.local` from `frontend/.env.example`.
   An existing file is never replaced.
2. Template variables added by a newer release are appended with their template
   default, under a marker comment. Existing values, comments, ordering, empty
   values and custom variables are preserved; nothing is duplicated.
3. The three mandatory internal keys are **not** treated the same way on every
   run, because a key that is missing from an existing installation is not the
   same situation as a fresh checkout:

   | Key | Fresh install | Existing install, key missing |
   |---|---|---|
   | `ENCRYPTION_KEY` | generated with `Fernet.generate_key()` | never generated. The terminal prompts for the original (hidden input) and proves it against stored ciphertext before accepting it. |
   | `JWT_SECRET_KEY` | generated with `secrets.token_urlsafe(32)` | restore the original, or explicitly confirm a replacement (default **No**; a replacement signs out every session). |
   | `SECRET_KEY` | generated the same way | restore the original, or explicitly confirm a replacement. `Settings` requires it; no runtime consumer uses it in this release, so it is documented as reserved. |

   "Existing install" is detected from evidence, not from the mere presence of a
   copied `.env` template: local workspace records or `revora.db`, a previous
   env backup, a configured `DATABASE_URL`, an already configured internal key,
   or a recorded `storage_state.json`. A blank template from a first run that
   crashed is still a fresh install.

4. Nothing is written until every recovery decision is resolved and the final
   candidate passes validation, so an aborted recovery leaves both files
   byte-for-byte unchanged and creates no backup. Recovery is terminal-only:
   `--json`, `--check`, a pipe, or CI never prompts and never generates over an
   existing install; they exit `2` with a structured report instead.

Only two files are touched: `backend/.env` and `frontend/.env.local`. The
bootstrap never prints a value; `python scripts/bootstrap_env.py --json` reports
what was created/generated/restored/replaced/added by name. The launchers branch
on the report fields (`blocked`, `recovery_required`, `install`), never on
human-readable text. Exit code `2` means an operator action is required (for
example a malformed `ENCRYPTION_KEY` or a missing key on an existing install),
and the launcher stops with an `ERR` badge unless it can open the guided
terminal recovery.

`python scripts/bootstrap_env.py --repair` (also `python scripts/env_manager.py
doctor`) runs that recovery flow by hand. On a PostgreSQL-backed install the
key is verified read-only against the source database before any migration
copies a row; when the source cannot be reached the launcher refuses to guess.

Local-first first run needs no GitHub OAuth, GitHub App, AI provider key, kLLM
credential, PostgreSQL or Redis. Those are optional integrations.

## First-run setup

Whether the browser shows setup is decided by the **database**, never by the
presence of an `.env` file (`app/services/setup.py::get_setup_status`):

| State | Meaning | What the UI does |
|---|---|---|
| `required` | no administrator row exists (with or without a stale completion marker) | shows the create-administrator form; a successful submit repairs the marker |
| `complete` | at least one `admin_users` row exists | sends the browser to the normal admin login |
| `unavailable` | the database could not be read | explains the failure; no form, no guesswork |

The marker is `platform_settings.key = 'setup.admin_bootstrap'`. It is written
in the same transaction as the account, so an interrupted request cannot leave a
half-created installation.

Creating the first administrator (`POST /api/v1/setup/initialize`):

- server-side validation (username pattern and length, password length and the
  bcrypt 72-byte cap, confirmation match);
- one account, the existing bcrypt hashing and the existing admin session
  mechanism are reused — no second auth pipeline;
- the admin row, the marker, the session and an audit entry commit together;
- a unique marker insert is the race barrier on a fresh install: two concurrent
  submits produce one account and one `409` for the loser. When only a stale
  marker exists, its row is locked (`SELECT ... FOR UPDATE`) and the loser
  re-checks for an administrator after acquiring it;
- the response sets the same opaque, HttpOnly `revora_admin_session` cookie as
  the login form, and the page then confirms the session through the BFF before
  navigating to `/admin/environment?welcome=1`;
- no password or hash is returned, logged or audited.

Once `complete`, the endpoint answers `409` and the page never renders the form
again. An existing installation with an administrator is never touched by this
flow.

## Editing variables in the Admin Portal

The portal page **System → Environment** edits the real files. It has a tab per
file; secrets are masked and can only be replaced or cleared.

- `GET /api/v1/admin/environment` returns the supported variables, their state
  (configured/empty/managed/custom), groups, pending-restart marker and backups.
  Secrets are described, never disclosed.
- `PUT /api/v1/admin/environment/{backend|frontend}` accepts
  `{expected_revision, changes}`; `null` clears an optional variable.
- `POST /api/v1/admin/environment/{target}/template-sync` adds only the
  template variables that are missing, with template defaults.

The write path is fixed:

1. validate the whole candidate configuration (unknown names, locked keys,
   per-key kind/range/choices, and a real `Settings` construction for the
   backend) — any problem rejects the entire save with `422` and per-key
   `problems`;
2. refuse a stale `expected_revision` with `409` instead of overwriting a file
   another editor changed;
3. copy the current file to
   `<local data dir>/backups/env/<target>/<file>.<timestamp>.bak`;
4. write a temporary file, `fsync`, then `os.replace`; mode `0600`;
5. record the affected keys in `.runtime/pending-restart.json`, which survives a
   backend restart;
6. audit `admin.environment_updated` with key names only.

Protected variables (`SECRET_KEY`, `JWT_SECRET_KEY`, `ENCRYPTION_KEY`) are
read-only in the API and the UI; the backend validates names, never accepts a
path, and never edits custom variables.

### Process-environment overrides

Pydantic gives process-environment values precedence over `backend/.env`, so
a variable exported into the backend's shell shadows the file. The portal
shows the effective source per variable:

- **Managed launcher** (`run.ps1`/`run.sh` started the backend): the launcher
  scrubs every key named in `backend/.env` from the environment before each
  backend (re)spawn, so the file is authoritative after restart. Such fields
  stay editable; saving writes the file and the managed restart applies it —
  the old exported value cannot come back.
- **External process** (no launcher: manual `uvicorn`, systemd, Docker,
  hosting): the field is locked with an explanation, and the save API refuses
  the change instead of writing a permanently shadowed file value. Remove
  the variable from the process environment (or switch to the launcher) to
  manage it through the portal.

### Backend vs frontend variables

- `backend/.env` is read by the backend process at startup; a saved change needs
  a backend restart.
- `frontend/.env.local` holds server-only values (for example
  `BACKEND_ORIGIN`) and build-time `NEXT_PUBLIC_*` values. Next.js inlines
  `NEXT_PUBLIC_*` at build time: **editing the file and restarting the server is
  not enough** for those. The portal tells the two cases apart
  (`needs_frontend_restart` vs `needs_frontend_rebuild`) and never claims a
  rebuild happened when only a restart ran.
- Changing `APP_ENV`, `DEPLOYMENT_MODE`, `DATABASE_URL`, `REDIS_URL` or
  `REVORA_LOCAL_DATA_DIR` is flagged as a manual restart: it moves where Revora
  stores data, so the launcher does not apply it silently.

## Restart and rebuild

The backend cannot restart itself. When Revora runs under `run.ps1` / `run.sh`
the launcher writes `.runtime/manager.json` and watches
`.runtime/restart.request.json`; the Admin Portal gets `available: true` only
while that descriptor exists.

Clicking **Restart Revora**:

1. the API writes `restart.request.json` and answers `202` (a second click while
   one is open gets `409`);
2. the launcher stops the services it owns, starts the backend, waits for
   `/readyz` (falling back to `/livez`), then the frontend;
3. only after both answer does it write `state: "completed"` and delete
   `pending-restart.json`;
4. the browser polls `GET /api/v1/admin/system/restart`, tolerating the window
   where the backend is down, and reports the launcher's actual outcome.

If the new configuration fails to start, the launcher restores the newest backup
for each changed file, starts again, and reports `rolled_back`. If that also
fails it reports `failed` and stops, so the log and the broken value are visible.
A start that only half-succeeded is never reported as success.

**Rebuild vs restart.** `run.ps1` / `run.sh` start Next.js in development mode,
where a restart re-reads `NEXT_PUBLIC_*`. A production build is not managed by
this launcher: after changing a `NEXT_PUBLIC_*` value in a production deployment
run `npm run build` and start the server again. The UI repeats this requirement.

### Docker Compose

Compose reads the **root** `.env` (not `backend/.env`), and the frontend is a
prebuilt image. In a container the environment page is read-only: it explains
that the values come from Compose and that applying them requires, from the repo
root:

```bash
docker compose up -d --build
```

The in-app restart button is disabled with that reason. It never pretends to
control containers it does not own.

## Operator recovery CLI

`cd backend` and use the existing commands:

| Situation | Command |
|---|---|
| Stale setup marker, no administrator (setup reopens automatically) | Use the `/setup` form; it repairs the marker. Terminal fallback: `python scripts/admin_cli.py create` |
| Administrator exists but setup is not marked complete | nothing to do — `complete` is derived from the administrator row |
| Lost administrator password | `python scripts/admin_cli.py set-password <username>`, or mint a browser code with `python scripts/admin_cli.py recovery-token <username>` and submit it at `/recover` |
| Inspect internal keys (values not printed) | `python scripts/env_manager.py show` |
| Recover a missing key on an existing install (terminal only) | `python scripts/bootstrap_env.py --repair` or `python scripts/env_manager.py doctor` |
| List automatic backups | `python scripts/env_manager.py backups --target backend` |
| Roll a file back | `python scripts/env_manager.py restore --target backend --yes` |
| Rotate a signing key | `python scripts/env_manager.py rotate-key --key JWT_SECRET_KEY --yes` |

`--repair` never generates an `ENCRYPTION_KEY` over existing data. It asks for
the original, hidden, and proves it against the local SQLite workspace or the
configured PostgreSQL (read-only) before writing it. If it cannot prove the key
(for example, the database is unreachable) it stops instead of writing an
unverified value.

Restoring and rotating always back up the current file first, so the operation
can be reversed. `ENCRYPTION_KEY` rotation requires
`--allow-credential-loss`: every stored provider credential becomes unreadable.

## Windows, Linux, macOS

The same bootstrap and the same control files are used everywhere; only the
process supervision differs.

- Windows (`run.ps1`): services run in a Win32 Job Object, logs stream in the
  same console, Ctrl+C asks before stopping.
- Linux/macOS (`run.sh`): services run in their own process group (`setsid`, or
  bash job control on macOS), so one signal reaches npm/uvicorn and their
  children.
- Control directory: `<repo>/.runtime` unless `REVORA_CONTROL_DIR` is set. It is
  git-ignored.
- Fresh local setup prefers loopback: the browser is opened on
  `http://localhost:<port>` and the setup endpoints are reachable before
  authentication by design (they only exist while no administrator exists and
  are rate limited).

If the launcher is not running (a bare `uvicorn app.main:app`, a container, or a
custom supervisor), `managed_restart` is `false` and the UI says exactly that
instead of offering a button that cannot work.

## See also

- [Environment manager](environment-manager.md) — the editor contract, revisions,
  backups, template sync, and the restart protocol.
- [Administrator recovery](admin-recovery.md) — `/recover`, recovery codes, and
  the `admin_cli.py` matrix.
- [Environment variables](../reference/environment-variables.md) — the full key
  reference.
