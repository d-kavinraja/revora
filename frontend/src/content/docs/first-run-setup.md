---
id: first-run-setup
title: First Run & Administrator Recovery
slug: /first-run-setup
description: Create the first administrator, understand the setup gate, and recover a locked-out admin with a terminal-issued code.
section: Getting Started
order: 4
---

# First Run & Administrator Recovery

Revora has no built-in account on a fresh install. The first thing a new
installation asks for is an **administrator**, and it asks from the product
itself — not from an `.env` file.

## Why setup appears before the product

Whether setup is needed is decided by the **control-plane database**, never by
the presence of a configuration file:

| State | Meaning | What the browser does |
|---|---|---|
| `required` | no `admin_users` row exists | shows the create-administrator form |
| `complete` | at least one administrator row exists (even inactive) | sends you to `/admin/login` |
| `unavailable` | the database could not be read | explains the failure; never guesses |

A stale completion marker without an administrator is still `required`: the
marker is repaired inside the successful setup transaction instead of locking
you out. A stale marker *with* an administrator is `complete`; setup never runs
again and never re-creates, resets, or overwrites that account.

Until an administrator exists, the edge proxy sends every page route to
`/setup`. `/setup`, `/maintenance`, and the transient `/waking-up` page stay
reachable.

## Create the administrator

Open **http://localhost:3000** on a fresh install and fill in username,
password, and confirmation.

- Validation is server-side: username pattern and length, password length and
  the bcrypt 72-byte cap, confirmation match.
- One account is created through the existing admin auth pipeline — there is no
  second login system.
- The account row, the `setup.admin_bootstrap` marker, the admin session, and an
  audit entry commit together.
- The response sets the same opaque, HttpOnly `revora_admin_session` cookie the
  login form uses. The page confirms that session through the same-origin BFF
  before navigating to `/admin/environment?welcome=1`.
- No password or hash is returned, logged, or audited.

Concurrent submits are safe: a fresh install serializes on the unique marker
row, so one account is created and the loser receives `409`. Once `complete`,
the endpoint answers `409` and the form is never rendered again.

## Sign in afterwards

Administrators sign in at **`/admin/login`** with that username and password.
This is separate from end-user sign-in: GitHub OAuth is how *users* reach the
dashboard, while the admin console has its own session cookie.

Local-first installations need no GitHub OAuth, GitHub App, AI provider key,
kLLM credential, PostgreSQL, or Redis to reach this point.

### Optional: bootstrap an administrator from the environment

`backend/.env` supports `ADMIN_BOOTSTRAP_USERNAME` plus
`ADMIN_BOOTSTRAP_PASSWORD` or `ADMIN_BOOTSTRAP_PASSWORD_HASH`. At startup the
backend creates that administrator only when no account with the username
exists; an existing account is never overwritten. This is useful for automated
deployments. The in-app setup form remains the recommended path because it never
puts a plaintext password in a file.

## Locked out? Use a recovery code

There is no permanent “forgot password” URL. Recovery is terminal-first: an
operator with shell access to the machine running Revora mints a short-lived
code.

```bash
cd backend
python scripts/admin_cli.py recovery-token <username>
```

The raw code is printed **once**, in that terminal. Only its SHA-256 hash is
stored (in `platform_settings` under `admin.recovery`), so a database leak does
not hand out a usable reset link.

Then open **`/recover`** in the browser:

1. Paste the code and choose a new password.
2. One transaction proves the code, replaces the password hash, clears the
   lockout counters, deletes the code row, revokes **every** existing admin
   session, and writes an audit entry.
3. You sign in normally at `/admin/login` — the recovery endpoint issues no
   session cookie of its own.

Properties to rely on:

- **15-minute lifetime**, enforced server-side.
- **Single use**: a second submission always fails.
- **Generic failure message** for missing, expired, mismatched, or already-used
  codes.
- **Failed password validation does not burn the code** on the first typo: the
  code is consumed only after it is proven and the new password is accepted.
- Rate limited to five attempts per minute.

## Other administrator CLI commands

Run these from `backend/` with the backend's virtual environment:

| Situation | Command |
|---|---|
| Create an administrator from the terminal | `python scripts/admin_cli.py create` |
| Rotate a password and revoke sessions | `python scripts/admin_cli.py set-password <username>` |
| Reset a password interactively | `python scripts/admin_cli.py reset-password` |
| Re-enable an administrator and clear a lockout | `python scripts/admin_cli.py activate <username>` |
| Disable an administrator and revoke sessions | `python scripts/admin_cli.py deactivate <username>` |
| Remove an administrator (typed confirmation) | `python scripts/admin_cli.py delete <username>` |
| List administrators | `python scripts/admin_cli.py list` |
| Purge stale admin sessions | `python scripts/admin_cli.py cleanup` |
| Leave maintenance mode | `python scripts/admin_cli.py maintenance off` |

If every administrator is removed, the next request reopens `/setup` — that is
the intended way to hand an installation to a new operator.

## Related reading

- [Admin Portal](/docs/admin-portal) — what the console can do after setup.
- [Environment variables](/docs/environment-variables) — bootstrap and security keys.
- [Troubleshooting](/docs/troubleshooting) — setup states that look wrong.
