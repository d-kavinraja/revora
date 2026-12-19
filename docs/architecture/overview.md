# Architecture overview

Revora is one application with one backend, one frontend, one database schema,
and one review engine. Cloud, self-hosted, and developer-local deployments run
the same code; they differ in configuration and in what the host can reach. There
is no desktop shell, no Python sidecar, and no second review pipeline.

This page is the module map and the request flows. Deeper contracts live in:

- [review-engine.md](review-engine.md) — the review pipeline, queue, SSE, publish.
- [context-engine.md](context-engine.md) — retrieval, ranking, compression, budgets.
- [storage-and-database.md](storage-and-database.md) — local-first SQLite/JSON and PostgreSQL.
- [providers-and-routing.md](providers-and-routing.md) — BYOK providers and model routing.
- [auth-and-security.md](auth-and-security.md) — sessions, ownership, middleware, SSRF.
- [unified-deployment.md](unified-deployment.md) — deployment modes and capability gates.

## Runtime topology

```text
GitHub App webhook ─┐
Manual / Local run ─┼─> FastAPI (backend/app)
Chat request ───────┘        │
                             ├─> review queue (SQL-backed) ─> review worker
                             │        │
                             │        ├─> clone / local change set
                             │        ├─> indexing + intelligence
                             │        ├─> retrieval / ranking / compression / budget
                             │        ├─> prompt builder
                             │        ├─> provider (BYOK / kLLM / kLLM Cloud)
                             │        ├─> verification
                             │        └─> GitHub publish + SSE progress
                             │
                             ├─> storage coordinator (JSON/SQLite or PostgreSQL)
                             └─> Next.js UI/BFF (same-origin /api/v1)
```

The browser never talks to provider APIs and never sees a provider key. The
frontend calls the backend either directly in local development or through the
Next.js BFF/proxy in production.

## Backend module map

| Path | Responsibility | Entry points |
| --- | --- | --- |
| `backend/app/main.py` | FastAPI app, lifespan, middleware, recovery, background loops | `lifespan`, `create_app` |
| `backend/app/api/v1/` | REST surface and route grouping | `router.py`, `endpoints/` |
| `backend/app/pipeline/` | Review orchestration and stage sequencing | `orchestrator.py` (`_stage_*`) |
| `backend/app/queue/` | Review and operation jobs, claiming, recovery | `worker.py`, `operation_worker.py` |
| `backend/app/indexing/` | Code graphs and repository index | `indexer.py`, `models.py` |
| `backend/app/intelligence/` | Language/framework/architecture/security detectors | `engine.py`, `*_detector.py` |
| `backend/app/retrieval/` | Retrievers, ranking, compression, token budgets | `engine.py`, `models.py`, `ranking/`, `compression/` |
| `backend/app/prompt_engine/` | Prompt sections, templates, validation, versioning | `builder.py`, `section_builders.py` |
| `backend/app/orchestrator/` | Immutable execution context and LLM orchestration | execution context modules |
| `backend/app/verification/` | Finding verification and persistence | `engine.py` |
| `backend/app/github/`, `github_review/` | GitHub client, PR comments, check runs | `client.py`, review publishers |
| `backend/app/sse/` | Review progress events | `events.py`, `emitter.py` |
| `backend/app/storage/` | JSON/SQLite ⇄ PostgreSQL coordination, backups, CLI | `coordinator.py`, `storage_state.py`, `cli.py` |
| `backend/app/services/` | Provider registry, routing, keys, platform settings, kLLM, sync | `provider_registry.py`, `model_router.py`, ... |
| `backend/app/ai/` | LiteLLM wrapper, model registry/discovery | `llm.py`, `model_registry.py` |
| `backend/app/models/` | SQLAlchemy models | one module per domain |
| `backend/app/db/` | Async sessions, SQLite fallbacks, local seed | `session.py`, `local_seed.py` |
| `backend/app/core/` | Settings, auth, dependency helpers | `config.py`, `auth.py`, `deps.py` |
| `backend/app/middleware/` | Storage gate, maintenance, rate/size limits, correlation | `storage_gate.py`, `maintenance.py`, ... |
| `backend/app/security/` | URL/SSRF validation, prompt/content guards, sanitizers | `url_validator.py`, `prompt_guard.py`, ... |

## Frontend module map

| Path | Responsibility |
| --- | --- |
| `frontend/src/app/` | Next.js App Router: `(home)`, `(auth)`, `(dashboard)`, `admin`, `setup`, `recover`, `docs`, `auth/callback`, `maintenance`, `waking-up` |
| `frontend/src/components/` | Admin, auth, chat, docs, layout, onboarding, shared, UI |
| `frontend/src/content/docs/` | Source Markdown for the in-app `/docs` pages (frontmatter drives section and order) |
| `frontend/scripts/build-docs-content.mjs` | Generates `src/lib/docs-content.ts`; runs on `predev`/`prebuild`, checked by `npm run docs:check` |
| `frontend/src/lib/` | API transport, SSE, state, formatting, generated docs registry, tests (`*.test.mjs`) |
| `frontend/src/proxy.ts` | Edge proxy: signed-in route guard, maintenance redirect, safe redirects |
| `frontend/src/app/api/auth/*` | BFF handlers for GitHub OAuth exchange, local session, logout, me |
| `frontend/next.config.ts` | Same-origin `/api/v1` rewrite (default; disable with `NEXT_PUBLIC_USE_API_PROXY=false`) |

See [frontend/README.md](../../frontend/README.md) for the expanded frontend
guide.

## Request flows

### Pull request review

1. GitHub posts to `POST /api/v1/webhooks/github`; the backend verifies the HMAC
   signature and enqueues a review job.
2. The worker claims the job and runs the nine pipeline stages.
3. Context is retrieved, ranked, compressed, and budgeted; the prompt is built
   and sent to the resolved provider/model.
4. Findings are verified against the code, then the summary comment and PR
   review are created or updated in place.
5. Stage events stream to the UI over SSE; the execution is snapshotted.

### Manual review

The authenticated user starts a review from a repository page. It uses the same
queue and pipeline; only the trigger differs.

### Local Review

A registered local checkout provides a change set instead of a PR diff. The same
engine runs with clone, check-run, and publish steps skipped; findings stay in
Revora. See [local-review.md](../features/local-review.md).

### Chat

Temporary chat is in-memory only. Persistent chat stores owner-scoped
conversations in the active storage backend. Both use the provider/router
contract and stream responses. See [chat.md](../features/chat.md).

### Storage transition

On startup the storage coordinator decides whether JSON/SQLite or PostgreSQL is
authoritative. If a PostgreSQL URL was removed while data is still only there,
the app reports `migration_required` and data routes return `503`. See
[storage-and-database.md](storage-and-database.md).

## Boundaries

- **API layer** validates input, resolves the current user, and calls a service.
  Business rules belong in services, not route handlers.
- **Services** own provider/routing/key logic and platform settings.
- **Pipeline** owns review sequencing; do not duplicate it in a service or a
  route.
- **Storage** is behind the coordinator; do not write a second state file or
  bypass backups.
- **Frontend** never sees provider keys and never calls provider APIs directly.
