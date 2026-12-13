# Revora Documentation

As-built documentation for Revora's architecture, features, providers, and
operations. The [root README](../README.md) is the entry point for install,
quick start, and the product overview.

Docs describe **what the code does**, not what a plan intended. If a page and
the source disagree, the code wins — fix the page. Every as-built page cites
the modules it describes.

For coding agents, start with the root [AGENTS.md](../AGENTS.md).

## Architecture

| Document | What it covers |
|---|---|
| [Overview](architecture/overview.md) | Module map, runtime topology, request flows, and boundaries. |
| [Review engine](architecture/review-engine.md) | The 9-stage pipeline, worker, SSE, verification, and publish. |
| [Context engine](architecture/context-engine.md) | Retrieval, ranking, compression, token budgets, and caching (as built). |
| [Storage and database](architecture/storage-and-database.md) | Local-first SQLite/JSON, PostgreSQL, transitions, backups, migrations. |
| [Providers and routing](architecture/providers-and-routing.md) | BYOK providers, key storage, routing modes, managed kLLM, custom endpoints. |
| [Auth and security](architecture/auth-and-security.md) | Sessions, ownership, middleware, SSRF, webhook and content guards. |
| [Unified deployment](architecture/unified-deployment.md) | Cloud, self-hosted, and developer-local modes; capability matrix. |
| [Unified repository sources](architecture/unified-repository-sources.md) | GitHub and local filesystem ownership, validation, and API behavior. |

The former pages `context-retrieval.md`, `ranking.md`, `token-budget.md`,
`compression.md`, `cache-strategy.md`, and `model-endpoints.md` are kept as
short redirects only; their content now lives in
[context-engine.md](architecture/context-engine.md) and
[providers-and-routing.md](architecture/providers-and-routing.md).

## Features

| Document | What it covers |
|---|---|
| [Review workspace](features/review-workspace.md) | Findings, feedback, story mode, test intelligence, review policy. |
| [Local Review](features/local-review.md) | Reviewing uncommitted changes in a local Git checkout with the same engine. |
| [Chat](features/chat.md) | Temporary vs persistent chat, limits, streaming, chat modes. |
| [Admin platform](features/admin-platform.md) | First-run administrator, environment editor, feature flags, chat modes, maintenance, announcements, oversight. |
| [kLLM Cloud in automatic Review routing](features/kllm-cloud-review-routing.md) | Behavior of the kLLM Cloud relay inside automatic Review routing. **Status: product decision pending.** |

## Providers

| Document | What it covers |
|---|---|
| [Groq provider](providers/groq-provider.md) | BYOK integration notes for Groq. |

Provider selection is deployment-neutral; see
[providers-and-routing.md](architecture/providers-and-routing.md) for the
catalogue and routing rules.

## Development and testing

| Document | What it covers |
|---|---|
| [Testing](development/testing.md) | Backend/frontend test commands, fixtures, CI, and test-writing rules. |
| [Backend reference](reference/backend.md) | API route map, auth/ownership, and the core data model. |
| [Frontend guide](../frontend/README.md) | Route groups, edge proxy, API transport, BFF, and streaming. |

## Operations

| Document | What it covers |
|---|---|
| [Environment configuration](operations/environment-configuration.md) | First-run setup, env files, secret handling, template sync, restart/rebuild, Docker limits, recovery CLI. |
| [Troubleshooting](operations/troubleshooting.md) | Health, storage gate, worker, SSE, providers, Compose, logs. |
| [Storage transition runbook](operations/storage-transition-runbook.md) | Moving between the local workspace and PostgreSQL safely, verifying the result, recovering from a stopped run. |
| [Review worker concurrency](operations/WORKER_CONCURRENCY.md) | Tuning worker concurrency locally and in Compose. |

## Historical plans

Design intent from an earlier point in time, kept for context. Do not treat
these as current behavior; cross-check everything against the source.

| Document | What it covers |
|---|---|
| [Archive index](archive/README.md) | Why these documents are archived and what replaced them. |
| [BYOK LLM Orchestrator plan](archive/byok-orchestrator-plan.md) | Original phased plan for the BYOK orchestrator (now implemented). |
| [Prompt Builder Engine plan](archive/prompt-builder-engine-plan.md) | Original design for the prompt builder module (now evolved). |

## Security audit artifacts

`security-audit/` holds local-only audit run outputs and is intentionally not
tracked in Git. It is not part of the documentation set and may be stale.
