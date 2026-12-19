# Testing

This is the contributor and agent guide for running Revora's checks. It mirrors
what CI runs; see `.github/workflows/` for the authoritative commands.

## Backend

Requirements: Python 3.11+ (CI uses 3.11), with `backend/requirements.txt` and
`backend/requirements-dev.txt` installed.

```bash
cd backend
pytest
```

- `pyproject.toml` sets `--asyncio-mode=auto`, `testpaths = ["tests"]`, and
  `minversion = "9.1"`.
- The suite uses an **in-memory SQLite** database (`backend/tests/conftest.py`).
  The app's own background sessions use the `DATABASE_URL` set by CI
  (`sqlite+aiosqlite:///./ci-test.db`) so both see the same schema.
- SQLite compatibility shims are installed in `backend/app/db/session.py`
  (`PG_UUID`, `PG_JSONB`, WAL, `now()`). Tests must keep working on SQLite.
- Tests never call a real provider. LLM calls are mocked; `KLLM_CLOUD_BASE_URL`
  may be a reserved `.invalid` host.
- Settings require `SECRET_KEY`, `JWT_SECRET_KEY`, and `ENCRYPTION_KEY` at
  import time. CI generates throwaway values; do not commit them. If a local
  `backend/.env` is missing a key, run `python scripts/bootstrap_env.py --repair`
  once in a terminal (or export the three values in the shell that runs pytest):
  the suite cannot import the app without them.
- `tests/test_bootstrap_env.py` exercises the real `backend/scripts/bootstrap_env.py`
  against a throwaway checkout, including the "existing install, key missing"
  recovery paths. It clears the three keys from the process environment first,
  because importing the app loads the developer's `backend/.env` (via a
  third-party `load_dotenv`) and would otherwise shadow the fixture files.
- The setup and environment suites never touch a developer's real files:
  `tests/test_setup.py` drives the API, and `tests/test_environment_config.py`
  builds a throwaway checkout (patched `REPO_ROOT`, backup directory, container
  detection and `REVORA_CONTROL_DIR`). `tests/test_env_manager.py` does the same
  for `backend/scripts/env_manager.py`. Keep it that way: a regression test must
  never rewrite `backend/.env`, `frontend/.env.local`, or `.runtime/`.
- The first-run create endpoint is rate limited; the setup fixture resets
  `app.middleware.rate_limit.limiter` between tests.

Run one file or one test:

```bash
pytest tests/test_auth_me.py -q
pytest tests/test_worker_concurrency.py::test_five_jobs_same_repo_run_in_parallel -q
```

Lint baseline:

```bash
cd backend
python scripts/check_ruff_baseline.py
```

The baseline tolerates only pre-existing findings; the pinned Ruff version is in
`backend/requirements-dev.txt`.

## Frontend

Requirements: Node.js 22.18+ (CI uses Node 24). The unit tests import TypeScript
modules directly using Node's native type stripping.

```bash
cd frontend
npm install
npx tsc --noEmit
npm run lint
npm test
npm run docs:check
npm run build
```

- `npm test` runs the colocated `src/lib/*.test.mjs` suite (32 files) with
  `node --test`. `setup.test.mjs` covers the first-run form validation and
  `env-config.test.mjs` covers the environment editor's change set (blank secret
  means "keep", clearing is explicit, locked keys are never sent).
- `docs-content.test.mjs` is the in-app documentation parity test. It checks
  that every `src/content/docs/*.md` page maps to exactly one generated registry
  entry, that sections and order match the frontmatter, that every
  `/docs/<slug>` link resolves, that archive material is not published, and
  that `docs-content.ts` is not hand-edited.
- The tests do not need a running backend; API/SSE behavior is tested through
  pure modules.
- `npm run build` is the production build check. Both `predev` and `prebuild`
  regenerate `src/lib/docs-content.ts` from `src/content/docs/`, so a page
  added during development is picked up automatically.
- `.env.local` is not needed for CI; `frontend-ci.yml` copies `.env.example`.

## What CI runs

| Workflow | Commands |
| --- | --- |
| `.github/workflows/backend-ci.yml` | Python 3.11, install requirements, generate throwaway secrets, prepare the SQLite schema, `pytest`, Ruff baseline |
| `.github/workflows/frontend-ci.yml` | Node 24, `npm ci`, `npm run lint`, `npx tsc --noEmit`, `npm test`, `npm run build` |
| `.github/workflows/secret-scan.yml` | Secret scanning |

## In-app documentation

`frontend/src/content/docs/*.md` is the source for the in-app `/docs` pages.
`frontend/src/lib/docs-content.ts` is **generated**; never edit it by hand.

```bash
cd frontend
npm run docs:build   # regenerate docs-content.ts from the markdown
npm run docs:check   # fail if docs-content.ts is stale (writes nothing)
```

The generator is `frontend/scripts/build-docs-content.mjs` (Node ESM, built-ins
only). Each page needs frontmatter with exactly one `id`, `title`, `slug`,
`description`, `section`, and `order`; `slug` must be `/<id>`. `order` is unique
across the whole set. The generator fails with the file name and field when a
page is malformed, a slug or order is duplicated, or a `/docs/<slug>` link does
not resolve. Output is deterministic: two runs produce byte-identical files.
Your editor and Git use different newline settings, so review the diff rather
than assuming "no change" means "no write".

The repository docs under `docs/` are separate: they are normal Markdown, are
not generated, and are linked from `docs/README.md`.

## Test-writing rules

1. Add a regression test for every behavior change.
2. Keep backend tests SQLite-compatible; do not require PostgreSQL-only SQL.
3. Mock providers; never spend a real key in a test.
4. Cover owner scoping and authorization for new routes.
5. Do not weaken the storage gate, SSRF checks, or cookie flags to make a test
   pass.
6. Frontend tests live beside the module and use `node --test`.

## Manual checks before a PR

- Backend: `pytest` green, Ruff baseline green.
- Frontend: `tsc`, `eslint`, `npm test`, and `next build` green.
- If you touched auth/session code: login → refresh → logout in the running app.
- If you touched Compose or env files: `docker compose config` with a root
  `.env` created from `compose.env.example`.
- Never commit `.env`, `.env.local`, keys, tokens, or the local workspace.
