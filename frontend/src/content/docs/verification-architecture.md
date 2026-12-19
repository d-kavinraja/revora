---
id: verification-architecture
title: How Revora Verifies Findings
slug: /verification-architecture
section: Reference
order: 12
description: Whole-repository context, the bundled skills library, and the verification pass that grounds every finding.
---

# How Revora Verifies Findings

Most AI review bots see only the diff. Revora is built around the opposite idea:
a useful review comment needs **repository context**, and a trustworthy comment
needs **verification**.

## The context pipeline

1. **Index the whole repository.** Code graphs for imports, calls, modules,
   files, APIs, config, database and tests, plus repository intelligence
   (language, framework, architecture, dependencies, testing, build, CI/CD,
   security, cloud, queues, secrets, complexity, duplication, dead code,
   metrics).
2. **Retrieve for the diff.** The fallback chain is graph traversal → knowledge
   base → static analysis → diff-only → graceful degradation.
3. **Rank** candidates with multiple factors (relevance to the changed symbols,
   graph distance, recency, test/config coupling, and more).
4. **Compress** in stages: de-duplicate, prune imports, merge symbols,
   truncate; optional summarization.
5. **Fit the token budget** (presets from 4k to 128k) before the prompt is built.

A failure in one stage narrows the context instead of failing the review.

## The skills library

The prompt engine assembles sections from a versioned library. A review policy
selects which skills and specialist agents are active, alongside the persona,
strictness, categories, ignore patterns and custom instructions. Skills are
bundled content: nothing is fetched from a third party at review time.

## The verification pass

The model’s output is not published directly. The verification engine:

- re-checks each finding against the actual source (does the symbol, file and
  line exist; does the claim hold),
- removes findings that cannot be grounded (hallucinations),
- de-duplicates overlapping findings,
- ranks by severity and confidence,
- persists the findings with their evidence.

Only verified findings reach the PR (summary + inline comments) or the local
review receipt.

## The receipt

Every review keeps its execution snapshot: provider, model, key ID, token
counts, cost, timeline, and the findings it produced. In the UI this is the
verification receipt you see on the review page and the local review history.

## Why this matters

- **Fewer false positives** in the PR thread.
- **Reproducible context** per execution: the model and key never switch
  mid-run.
- **Provider neutrality:** the same pipeline runs on any BYOK provider, local
  kLLM or kLLM Cloud.

## Related reading

- [AI providers & kLLM](/docs/providers-and-kllm)
- [GitHub App setup](/docs/github-app-setup)
- [Troubleshooting](/docs/troubleshooting)
