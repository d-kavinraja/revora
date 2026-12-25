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

### First-run administrator bootstrap

A fresh install has no administrator and no user registration requirement for
one. `backend/app/api/v1/endpoints/setup.py` exposes three unauthenticated routes
— `GET /api/v1/setup/status`, `POST /api/v1/setup/initialize`, and
`POST /api/v1/setup/recover` — and the first two are inert once setup is
complete:

- the state comes from the database (`setup.admin_bootstrap` marker in
  `platform_settings` and the `admin_users` rows), never from file existence;
- validation is server-side (`backend/app/services/setup.py`), including the
  bcrypt 72-byte limit, and the password is never echoed, logged or audited;
- the administrator, the marker, an admin session and an audit row commit in one
  transaction; a unique marker insert makes concurrent submits produce one
  account;
- the session is the existing opaque `revora_admin_session` cookie issued by the
  existing session service — there is no second auth pipeline and no public
  registration route;
- repeated or post-completion calls get `409`, and the endpoint is exempt from
  maintenance mode (`backend/app/middleware/maintenance.py`) because it is the
  only way to reach the console on a fresh install;
- if the marker exists but no administrator does, the status is `required`
  again and the setup form recovers the install (repairing the marker in the
  same transaction); the CLI (`python scripts/admin_cli.py create`) remains a
  fallback, not the only path.

### Administrator password recovery

There is no public reset link and no email delivery. An operator with shell
access mints a code with
`python scripts/admin_cli.py recovery-token <username>`
(`backend/app/services/admin_recovery.py`). Only the SHA-256 hash is stored, in
`platform_settings` under `admin.recovery`, with the admin id, username, and a
15-minute expiry; the raw code is printed once and never persisted or logged.

`POST /api/v1/setup/recover` is the only consumer. It locks the settings row,
deletes an expired code, compares the hash in constant time, validates the new
password **after** the code is proven (so one typo does not burn it), then in
one transaction replaces the password hash, clears failed-login counters and
lockout, revokes every admin session, deletes the code row, and writes
`admin.password_reset_recovery`. It issues no session cookie; the operator signs
in at `/admin/login`. Missing, expired, wrong, and already-used codes share one
generic failure message. The route is rate limited to five attempts per minute.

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
  time. Generate them per deployment; never commit them. On an existing install
  a missing key is recovered in a terminal, never generated silently:
  `ENCRYPTION_KEY` is proven against real ciphertext (local SQLite or read-only
  PostgreSQL) before it is written; `JWT_SECRET_KEY` and `SECRET_KEY` need an
  explicit, default-No replacement confirmation. `SECRET_KEY` currently has no
  runtime consumer and is reserved.
- `.env`, `.env.local`, `backend/.env`, and the local workspace are gitignored.
- Error sanitizers (`app/security/error_sanitizer.py`) redact provider key
  patterns and never echo a DSN.

### Environment files and the Admin Portal editor

`backend/app/core/env_files.py` is the only writer of the two environment files
outside the launcher bootstrap:

- reads reject symlinks, non-regular files, files over 256 KiB and non-UTF-8
  content, so a request cannot be redirected to another path;
- writes are temp-file + `fsync` + `os.replace` with mode `0600`, guarded by a
  content digest (`expected_revision`) so a concurrent edit is refused with
  `409`;
- a timestamped backup under `<local data dir>/backups/env/<target>/` precedes
  every write (retention 10), and the launcher restores it if a restart fails;
- only names in `backend/app/core/env_registry.py` are accepted; `SECRET_KEY`,
  `JWT_SECRET_KEY` and `ENCRYPTION_KEY` are refused as editable, unknown names
  and values containing line breaks are rejected, and custom variables are never
  rewritten;
- secrets are reported as `secret: true` with `value: null`; audits and
  exceptions carry key names only;
- `backend/scripts/env_manager.py` is the operator-only path for restores and key
  rotation, and it also backs up before writing.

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

- `content_guard.py` — redacts known key formats and sensitive content, and
  provides the narrow `detect_untrusted_instruction` rule set used to withhold
  PR approval when untrusted PR content contains high-confidence injection
  directives.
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
