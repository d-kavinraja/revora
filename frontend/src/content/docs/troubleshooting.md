---
id: troubleshooting
title: Troubleshooting & FAQ
slug: /troubleshooting
section: Reference
order: 15
description: Fix port conflicts, migration and storage errors, GitHub sign-in and visibility issues, and find service logs.
---

# Troubleshooting & FAQ

import Tabs from '@theme/Tabs';
import TabItem from '@theme/TabItem';

## Where are the logs?

- Launcher/terminal: live `[api]` and `[web]` lines.
- Files: `~/.revora/logs` (Windows: `%LOCALAPPDATA%\Revora\logs`) with
  `backend.out.log`, `backend.err.log`, `frontend.out.log`, `frontend.err.log`.
- API docs (development): http://localhost:8000/docs

Health probes:

```bash
curl http://localhost:8000/livez    # process alive
curl http://localhost:8000/readyz   # process + storage ready
```

## Ports 8000 / 3000 are busy

The launcher now clears them automatically before starting:

```text
[INFO] Port 8000 is already in use (PID ...); stopping existing service before restart...
```

If it still fails, a process may be outside your permissions. Inspect it:

<Tabs groupId="os">
<TabItem value="windows" label="Windows">

```powershell
netstat -ano | findstr :8000
Get-Process -Id <PID>
```

</TabItem>
<TabItem value="macos" label="macOS">

```bash
lsof -nP -iTCP:8000 -sTCP:LISTEN
```

</TabItem>
<TabItem value="linux" label="Linux">

```bash
ss -ltnp | grep :8000
```

</TabItem>
</Tabs>

## The launcher starts on empty data / asks for a PostgreSQL URL

That is the storage guard. If `storage_state.json` says PostgreSQL was used and
`DATABASE_URL` is now missing, Revora refuses to start until the previous data is
exported. Paste the previous URL at the prompt (input is hidden), or pass
`--storage-url-file PATH`. The export is read-only against the source database
and writes a backup first.

## Migration errors

```bash
cd backend
alembic upgrade head
```

- Check `DATABASE_URL` is reachable (or leave it empty for SQLite).
- An interrupted migration resumes from `migration_checkpoint.json`.
- Never edit an applied migration; add a new revision.

## GitHub sign-in fails

- Callback URL must be exactly `http://localhost:3000/auth/callback`.
- `GITHUB_CLIENT_ID` and `GITHUB_CLIENT_SECRET` in `backend/.env` must belong to
  the same OAuth App. The frontend does not need the client id; it derives the
  callback from its own origin.
- Check the backend log for the OAuth exchange error; retry from `/login`.

## “This section requires GitHub sign-in”

You are in the local workspace. Dashboard, local repositories, usage,
analytics, chat, guide and settings work locally; GitHub-only surfaces
(repositories, reviews, sync) need a GitHub session. Use the link in the guard
to sign in, or stay local.

## Repository shows Unknown visibility

Unknown is honest: nothing verified it. Revora resolves visibility from the
remote when possible:

- Public GitHub remote → **Public**.
- Private remote → **Private** (anonymous GitHub answers 404; the checkout
  proves the repository exists).
- Nothing verified → **Unknown**, retried after 10 minutes.

Press **Refresh** on the card to force a re-check. If the remote is not GitHub
(or there is none), Unknown is expected.

## Avatars show initials

Initials are the last fallback, shown only when every image candidate fails:
GitHub owner avatar, `github.com/<owner>.png`, then your profile image for your
own commits. A private or renamed remote can break the first two; signing in
with your GitHub account supplies the profile image.

## Frontend builds but pages 404/redirect

- `BACKEND_ORIGIN` is server-only: set it in `frontend/.env.local`.
- The edge proxy (`frontend/src/proxy.ts`) redirects unauthenticated dashboard
  routes to `/login`; that is expected.
- In Local Workspace mode, GitHub-only routes are refused by design.

## “Another next dev server is already running”

Next.js allows one dev server per project. Stop the previous one (the launcher
clears port 3000) or use the existing one.

## Where is my data?

`REVORA_LOCAL_DATA_DIR` (default `~/.revora/local-workspace`) holds the SQLite
database, JSON documents, `storage_state.json` and `backups/`. With
`DATABASE_URL`, the same records live in PostgreSQL. Never commit the workspace.

## Resetting everything

```bash
# Stop Revora first (Ctrl+C, answer Y)
# Then, only if you accept losing local history:
rm -rf ~/.revora/local-workspace
```

On Windows the path is `C:\Users\<you>\.revora\local-workspace`. With PostgreSQL,
drop/recreate the database and run the migrations again.
