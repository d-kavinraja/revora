---
id: api-and-health
title: API & Health Endpoints
slug: /api-and-health
description: The REST base path, cookie authentication, liveness and readiness probes, and the route groups.
section: Reference
order: 14
---

# API & Health Endpoints

Revora exposes one REST API. The browser normally reaches it through the
same-origin proxy, so application code calls `/api/v1/...` without a hostname.

## Base path and transport

| Environment | Browser calls | Server calls |
|---|---|---|
| Default (proxy mode) | `/api/v1` on the frontend origin | Next rewrites to `BACKEND_ORIGIN` |
| Direct mode (`NEXT_PUBLIC_USE_API_PROXY=false`) | `NEXT_PUBLIC_API_URL` | CORS is required |

`BACKEND_ORIGIN` is server-only and never appears in browser JavaScript. Keeping
the proxy on is what makes the HttpOnly session cookie work: the browser only
ever talks to one origin.

## Authentication

- End-user sessions are HttpOnly cookies issued by the backend through the BFF
  (`frontend/src/app/api/auth/*`). Tokens are never stored in browser storage.
- Administrator sessions use a separate `revora_admin_session` cookie issued by
  `/admin/login` and by first-run setup.
- GitHub OAuth starts at `/api/auth/start` on the frontend, mints a single-use
  login-CSRF state, and redirects to GitHub; the callback exchanges the code
  through the BFF.
- Webhooks are authenticated by HMAC signature, not by a session.

## Health probes

The launcher and any external supervisor use these unauthenticated endpoints:

```bash
curl http://localhost:8000/livez     # process alive
curl http://localhost:8000/readyz    # storage and schema ready
```

`GET /livez` returns `{"status":"ok"}` while the process is running.

`GET /readyz` checks, in order, and stops at the first failure:

1. the configured database is the one actually selected (no silent fallback);
2. it accepts a connection;
3. the schema matches this application version (or Alembic is at head);
4. representative application queries execute.

A ready instance answers `200` with `{"status":"ready","database":"connected",…}`.
A not-ready instance answers `503` with a stable reason code:

| Reason | Meaning |
|---|---|
| `configured_database_not_selected` | `DATABASE_URL` is set but the engine is not PostgreSQL |
| `database_unreachable` | The connection failed |
| `unknown` | The schema could not be inspected |
| `out_of_date` | Columns or tables the app reads are missing |
| `migrations_required` | PostgreSQL is behind the Alembic head |
| `essential_query_failed` | The schema exists but representative reads fail |

The body also carries `backend`, `schema`, and, where relevant, a bounded
`schema_detail`, `migration_revision`, or `failing_tables` list. Driver and host
details are never reflected.

## Interactive documentation

FastAPI's `/docs`, `/redoc`, and `/openapi.json` are enabled only when
`APP_ENV` is `development` or `testing`. A production deployment does not
publish the route map. The repository's
`docs/reference/backend.md` is the durable route reference.

## Route groups

| Prefix | Purpose |
|---|---|
| `/api/v1/setup` | First-run status, initialize, recover. Public and self-disabling |
| `/api/v1/auth` | OAuth start, login, registration, session, logout |
| `/api/v1/workspace` | Local workspace session |
| `/api/v1/repositories` | GitHub and local repository sources, changes, reviews |
| `/api/v1/reviews` | Review list/detail, cancel, stream, lifecycle actions, history, timeline |
| `/api/v1/dashboard` | Owner-scoped dashboard aggregates |
| `/api/v1/providers`, `/api-keys`, `/routing` | BYOK provider registry, keys, model routing |
| `/api/v1/chat`, `/persistent-chat` | Temporary and persistent chat |
| `/api/v1/kllm`, `/kllm-cloud` | Managed local inference and the optional relay |
| `/api/v1/analytics`, `/platform-analytics` | Usage and analytics read models |
| `/api/v1/verify` | Verification results and receipts |
| `/api/v1/admin` | Admin console: users, repositories, providers, environment, restart, flags, audit |
| `/api/v1/storage` | Storage status and manual transitions |
| `/api/v1/webhooks/github` | HMAC-verified GitHub webhook ingress |
| `/api/v1/platform-usage`, `/cost`, `/health` | Usage metering, cost, service health |

## Error shape

Errors are FastAPI's `{"detail": …}` object. Values you can rely on:

| Status | When |
|---|---|
| `400` | Malformed identifier or validation the service reports directly |
| `401` / `403` | Missing session, wrong owner, or a disabled feature flag |
| `404` | The row does not exist or is not visible to this owner |
| `409` | A lifecycle, revision, restart, or setup conflict |
| `422` | Pydantic validation, or environment problems with per-key `problems` |
| `503` | Maintenance mode, storage `MIGRATION_REQUIRED`, or not ready |

Errors pass through a sanitizer before they reach the browser: driver messages,
URLs with credentials, and key values are removed.

## Related reading

- [Review lifecycle](/docs/review-lifecycle)
- [Storage & migrations](/docs/storage-and-migrations)
- [Troubleshooting](/docs/troubleshooting)
