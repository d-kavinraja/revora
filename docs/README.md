# Revora Documentation

As-built documentation for Revora's architecture, features, providers, and
operations. The [root README](../README.md) is the entry point for install,
quick start, and the product overview.

Docs describe **what the code does**, not what a plan intended. If a page and
the source disagree, the code wins — fix the page. Every as-built page cites
the modules it describes.

For coding agents, start with the root [AGENTS.md](../AGENTS.md).

## Getting started

| Document | What it covers |
|---|---|
| [Installation](getting-started/installation.md) | Compose and launcher paths, requirements, the six launcher steps, health checks. |
| [First-run setup](getting-started/first-run-setup.md) | The database-driven setup gate, administrator creation, bootstrap variables, and password recovery. |

## Architecture

| Document | What it covers |
|---|---|
| [Overview](architecture/overview.md) | Module map, runtime topology, request flows, and boundaries. |
| [Review engine](architecture/review-engine.md) | The 9-stage pipeline, worker, SSE, verification, and publish. |
| [Context engine](architecture/context-engine.md) | Retrieval, ranking, compression, token budgets, and caching (as built). |
| [Storage and database](architecture/storage-and-database.md) | Local-first SQLite/JSON, PostgreSQL, transitions, schema sync, backups, migrations. |
| [Providers and routing](architecture/providers-and-routing.md) | BYOK providers, key storage, routing modes, managed kLLM, custom endpoints. |
| [Auth and security](architecture/auth-and-security.md) | Sessions, ownership, setup gate, admin recovery, middleware, SSRF, webhook and content guards. |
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
| [Review lifecycle](features/review-lifecycle.md) | One review row per PR, execution history, rerun/retry/restart/cancel, diff snapshots. |
| [Local Review](features/local-review.md) | Reviewing uncommitted changes in a local Git checkout with the same engine. |
| [Chat](features/chat.md) | Temporary vs persistent chat, limits, streaming, chat modes. |
| [Desktop app](features/desktop-app.md) | Revora Cloud website wrapper for Windows/macOS/Linux: identity, install, auth limits, CI builds. |
| [Admin platform](features/admin-platform.md) | First-run administrator, environment editor, feature flags, chat modes, maintenance, announcements, oversight, recovery. |

## Providers

| Document | What it covers |
|---|---|
| [Groq provider](providers/groq-provider.md) | BYOK integration notes for Groq. |

Provider selection is deployment-neutral; see
[providers-and-routing.md](architecture/providers-and-routing.md) for the
catalogue and routing rules.

## Operations

| Document | What it covers |
|---|---|
| [Environment configuration](operations/environment-configuration.md) | Bootstrap rules, key recovery, process-environment precedence, restart scope. |
| [Environment manager](operations/environment-manager.md) | The Admin Portal editor contract, revisions, backups, template sync, restart protocol, CLI. |
| [Administrator recovery](operations/admin-recovery.md) | Lockout runbook: recovery codes, CLI commands, storage-gate interactions. |
| [Storage transition runbook](operations/storage-transition-runbook.md) | Moving between the local workspace and PostgreSQL safely, verifying the result, recovering from a stopped run. |
| [Review worker](operations/review-worker.md) | Queue model, embedded vs dedicated worker, `REVIEW_WORKER_CONCURRENCY`. |
| [Troubleshooting](operations/troubleshooting.md) | Health, storage gate, setup, worker, SSE, providers, Compose, logs. |

## Reference

| Document | What it covers |
|---|---|
| [Backend reference](reference/backend.md) | API route map, auth/ownership, health and readiness, and the core data model. |
| [Environment variables](reference/environment-variables.md) | Supported backend, frontend, and Compose keys with defaults and restart scope. |
| [CLI reference](reference/cli.md) | Launcher flags, bootstrap, environment manager, administrator CLI, storage CLI. |
| [Frontend guide](../frontend/README.md) | Route groups, edge proxy, API transport, BFF, and streaming. |

## Development and testing

| Document | What it covers |
|---|---|
| [Review skills and detectors](development/review-skills.md) | Register a versioned checklist or a deterministic detector. |
| [Testing](development/testing.md) | Backend/frontend test commands, fixtures, CI, docs checks, and test-writing rules. |

## Historical plans

Design intent from an earlier point in time, kept for context. Do not treat
these as current behavior; cross-check everything against the source.

| Document | What it covers |
|---|---|
| [Archive index](archive/README.md) | Why these documents are archived and what replaced them. |
| [BYOK LLM Orchestrator plan](archive/byok-orchestrator-plan.md) | Original phased plan for the BYOK orchestrator (now implemented). |
| [Prompt Builder Engine plan](archive/prompt-builder-engine-plan.md) | Original design for the prompt builder module (now evolved). |
| [kLLM Cloud review routing](archive/kllm-cloud-review-routing.md) | Archived routing behaviour and the open product question it recorded. |

## Security audit artifacts

`security-audit/` holds local-only audit run outputs and is intentionally not
tracked in Git. It is not part of the documentation set and may be stale.
