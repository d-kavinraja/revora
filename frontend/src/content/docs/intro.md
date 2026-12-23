---
id: intro
title: Welcome to Revora
sidebar_label: Welcome
slug: /intro
section: Getting Started
order: 1
description: What Revora is, how local and GitHub modes differ, and how the review pipeline works.
---

# Welcome to Revora

**Revora is self-hosted, bring-your-own-key AI code review.** It indexes a whole
repository before commenting on a pull request, retrieves the context that
matters for a diff, asks the provider and model *you* configured, verifies every
finding against the code, and publishes the result.

You run the stack, you own the data, and every review executes under the
provider, model and API key you chose. There is no Revora-hosted quota and no
silent model switching.

## Two ways to give Revora a repository

| | Local Workspace | GitHub App |
|---|---|---|
| Source | A checkout on this host | A repository installed in `Revora-PR` |
| Sign-in | Optional (`LOCAL_NO_AUTH_MODE`) | GitHub OAuth |
| Writes | **None** — read-only, zero push | PR comments, reviews, check runs |
| Trigger | You start a review from the repository page | Webhook on a pull request |
| Storage | Local SQLite/JSON workspace | Same backend, your database |
| Best for | Trying Revora, private local code | Team pull-request reviews |

Both modes share one backend, one repository model, one review engine and the
same history. Local access is opt-in and confined to operator-owned roots.

## The review pipeline

A review runs through nine stages. Context stages degrade gracefully instead
of failing the whole run; verification never does - an incomplete verification
produces an incomplete review, not an approval:

1. **Clone / open the source** — GitHub clone, or the local checkout path.
2. **Repository intelligence** — language, framework, dependencies, tests,
   CI/CD, security, queues, complexity and more.
3. **Indexing** — 8 code graphs (import, call, module, file, API, config, DB,
   test).
4. **Knowledge base** — durable notes about the repository.
5. **Retrieval** — graph traversal → knowledge base → static analysis →
   diff-only fallback, then ranking and staged compression into a token budget.
6. **Prompt build** — review policy, persona, skills and retrieved context.
7. **LLM call** — one immutable provider/model/key context per run.
8. **Verification** — findings re-checked against the source, de-duplicated and
   ranked. A malformed or truncated model response marks the review incomplete
   (no approval); findings are only published when they can be grounded.
9. **Publish** — an upserted PR summary plus inline review comments (or the
   local review receipt).

The same stages back local reviews; publishing and check runs are skipped for a
local checkout because nothing leaves the machine.

## What you can do in the app

- Review pull requests and local change sets, with live progress over SSE.
- Chat with your models in temporary (never persisted) or persistent chats.
- Manage providers, API keys, models, routing and review policy.
- Use `kLLM` for local inference or `kLLM Cloud` as an optional managed relay.
- Administer users, repositories, reviews, feature flags and audit logs from
  `/admin`.

## Where to go next

- [5-minute quickstart](/docs/quickstart) — start the stack.
- [First run & recovery](/docs/first-run-setup) — create the administrator.
- [Admin Portal](/docs/admin-portal) — configuration, restart, recovery.
- [Storage & migrations](/docs/storage-and-migrations) — SQLite/JSON or PostgreSQL.
- [Local repositories](/docs/local-repositories) — zero-push review.
- [GitHub App setup](/docs/github-app-setup) — automated PR reviews.
- [How Revora verifies findings](/docs/verification-architecture) — the part
  that makes the review trustworthy.
