# Admin platform

The admin console is a separate sign-in surface at `/admin`. It manages platform
state without changing the review engine. All routes are under
`/api/v1/admin/*` and require an admin session.

Source:

- `backend/app/api/v1/endpoints/admin/` (one module per area).
- `backend/app/services/admin_auth.py`, `admin_audit.py`.
- `backend/app/services/platform_settings.py`.
- `frontend/src/app/admin/`.

## Admin authentication

Admins are separate from users. `POST /api/v1/admin/auth/login` issues an admin
session; `/session` and `/logout` complete the lifecycle. Optional bootstrap is
controlled by `ADMIN_BOOTSTRAP_USERNAME` and
`ADMIN_BOOTSTRAP_PASSWORD`/`ADMIN_BOOTSTRAP_PASSWORD_HASH` (never overwrites an
existing admin).

A lost password is recovered with a terminal-issued, single-use code
(`python scripts/admin_cli.py recovery-token <username>`) submitted at
`/recover`; the 15-minute code is stored only as a SHA-256 hash and revokes every
admin session when used. The endpoint issues no cookie — sign in at
`/admin/login` afterwards. See
[administrator recovery](../operations/admin-recovery.md).

Admin actions are recorded in the audit log.

## First-run setup and environment editor

A fresh installation has no administrator. The browser is sent to `/setup` by
the edge proxy (`frontend/src/proxy.ts`) whenever
`GET /api/v1/setup/status` reports `required`, and the page creates the first
administrator with the existing hashing and session code
(`backend/app/services/setup.py`). On success the account, the completion marker
and the admin session commit in one transaction; the browser is signed in and
lands on **System → Environment**.

Once an administrator exists the setup endpoint answers `409` and never renders a
form. If the marker is present but no administrator row does (a stale marker),
the status is `required` again: the browser is redirected to `/setup` and the
successful submit repairs the marker. See
[first-run setup](../getting-started/first-run-setup.md) for the state table and
[administrator recovery](../operations/admin-recovery.md) for the recovery CLI
and the public `/recover` page.

**System → Environment** edits `backend/.env` and `frontend/.env.local`
through `backend/app/services/environment_config.py` and
`backend/app/core/env_registry.py`:

- one tab per file, search and group/state filters, per-variable description and
  state (required/optional, configured/empty, secret, server-only, custom,
  deprecated, advanced);
- internal keys are read-only; secrets are masked and can be replaced or cleared,
  never read back;
- the whole candidate file is validated before writing; a stale
  `expected_revision` is rejected; a timestamped backup is written and the file
  is replaced atomically;
- template sync adds only variables a newer release introduced, preserving every
  existing line;
- the page states exactly which runtime has to restart and whether a
  `NEXT_PUBLIC_*` change needs a rebuild, and survives a backend restart with its
  pending-restart marker.

**Restart Revora** is available only when the supported launcher supervises the
processes. The API queues a request and returns `202`; the launcher performs the
stop/start and writes the real outcome (`completed`, `rolled_back`, `failed`).
The backend never terminates itself, and an in-app restart never claims to
control Docker containers. The same page explains the Compose rebuild command
when it runs in a container.

## Feature flags

Canonical keys (`backend/app/models/platform.py`):

```text
api_keys_add
routing_mapping
review_initiation
reviews
usage
analytics
guide
chat
kllm_page
kllm_cloud_page
```

Rules:

- A missing row means **enabled** (default-tolerant).
- Flags apply immediately; no redeploy.
- Disabling a flag hides the UI surface and is enforced by the backend where the
  surface has server behavior. It never deletes stored data.
- `kllm_page` and `kllm_cloud_page` are UI gates only; backend access is gated by
  the provider flag and per-model approval.

API: `GET /api/v1/admin/features`, `PUT /api/v1/admin/features/{key}`.
Public state: `GET /api/v1/platform/features`.

`platform/features` also reports configuration-derived capabilities:
`local_repositories`, `local_workspace`, and `openai_compatible`.

## Chat modes

`GET/PUT /api/v1/admin/chat-modes` controls whether chat is enabled, disabled, or
read-only. The public state is exposed to the dashboard. The backend enforces the
mode, not just the UI.

## Maintenance

`GET/PUT /api/v1/admin/maintenance` toggles maintenance mode. While active:

- User-facing routes redirect to `/maintenance`.
- Admin routes and `/maintenance` stay reachable for recovery.
- The frontend edge proxy fails open on a flaky backend rather than trapping the
  whole site.

## Announcements

`/api/v1/admin/announcements` supports draft, published, and scheduled
announcements. Public read/dismiss/seen endpoints live under
`/api/v1/platform/announcements`.

## Providers, keys, models, and managed inference

| Area | Admin routes |
| --- | --- |
| Providers | `GET /admin/providers`, `PUT /admin/providers/{slug}` |
| Keys | `GET /admin/keys`, `POST /admin/keys/{id}/disable`, `POST /admin/keys/{id}/enable` |
| Model overrides | `GET/PUT /admin/models/overrides` |
| OpenAI-compatible endpoints | `GET /admin/custom-endpoints` |
| kLLM | `/admin/kllm` status, refresh, model load/unload, backends, autoload |
| kLLM Cloud | `/admin/kllm-cloud` status, refresh, warm probe, per-model approve/remove |

Provider enable/disable is a platform decision. It does not hardcode a provider
into the review pipeline and it does not make any provider mandatory.

## Oversight

- `GET /admin/overview`
- `GET /admin/users`, `/admin/users/{id}`, disable/enable
- `GET /admin/repositories`
- `GET /admin/reviews`
- `GET /admin/review-workspace`
- `GET /admin/installations`
- `GET /admin/audit`
- `GET/PUT /admin/usage-analytics`
- `GET /admin/platform` (maintenance, flagged features, blocked providers)

User disable/enable affects access; it does not delete data.

## Rules for agents

1. Add platform behavior to the existing admin module and service layer.
2. Keep feature flags default-tolerant; do not require a seed row to exist.
3. Do not let an admin action bypass owner scoping or the review engine.
4. Record new destructive or security-sensitive admin actions in the audit log.
5. Do not expose secrets (provider keys, relay URLs, local paths) in admin
   responses.
