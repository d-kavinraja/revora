# Auth and security

Revora has three ways to become a user: GitHub OAuth, local registration/login,
and the zero-sign-in local workspace. All of them end in the same session model:
an HttpOnly cookie written by the backend.

This page is the implementation contract for auth, ownership, and the security
middleware. It is not a vulnerability-reporting guide; see
[SECURITY.md](../../SECURITY.md) for that.

## Authentication flows

### GitHub OAuth

1. The browser starts at the frontend `/auth/callback` flow; the BFF calls
   `GET /api/v1/auth/oauth/start`.
2. The backend mints a single-use login-CSRF state and returns the GitHub
   authorize URL.
3. GitHub redirects back to the frontend callback, which exchanges the code
   through the BFF.
4. The backend verifies the state, exchanges the code, upserts the user, and
   sets the session cookie.

Endpoints: `backend/app/api/v1/endpoints/auth.py` (`/login`, `/github`,
`/oauth/start`, `/me`, `/logout`, `/onboarding/complete`).

### Local registration / login

`POST /api/v1/auth/register` and `POST /api/v1/auth/login` use the same password
hashing and session cookie. They are intended for self-hosted deployments where
GitHub OAuth is not configured.

### Local workspace (zero sign-in)

When both `LOCAL_NO_AUTH_MODE` and `ALLOW_LOCAL_REPOSITORIES` are enabled,
`POST /api/v1/auth/local-session` mints a session for the local workspace user
without a GitHub OAuth App. The token carries the `local` scope, which may never
touch GitHub-backed routes. Cloud deployments refuse it regardless of the flags.

Source: `backend/app/services/local_workspace.py`,
`backend/app/api/v1/endpoints/auth.py`.

## Sessions

- Cookie name: `revora_auth_token` (`backend/app/core/auth.py`).
- The backend is the only writer; the frontend edge proxy only reads it.
- HttpOnly, SameSite, and Secure flags come from `session_cookie_kwargs()`.
- Token: HS256 JWT signed with `JWT_SECRET_KEY`; one-day expiry.
- Request resolution: `get_optional_session`, `get_current_user`,
  `get_current_session`, and the SSE-specific
  `get_current_user_for_stream` in `backend/app/core/deps.py`.
- Admin sessions are separate (`app/services/admin_auth.py`,
  `app/api/v1/endpoints/admin/auth.py`).

Do not move session tokens into `localStorage`, `sessionStorage`, or a
client-readable cookie.

## Ownership

- `Repository` is the source of truth for both GitHub and local sources.
- Access is granted when the user owns the repository directly (`owner_id`) or
  owns the GitHub installation that backs it. Local rows are always directly
  owned.
- Reviews, executions, findings, feedback, chat conversations, API keys, and
  usage rows are owner-scoped.
- GitHub-only routes reject `local_fs` rows; local routes reject non-owners.
- Duplicate local connections for the same owner and normalized path return
  `409 Conflict`.

Every new query must reuse the existing ownership predicates. Do not add a route
that trusts a path/ID without checking the owner.

## Middleware

`backend/app/middleware/`:

| Middleware | Purpose |
| --- | --- |
| `storage_gate.py` | Returns `503 MIGRATION_REQUIRED` on data routes while a storage transition is outstanding |
| `maintenance.py` | Maintenance mode; admin routes and `/maintenance` stay reachable |
| `rate_limit.py` | SlowAPI limiter (default 200/minute; auth-sensitive endpoints are tighter) |
| `size_limit.py` | Request-size caps |
| `correlation.py` | Correlation IDs for logs |
| `github_gate.py` | GitHub availability/deployment gating |

On the frontend, `frontend/src/proxy.ts` performs the edge auth guard,
maintenance redirect, and safe-redirect checks. It is a convenience, not the
authorization boundary; the backend enforces access on every request.

## Secrets and encryption

- Provider keys and local repository paths are encrypted at rest with
  `ENCRYPTION_KEY` (Fernet).
- Keys are decrypted only inside the backend request path and are never returned
  by an API, diagnostic, log, or frontend state.
- `SECRET_KEY`, `JWT_SECRET_KEY`, and `ENCRYPTION_KEY` are required at import
  time. Generate them per deployment; never commit them.
- `.env`, `.env.local`, `backend/.env`, and the local workspace are gitignored.
- Error sanitizers (`app/security/error_sanitizer.py`) redact provider key
  patterns and never echo a DSN.

## Webhooks and SSRF

- GitHub webhooks are HMAC-verified with `GITHUB_WEBHOOK_SECRET`; the secret is
  mandatory outside development.
- Model endpoints are validated by `app/security/url_validator.py`:
  credentials, fragments, non-HTTP(S) schemes, metadata/link-local addresses,
  and cloud private hosts are rejected. Cloud accepts public HTTPS only.
  Self-hosted/local may opt into private endpoints with
  `ALLOW_PRIVATE_MODEL_ENDPOINTS` or `MODEL_ENDPOINT_ALLOWLIST`.
- Redirects are bounded and disabled by default; discovery responses are
  size- and time-capped.
- DNS rebinding remains a residual risk; deployments should enforce egress
  firewall policy that blocks metadata and internal ranges.

## Content and prompt guards

`backend/app/security/` also provides:

- `content_guard.py` — redacts known key formats and sensitive content.
- `prompt_guard.py` — prevents untrusted content from becoming instructions.
- `sanitizer.py` — general input/output sanitization.

Use these instead of ad-hoc regexes.

## Rules for agents

1. Reuse `core/deps.py` and the existing ownership predicates.
2. Never weaken the storage gate, SSRF checks, webhook verification, or cookie
   flags to make a local test pass.
3. Never log a provider key, a DSN, or a local repository path.
4. Add rate limits to new sensitive endpoints.
5. If you touch auth/session code, re-verify login → refresh → logout in the
   running app.
