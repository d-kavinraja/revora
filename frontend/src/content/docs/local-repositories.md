---
id: local-repositories
title: Local Repositories Guide
slug: /local-repositories
section: Core Workflows
order: 5
description: Connect a read-only local checkout, inspect branches and commits, and run a local AI review with zero push.
---

# Local Repositories Guide

The local workspace reviews a Git checkout **on the machine running the
backend** without a GitHub App, without pushing anything, and optionally without
any sign-in.

## Enable it

Local filesystem sources are disabled by default. In `backend/.env`:

```ini
ALLOW_LOCAL_REPOSITORIES=true
# Comma-separated roots you own. Absolute paths plus ~ / $HOME /
# %USERPROFILE% shorthand are accepted and expanded on the backend host:
LOCAL_REPO_ROOTS=~/src,D:\work
# Optional zero-sign-in workspace (self-hosted only):
LOCAL_NO_AUTH_MODE=true
```

Restart the launcher. Cloud deployments refuse local sources unconditionally.
The backend must run on the same host as the checkout: a remote backend cannot
see your filesystem.

Safety limits (defaults shown):

| Variable | Default | Meaning |
|---|---|---|
| `LOCAL_REPO_MAX_FILES` | 20000 | Indexed file cap |
| `LOCAL_REPO_MAX_BYTES` | 262144000 | Indexed byte cap |
| `LOCAL_REPO_MAX_PATH_DEPTH` | 32 | Path depth cap |
| `LOCAL_REPO_ALLOW_UNC` | false | Allow UNC paths |
| `LOCAL_REPO_FOLLOW_SYMLINKS` | false | Follow symlinks |

Every registered path must resolve inside an allowed root. Paths are encrypted at
rest and never returned to the browser.

## Connect a checkout

1. Open **http://localhost:3000/local-repositories**.
2. Paste an absolute path (or click **Browse** and pick a folder inside an
   allowed root), optionally give it a label, and press **Connect**.
3. The card shows the checkout identity, branch, latest commit, working-tree
   status and indexed file count.

If the sign-in page offers **Use a local repository**, that starts the same
local session directly. The workspace is one deterministic identity per
install, not a guest account per visitor.

## Inspect commits and branches

Open a repository’s **Details** page:

- Header: owner/repo, visibility pill, branch, remote, health.
- Commit history: paginated 50 at a time with author avatars, insertion and
  deletion counts and relative timestamps.
- Select a commit to open the inspector drawer: full hash (copyable), parents,
  message body and the structured diff.
- Working tree diff is available alongside committed history.

Everything here is read-only: Revora runs `git` inspection commands and never
commits, checks out or pushes.

## Run a local review

1. On the card press **Reviews** (or use the repository’s review page).
2. Choose the change set to review (working tree or a commit).
3. Revora feeds it into the same pipeline as a PR: indexing, retrieval, prompt,
   model call, verification.
4. Findings appear with their verification receipt. Nothing is published;
   there is no PR, no check run, and no outbound comment.

Local reviews use the same history, usage accounting and analytics as GitHub
reviews. They appear in the local dashboard, Usage and Analytics pages.

## Visibility and avatars

A local checkout has no visibility until its GitHub remote is verified.
Revora resolves it from the remote when possible:

- A GitHub remote is looked up through the GitHub API. Authenticated lookups use
  an installation token when one is eligible for the remote owner.
- Anonymous lookups can only see **public** repositories; a 404 for a remote
  that exists in your checkout means it is **not publicly visible**, so it is
  reported as **Private** rather than Unknown.
- An already-synced GitHub repository for the same owner/name is used as a
  fallback when a live lookup is unavailable.
- If nothing can be verified, the badge says **Unknown** with the reason.

A verified value is cached for 24 hours; unverified results are retried after
10 minutes. The card’s **Refresh** action re-verifies immediately.

Owner avatars resolve from the GitHub owner (or the signed-in profile image for
your own commits), with initials only when every image source fails.
