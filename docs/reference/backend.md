# Backend reference

This is a curated map of the API surface and the core data model. It is not a
replacement for the generated OpenAPI schema: in development, run the backend
and open `http://localhost:8000/docs` (or `/openapi.json`). In production the
docs routes are disabled (`backend/app/main.py`).

## API route map

All routes are mounted under `/api/v1` by `backend/app/api/v1/router.py`.

| Prefix | Area | Source |
| --- | --- | --- |
| `/webhooks` | GitHub webhooks (HMAC-verified) | `endpoints/webhooks.py` |
| `/auth` | Login, register, local session, OAuth, me, logout, onboarding | `endpoints/auth.py` |
| `/workspace` | Workspace state | `endpoints/workspace.py` |
| `/repositories` | GitHub + local repository CRUD, sync, review policy | `endpoints/repositories.py` |
| `/repositories/local/...`, `/reviews/...` | Local Review routes (full paths) | `endpoints/local_reviews.py` |
| `/reviews` | Review CRUD | `endpoints/reviews.py` |
| `/reviews/stream` | SSE progress | `endpoints/review_stream.py` (registered before `/reviews/{id}`) |
| `/reviews` (lifecycle) | Rerun, retry, restart, history, timeline (cancel is `POST /reviews/{id}/cancel`) | `endpoints/review_lifecycle.py`, `endpoints/reviews.py` |
| `/reviews/...` | Findings, feedback, story, test intelligence | `endpoints/review_workspace.py` |
| `/dashboard` | Dashboard aggregates | `endpoints/dashboard.py` |
| `/api-keys` | BYOK key CRUD, health, probe | `endpoints/api_keys.py` |
| `/providers` | Provider registry for users | `endpoints/providers.py` |
| `/routing` | Routes, recommendations, preferences | `endpoints/routing.py` |
| `/platform` | Public flags, announcements, chat modes, status | `endpoints/platform.py` |
| `/storage` | Storage status and migrations | `endpoints/storage.py` |
| `/health` | Provider health, failovers, circuit breakers | `endpoints/health.py` |
| `/chat` | Temporary chat catalog + completions | `endpoints/chat.py` |
| `/persistent-chat` | Conversations, messages, edit, regenerate | `endpoints/persistent_chat.py` |
| `/kllm` | kLLM user surface | `endpoints/kllm.py` |
| `/kllm-cloud` | kLLM Cloud user surface | `endpoints/kllm_cloud.py` |
| `/cost` | Cost summaries | `endpoints/cost.py` |
| `/verify` | Verification endpoints | `endpoints/verification.py` |
| `/analytics`, `/platform-analytics` | Usage/analytics dashboards | `endpoints/analytics_read.py`, `endpoints/analytics.py` |
| `/platform-usage` | Summary totals include all matching usage records, independent of record pagination | `endpoints/usage.py` |
| `/admin` | Admin console API (separate auth) | `endpoints/admin/` |
| `/admin/environment` | Environment file read/validated write, template sync (admin only) | `endpoints/admin/environment.py` |
| `/admin/system/restart` | Launcher-managed restart queue and outcome (admin only) | `endpoints/admin/system.py` |
| `/setup` | First-run state, first-administrator bootstrap, and terminal-code password recovery (unauthenticated; status/initialize are inert once complete, `recover` is not) | `endpoints/setup.py` |
| `/operations` | Operational actions | `endpoints/operations.py` |
| `/ui/settings` | UI settings | `endpoints/ui_settings.py` |

`/setup` details:

- `GET /api/v1/setup/status` — `required`, `complete`, or `unavailable`; never cacheable.
- `POST /api/v1/setup/initialize` — `201` with the admin session cookie; `409` once an
  administrator exists.
- `POST /api/v1/setup/recover` — consumes a terminal-issued recovery code and a new
  password; issues no cookie.

### Cost budgets

In **Settings → Usage**, choose **New budget**, select a daily or monthly UTC period and enter a positive USD limit. Leave the scope fields empty for all usage, enter exact provider and feature IDs, or choose one of your API keys. For example, a monthly limit of 25 with only the feature set to `code_review` covers that feature across providers, and one with only an API key chosen stops that key while your other keys go on. The feature IDs in use are `chat`, `persistent_chat` and `code_review`. The chart range does not change the budget period.

Under `/api/v1/platform-usage/budgets`, authenticated users can manage their own budgets.

- `GET` lists budgets including paused ones. The UI compares `spent_usd` with `limit_usd` and shows any overage.
- `POST` accepts `budget_type` (`daily` or `monthly`), `limit_usd` and optional `provider`, `feature` and `api_key_id`. Omit unused scopes. A key that is not the caller's gives 404, and one of another provider than `provider` gives 400.
- `PUT /{id}` changes the limit or toggles `is_active`. Create a new budget to change scope or period.
- `DELETE /{id}` removes the budget and returns 204. The UI asks for confirmation. Deleting an API key also deletes its budgets.

Active budgets are enforced in `app/ai/llm.py`, which every provider call goes through:

- Before a call, `CostEstimator.check_budget` looks for a matching budget with `spent_usd >= limit_usd`. Budgets of one API key are looked up once the key that will serve the call is known, also when the caller named none. If there is one the provider is not contacted and `BudgetExceededError` (`reason_code` `budget_exceeded`) is raised. Chat returns it as HTTP 402, or as an SSE `error` event when streaming. A review fails without a retry or a fallback provider.
- After a call, `CostEstimator.record_spend` adds the estimated cost to every matching budget. This does not depend on the usage analytics settings.
- An unscoped budget covers every provider, so once it is spent it also stops providers without a token cost, such as Ollama and local kLLM.

The limit is not a hard cap. Calls already in flight when a budget runs out still finish and are charged, costs are estimates from the provider rate table, and failed calls are not charged. A new budget starts at zero and does not count earlier usage in the period.

## Health and readiness

Health endpoints outside the API prefix:

- `GET /api/v1/health` — static process health.
- `GET /readyz` — readiness used by orchestrators/Compose.
- Liveness/readiness are exempt from the storage gate.

## Auth and ownership

- User sessions resolve through `app/core/deps.py`
  (`get_current_user`, `get_current_session`, `get_current_user_for_stream`).
- Owner checks use the repository ownership predicates: direct `owner_id` or the
  GitHub installation owner. Local rows are directly owned.
- Admin routes use `app/core/deps_admin.py` and `app/services/admin_auth.py`.

See [auth-and-security.md](../architecture/auth-and-security.md).

## Core models

`backend/app/models/` contains one module per domain. The ones most changes
touch:

| Module | Models / purpose |
| --- | --- |
| `user.py` | User accounts and settings |
| `github.py` | GitHub installations, repositories, pull requests |
| `review.py` | Reviews and review history |
| `execution.py` | Review executions and immutable execution context |
| `verification.py` | Verification results and findings |
| `local_review.py` | Local Review snapshots |
| `local_storage.py` | Local storage documents/state helpers |
| `persistent_chat.py` | Conversations, messages, revisions |
| `provider.py` | Provider registry |
| `api_key.py` | Encrypted provider keys and health |
| `discovered_model.py` | Discovered models and overrides |
| `platform.py` | Feature flags, chat modes, maintenance, announcements |
| `admin.py`, `audit.py` | Admin users and audit log |
| `token_usage.py` | Token/cost accounting |
| `observability.py`, `timeline.py` | Execution telemetry/timeline |
| `sync_run.py` | Repository sync runs |
| `webhook_delivery.py` | Webhook delivery tracking |
| `workspace.py`, `organization.py`, `team.py` | Workspace/team scaffolding |

## Data rules

- `Repository` is the single source of truth for GitHub and local sources;
  `source_kind` is `github` or `local_fs`.
- `Review` may have a nullable `pr_id`; `source` is `github` or `local`.
- `ReviewExecution` records the immutable provider/model/key-source context and
  timeline.
- `local_review_snapshots` stores the collected diff and digest per execution
  (`execution_id` unique).
- Owner-scoped rows must be queried through the owner predicates; never trust an
  ID alone.
- `CostEstimator.create_budget` sets `CostBudget.reset_at` to the start of the
  current UTC day or month. Budget checks and `record_spend` use this marker
  to detect a new period. If a period changes between checking and recording,
  the new period starts with the amount just recorded. On the first check of
  an older budget with no marker, both checks retain its accumulated spend
  and set the marker to the current period start.
- Schema changes require an Alembic revision under
  `backend/alembic/versions/`.

See [storage-and-database.md](../architecture/storage-and-database.md) and
[review-engine.md](../architecture/review-engine.md).

## Storage and migration behavior

- `GET /api/v1/storage/status`
- `POST /api/v1/storage/migrate-from-postgres`
- `POST /api/v1/storage/migrate-to-postgres`

While a migration is outstanding, data routes return `503
MIGRATION_REQUIRED`; health and storage routes stay reachable.
