---
id: github-app-setup
title: GitHub App & Sign-In Setup
slug: /github-app-setup
section: Core Workflows
order: 6
description: Create and install Revora-PR, configure GitHub OAuth, and enable automated pull-request reviews.
---

# GitHub App & Sign-In Setup

GitHub mode adds cloud repositories, PR reviews and sync. It needs two GitHub
objects: an **OAuth App** (for sign-in) and a **GitHub App** named
`Revora-PR` (for repository access and webhooks).

## 1. Create the OAuth App

GitHub → **Settings → Developer settings → OAuth Apps → New OAuth App**.

- **Homepage URL:** `http://localhost:3000`
- **Authorization callback URL:** `http://localhost:3000/auth/callback`

Put the credentials in `backend/.env`:

```ini
GITHUB_CLIENT_ID=...
GITHUB_CLIENT_SECRET=...
```

The frontend derives the callback from its own origin
(`<origin>/auth/callback`); it does not need the client id in
`frontend/.env.local`.

The sign-in flow uses single-use login-CSRF state relayed through the
same-origin BFF (`/api/auth/*`), returning an HttpOnly cookie session. Tokens are
never stored in browser storage.

## 2. Create the GitHub App

GitHub → **Settings → Developer settings → GitHub Apps → New GitHub App**.

Required repository permissions (the backend refuses an installation without
them):

| Permission | Access | Why |
|---|---|---|
| Contents | Read-only | Clone and index the repository |
| Pull requests | Read & write | Post reviews and comments |
| Checks | Read & write | Create and update check runs |

Subscribe to these events:

- **Pull request**
- **Installation**
- **Installation repositories**

Webhook URL: a publicly reachable address, for example

```text
https://<your-host-or-tunnel>/api/v1/webhooks/github
```

For a local trial, expose the backend (port 8000) with a tunnel such as ngrok.
The webhook secret is mandatory outside development.

```ini
GITHUB_APP_ID=...
GITHUB_APP_PRIVATE_KEY="-----BEGIN RSA PRIVATE KEY-----\n...\n-----END RSA PRIVATE KEY-----"
GITHUB_WEBHOOK_SECRET=...
```

## 3. Install the app

Install `Revora-PR` on the repositories you want reviewed (or press
**Install GitHub App** in the app header). Then sign in at `/login` with the
account that installed it.

## 4. Review a pull request

Open a PR in an installed repository. The webhook is HMAC-verified, a review job
is queued, and progress streams to the dashboard over SSE. Revora creates one
summary comment per PR and **edits** it on reruns instead of duplicating it;
inline findings arrive as PR review comments pinned to the reviewed commit with
an `APPROVE`, `REQUEST_CHANGES` or `COMMENT` event. `APPROVE` is only issued for
a valid, complete review with no findings and no untrusted instruction-like PR
content; withheld or incomplete reviews are reported as such. A finding already
reported on the PR is not posted again on a later run.

## 5. Configure the review

Per repository (**Settings → Review policy** and the repository config), choose
the persona, strictness, specialist agents, skills, categories, ignore patterns
and custom instructions. A model must be mapped to the repository (or routed
through your preferences) before a review can run.

## Useful GitHub endpoints in the app

| Surface | Purpose |
|---|---|
| `/repositories` | Synced repositories and their configuration |
| `/reviews` | Review history, rerun/retry/cancel |
| `/settings/routing` | Model routing per repository/feature |
| `/settings/providers` | Provider registry (BYOK and managed) |
| `/admin/installations` | Installation health (admins) |

## Common errors

- **“installation suspended/inaccessible”** — re-check the app installation on
  GitHub, then resync.
- **Webhook deliveries failing** — the URL must be public and the secret must
  match `GITHUB_WEBHOOK_SECRET`.
- **No repositories after install** — sign in with the account that installed
  the app, then trigger a sync.
- **Private repository shows Unknown** in a local checkout — see
  [Local repositories](/docs/local-repositories#visibility-and-avatars).
