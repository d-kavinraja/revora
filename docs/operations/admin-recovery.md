# Administrator recovery runbook

What to do when nobody can sign in to `/admin/login`, or the account is locked,
disabled, or gone.

Modules and files: `backend/app/services/admin_recovery.py`,
`backend/app/services/setup.py`, `backend/app/api/v1/endpoints/setup.py`,
`backend/scripts/admin_cli.py`, `frontend/src/app/recover/page.tsx`,
`frontend/src/proxy.ts`.

## Decide which situation you are in

| Symptom | Cause | Action |
|---|---|---|
| Browser redirects to `/setup` and shows the form | No `admin_users` row | Create the administrator (form, or `admin_cli.py create`) |
| `/setup` says setup is complete and redirects to login | An administrator exists | Sign in, or recover the password below |
| Login says the account is locked | Too many failed attempts | Wait for the lockout, or `admin_cli.py activate <username>` |
| Login says the account is disabled | `is_active = false` | `admin_cli.py activate <username>` |
| Password unknown | — | Mint a recovery code |
| Every administrator was deleted | Reopen setup | Visit any page; the proxy sends you to `/setup` |
| Console returns 503 for data routes | Storage `MIGRATION_REQUIRED` | Finish the [storage transition](storage-transition-runbook.md) first |

## Recover a password

1. On the host that runs Revora, from `backend/`:

   ```bash
   python scripts/admin_cli.py recovery-token <username>
   ```

2. The terminal prints a code once. It expires in 15 minutes and replaces any
   previously issued code.
3. In the browser, open `/recover`, paste the code, and choose a new password.
4. The reset is atomic: password hash replaced, lockout cleared, every admin
   session revoked, the code deleted, and `admin.password_reset_recovery`
   audited. The page does not sign you in; use `/admin/login`.

The database stores only the SHA-256 hash of the code, so a leaked database does
not expose a usable reset link.

Failure modes are intentionally indistinguishable: missing, expired, wrong, and
already-used codes all return “The recovery code is invalid or has expired.”
A password that fails validation does not consume the code on the first attempt.

## Reset without a code

| Need | Command |
|---|---|
| Rotate a known account's password | `python scripts/admin_cli.py set-password <username>` |
| Interactive reset | `python scripts/admin_cli.py reset-password` |
| Re-enable and clear lockout | `python scripts/admin_cli.py activate <username>` |
| Disable immediately | `python scripts/admin_cli.py deactivate <username>` |
| Create a second administrator | `python scripts/admin_cli.py create` |
| Leave maintenance mode | `python scripts/admin_cli.py maintenance off` |
| Purge stale sessions | `python scripts/admin_cli.py cleanup` |

All commands run against the same database the backend uses. Run them from
`backend/` with the backend's virtual environment so `DATABASE_URL` and
`REVORA_LOCAL_DATA_DIR` resolve the same way.

## If the CLI cannot reach the database

The CLI reports the failure instead of guessing. Check, in order:

1. `DATABASE_URL` in `backend/.env` (empty means the local workspace).
2. The local workspace path `REVORA_LOCAL_DATA_DIR` exists and is readable.
3. `/readyz` on the running backend, or
   `python -m app.storage.cli status` for the detected mode.
4. If storage is in `migration_required`, complete or roll back the transition
   first — the app deliberately refuses data access until then.

`ENCRYPTION_KEY` does not gate administrator login, so a missing or wrong
encryption key does not require recovery to sign in; it does break stored
provider credentials. Use `python scripts/env_manager.py doctor` for that case.

## After recovery

- Confirm `/api/v1/setup/status` reports `complete`.
- Confirm the audit log shows the recovery entry and the session revocations.
- If the account was disabled deliberately, re-enable it only after checking why.

## Related

- [First-run setup](../getting-started/first-run-setup.md)
- [Environment manager](environment-manager.md)
- [Storage transition runbook](storage-transition-runbook.md)
- [Troubleshooting](troubleshooting.md)
