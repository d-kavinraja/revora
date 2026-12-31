# AGENTS.md — Revora

Authoritative instructions for coding agents working in this repository.
Last verified against `main` at `abce194` (2026-12-10).

Read [README.md](README.md) for the product and [docs/README.md](docs/README.md)
for the documentation index. This file is the short contract; the docs explain
the details. If a doc and the code disagree, **the code wins** — fix the doc.

## What Revora is

Self-hosted, bring-your-own-key AI code review. Revora clones or opens a
repository, builds a whole-repo index, retrieves diff-relevant context, asks the
provider/model the user configured, verifies findings against the code, and
publishes PR comments. One backend, one frontend, one review engine.

Stack: FastAPI + SQLAlchemy async + Alembic (Python 3.11+), Next.js 16 App
Router + React 19 + TypeScript, LiteLLM for providers.

## Non-negotiable rules

1. **Reuse the existing engine.** Do not add a second review, retrieval,
   prompt, verification, queue, or provider pipeline. Extend the modules listed
   below.
2. **Provider neutrality.** Never hardcode a provider, model, or API key. Keys
   are entered in-app and stored encrypted; provider selection goes through the
   registry and model router. kLLM and kLLM Cloud are optional.
3. **Local-first storage.** Empty `DATABASE_URL` means embedded SQLite plus JSON
   under `REVORA_LOCAL_DATA_DIR`. Redis is optional. Production refuses the
   SQLite fallback, so do not remove that guard. Never assume PostgreSQL exists.
4. **Ownership and auth.** Repository, review, chat, and feedback rows are
   owner-scoped. Use `app/core/deps.py`, `app/core/auth.py`,
   `app/services/local_workspace.py`, and the existing middleware; do not add an
   ad-hoc permission check or bypass one.
5. **Schema changes need Alembic.** Add a revision under
   `backend/alembic/versions/`; never edit an applied migration. Keep SQLite and
   PostgreSQL compatibility (see `app/db/session.py`).
6. **Secrets never enter Git.** Do not commit `.env`, `.env.local`, keys,
   tokens, or generated local workspace data. Do not print secret values.
7. **Preserve user work.** Do not delete, move, or revert untracked files or
   uncommitted changes unless the user explicitly asks.

## Repository map

```text
backend/app/
  api/v1/            REST surface; router in api/v1/router.py
  pipeline/          review orchestration (the 9 _stage_* methods)
  retrieval/         retrievers, ranking, compression, token budgets
  indexing/          code graphs + repository index
  intelligence/      repo-intelligence detectors
  verification/      finding verification and persistence
  queue/             review + operation workers, job claiming
  sse/               review progress events
  storage/           local-first JSON/SQLite <-> PostgreSQL coordination
  services/          routing, provider registry, keys, platform settings, kLLM
  ai/                LiteLLM wrapper, model registry/discovery
  prompt_engine/     prompt builder, sections, validation, versioning
  models/            SQLAlchemy models
  db/                async session, SQLite fallbacks, local seed
  core/              settings, auth, dependency helpers
  middleware/        storage gate, maintenance, rate/size limits, correlation
  security/          URL validation, content/prompt guards, sanitizers
frontend/src/
  app/               route groups: (home) (auth) (dashboard) admin auth/callback
  components/        admin, auth, chat, layout, onboarding, ui, ...
  lib/               state, API transport, SSE, tests (*.test.mjs)
  proxy.ts           edge proxy: auth guard, maintenance, redirects
backend/tests/       pytest suite (in-memory SQLite, asyncio auto)
frontend/            Next.js app; see frontend/AGENTS.md
docs/                as-built documentation; see docs/README.md
```

## Where the review runs

`backend/app/pipeline/orchestrator.py` stages:
`_stage_clone → _stage_intelligence → _stage_indexing → _stage_knowledge →
_stage_retrieval → _stage_prompt → _stage_llm → _stage_verification →
_stage_publish`.

- Queue/worker: `app/queue/worker.py`. Concurrency is
  `REVIEW_WORKER_CONCURRENCY` (default 5, max 5).
- Progress: `app/sse/events.py` (`stage.start`, `stage.progress`,
  `stage.complete`, `stage.failed`, `stage.skipped`, log/metric).
- Local Review feeds a local change set into the same pipeline and skips clone,
  check-run, and publish steps.
- Verification and persistence: `app/verification/engine.py`.
- PR publishing/upsert: `app/github/` and `app/github_review/`.

## Storage and migrations

- Read `app/storage/coordinator.py`, `storage_state.py`,
  `local_workspace_store.py`, and `json_pg_migrate.py` before touching storage.
- `storage_state.json` records `json` or `postgres`; a missing previous
  PostgreSQL URL puts the app in `migration_required` and the middleware returns
  `503 MIGRATION_REQUIRED` on data routes.
- Backups are written before every transition. Do not bypass the coordinator or
  write a second state file.
- Tests use in-memory SQLite (`backend/tests/conftest.py`). Production requires
  PostgreSQL (`app/db/session.py`).

## Providers and routing

- Registry: `app/services/provider_registry.py`; seeded providers include
  OpenAI, Anthropic, Gemini, Groq, DeepSeek, OpenRouter, TrustedRouter, AI API,
  Cohere, Mistral, Ollama, Ollama Cloud, NVIDIA NIM, kLLM, and kLLM Cloud. Grok/xAI keys
  use the `grok` key provider and the `xai/` LiteLLM prefix.
- Keys: `app/api/v1/endpoints/api_keys.py`, `app/ai/llm.py`. Keys are encrypted
  and never returned.
- Routing: `app/services/model_router.py` and `app/api/v1/endpoints/routing.py`.
  Explicit repository mappings fail fast; do not introduce silent fallback.
- Managed kLLM/kLLM Cloud are server-owned and gated by flags plus admin
  approval. Their URLs/keys stay server-side.
- Custom OpenAI-compatible endpoints: `app/services/model_endpoints.py` and
  `app/security/url_validator.py`. Cloud rejects private/loopback hosts.

## Auth and security

- GitHub OAuth and local session: `app/core/auth.py`,
  `app/services/local_workspace.py`, `app/api/v1/endpoints/auth.py`.
- Session is an HttpOnly cookie issued through the BFF; do not move tokens into
  browser storage.
- Middleware: `app/middleware/` (storage gate, maintenance, rate limit, size
  limit, correlation).
- URL/SSRF policy, prompt/content guards: `app/security/`.
- Webhooks are HMAC-verified against `GITHUB_WEBHOOK_SECRET`.

## Frontend

- Next.js 16 App Router. Read `node_modules/next/dist/docs/` before using an API
  you think you know; conventions differ from older Next.js.
- `src/proxy.ts` is the edge proxy (auth guard, maintenance, safe redirects).
- Browser calls same-origin `/api/v1` by default; Next rewrites it to
  `BACKEND_ORIGIN`, which is server-only. Direct mode
  (`NEXT_PUBLIC_USE_API_PROXY=false`) is an explicit local-development opt-out.
- Tests live beside modules as `src/lib/*.test.mjs` and run with `npm test`
  (Node's test runner, Node 22.18+).
- Scoped agent note: [frontend/AGENTS.md](frontend/AGENTS.md).

## Commands

Backend (from `backend/`):

```bash
pytest
python scripts/check_ruff_baseline.py
```

Frontend (from `frontend/`):

```bash
npx tsc --noEmit
npm run lint
npm test
npm run build
```

Compose (from the repo root, after `cp compose.env.example .env`):

```bash
docker compose config
docker compose up --build
```

## Documentation rules

- `docs/README.md` is the index. As-built docs live under `architecture/`,
  `features/`, `operations/`, `development/`, and `reference/`; historical
  plans live under `archive/`.
- Document what the code does, not what a plan intended. Cite module/symbol
  names.
- Never describe a provider as mandatory. Never describe PostgreSQL or Redis as
  required for local-first mode.
- Keep `README.md` claims verifiable; update it when behavior changes.

## Do not

- Create a second agent-instruction file that duplicates this one.
- Add a provider key to `.env.example` as an active requirement.
- Assume `docker compose` reads `backend/.env` (it reads the root `.env`).
- "Fix" the storage gate, ownership checks, or SSRF policy by weakening them.
- Delete untracked user files or the local `docs/security-audit/` artifacts.
