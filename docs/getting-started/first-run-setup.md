# First-run setup and administration bootstrap

A fresh installation has no account. Before an administrator exists the product
is unusable by design, so the first-run flow is the only way in.

Modules and files: `backend/app/services/setup.py`,
`backend/app/api/v1/endpoints/setup.py`, `backend/app/schemas/setup.py`,
`backend/app/services/admin_recovery.py`, `backend/scripts/admin_cli.py`,
`frontend/src/proxy.ts`, `frontend/src/app/setup/page.tsx`,
`frontend/src/app/recover/page.tsx`.

## The decision comes from the database

`get_setup_status()` never reads `.env` and never trusts the completion marker
alone:

| State | Condition | UI |
|---|---|---|
| `required` | no `admin_users` row exists (with or without the marker) | create-administrator form |
| `complete` | at least one `admin_users` row exists, even inactive | redirect to `/admin/login` |
| `unavailable` | the database could not be inspected | error state with retry; no form |

The completion marker is a `platform_settings` row with
`key = 'setup.admin_bootstrap'`, so no new table or migration was needed. It is
written in the same transaction as the account, and a stale marker with no
administrator is repaired inside that transaction instead of locking the
operator out forever.

## The browser gate

`frontend/src/proxy.ts` asks the backend for the setup state on navigation and
redirects every page route to `/setup` while setup is required. The exemptions
are `/setup`, `/maintenance`, and the transient `/waking-up` page.

The result is cached for five seconds per process, but a session cookie is never
treated as proof that an administrator still exists: a deleted account redirects
to `/setup` again, while a just-created administrator (whose cookie is set by
the setup response) is allowed through immediately.

## Creating the administrator

`POST /api/v1/setup/initialize` (rate limited to five attempts per minute,
always `Cache-Control: no-store`) accepts `username`, `password`, and
`confirmation`:

- Validation is server-side and never echoes the submitted value: username
  pattern and length, password length and the bcrypt 72-byte cap, confirmation
  match. Failures are plain `400` details, not a `422` payload that quotes the
  input.
- The account row, the marker, the session, and the audit entry commit together.
- The response is `201` with `username` and `expires_at`; the cookie is the same
  opaque, HttpOnly `revora_admin_session` the login form issues.
- The page confirms the session through the BFF (`adminApi.session()`) before
  navigating to `/admin/environment?welcome=1`. If the account was created but
  the session cannot be confirmed, it sends the operator to `/admin/login`
  instead of pretending the sign-in succeeded.
- No password or hash appears in a response model, a log line, or the audit
  entry.

Concurrency:

- **Fresh install** — the unique marker insert is the race barrier. Two
  concurrent submits produce one account and one `409` for the loser.
- **Stale marker present** — the marker row is locked (`SELECT ... FOR UPDATE`)
  and the loser re-checks for an administrator after acquiring the lock.

Once `complete`, the endpoint answers `409` and the form is never rendered
again. An existing administrator is never recreated, reset, or overwritten by
this flow.

## Recovering a lost password

There is no permanent public reset URL for end users. Administrators recover
through a code minted in the terminal:

```bash
cd backend
python scripts/admin_cli.py recovery-token <username>
```

`issue_recovery_token()` stores only the SHA-256 hash (in `platform_settings`
under `admin.recovery`) together with the admin id, username, and expiry. The
raw code is printed once and never persisted or logged.

`POST /api/v1/setup/recover` (public, five attempts per minute) accepts `token`,
`password`, and `confirmation` and consumes the code in one transaction:

1. load the settings row `FOR UPDATE`;
2. an expired row is deleted and the request fails with a generic message;
3. a mismatched hash fails (constant-time comparison);
4. a missing account deletes the code;
5. the password is validated **after** the code is proven, so one typo does not
   burn it;
6. the new hash is written, failed-login counters and lockout cleared, every
   existing admin session revoked, the code row deleted, and
   `admin.password_reset_recovery` audited.

The endpoint issues no session cookie: the operator signs in normally. A second
submission of the same code always fails.

## Alternative: bootstrap from the environment

`backend/.env` supports:

| Variable | Meaning |
|---|---|
| `ADMIN_BOOTSTRAP_USERNAME` | Username to create at startup |
| `ADMIN_BOOTSTRAP_PASSWORD` | Plaintext password (secret) |
| `ADMIN_BOOTSTRAP_PASSWORD_HASH` | Bcrypt hash instead of the plaintext (secret) |

`app/main.py` creates the account only when the username is set and no admin
with that name exists; it never overwrites one. If the username is set without a
password or hash, startup logs that it skipped the bootstrap. The in-app form is
preferred because it never puts a plaintext password in a file.

## Operator CLI

`backend/scripts/admin_cli.py` is the terminal surface:

| Command | Effect |
|---|---|
| `create` | Create an administrator |
| `set-password <username>` | Rotate a password and revoke sessions |
| `reset-password` | Interactive reset (prompts for the account) |
| `delete <username>` | Delete with typed confirmations |
| `recovery-token [username]` | Mint a one-time browser recovery code (shown once) |
| `deactivate <username>` / `activate <username>` | Disable or re-enable, revoke sessions, clear lockout on activate |
| `list` | List administrators |
| `cleanup` | Purge stale admin sessions |
| `maintenance off` | Leave maintenance mode |

Deleting every administrator reopens `/setup` on the next request; that is the
intended hand-over path.

## Related

- [Environment manager](../operations/environment-manager.md)
- [Admin platform](../features/admin-platform.md)
- [Auth and security](../architecture/auth-and-security.md)
- [Environment variables](../reference/environment-variables.md)
