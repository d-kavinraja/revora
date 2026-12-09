# Revora Documentation

Deep dives into Revora's engine internals, features, providers, and operations.
The [root README](../README.md) is the entry point for install, quick start, and architecture overview.

## Architecture

Engine-level design notes — how a review or chat request flows through the system.

| Document | What it covers |
|---|---|
| [Context Retrieval Engine](architecture/context-retrieval.md) | How repository context is selected and assembled for a review/chat request. |
| [Ranking Engine](architecture/ranking.md) | How candidate context and findings are ranked. |
| [Token Budget Engine](architecture/token-budget.md) | How prompt size is budgeted across context, history, and instructions. |
| [Compression Engine](architecture/compression.md) | How oversized context is compressed to fit the budget. |
| [Caching Strategy](architecture/cache-strategy.md) | What is cached, where, and for how long. |
| [Prompt Builder Engine — Implementation Plan](architecture/prompt_builder_engine_plan.md) | Design/implementation plan for the prompt builder module. |
| [Unified deployment](architecture/unified-deployment.md) | Cloud, self-hosted, and developer-local deployment modes, capability matrix, and limitations. |
| [Unified repository sources](architecture/unified-repository-sources.md) | GitHub and local filesystem repository ownership, validation, and API behavior. |
| [Model endpoints](architecture/model-endpoints.md) | OpenAI-compatible provider endpoints, discovery, and deployment-aware URL validation. |

## Features

| Document | What it covers |
|---|---|
| [kLLM Cloud in automatic Review routing (F-09)](features/kllm-cloud-review-routing.md) | Behavior of the kLLM Cloud relay inside automatic Review routing. |
| [Review workspace](features/review-workspace.md) | Findings, reviewer feedback, story mode, test intelligence, and repository review policy. |
| [Local Review](features/local-review.md) | Reviewing uncommitted changes in a local Git checkout with the existing review engine. |

## Providers

| Document | What it covers |
|---|---|
| [Groq Provider](providers/groq-provider.md) | BYOK integration notes for Groq. |

## Plans

Historical planning documents. Kept for design context — cross-check claims against current code.

| Document | What it covers |
|---|---|
| [BYOK LLM Orchestrator — Phased Implementation Plan](plans/byok-orchestrator-plan.md) | Original phased plan for the BYOK orchestrator. |

## Operations

| Document | What it covers |
|---|---|
| [Review worker concurrency](operations/WORKER_CONCURRENCY.md) | Tuning review worker concurrency locally and in Compose. |

## Security audit artifacts

`security-audit/` holds local-only audit run outputs and is intentionally not
tracked in Git.
