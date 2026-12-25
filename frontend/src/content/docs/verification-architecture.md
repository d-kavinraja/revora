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

A failure in one context stage narrows the context instead of failing the
review. Verification is the exception: it never degrades into an approval (see
below).

## The skills library

The prompt engine assembles sections from a versioned library. A review policy
selects which skills and specialist agents are active, alongside the persona,
strictness, categories, ignore patterns and custom instructions. Skills are
bundled content: nothing is fetched from a third party at review time.

PR titles, descriptions and the code diff are treated as untrusted input:
high-confidence injection instructions are neutralised before they reach the
model, and model output is sanitised before publication.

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

The parser is strict: a malformed payload, a payload whose finding entries are
unusable, or a truncated response is an **incomplete review**, never a clean
empty one. Evidence must resolve to the cited file inside the reviewed
workspace - a same-named file elsewhere is not accepted - and the cited line
must exist in it. Category-aware checks reject generic preferences with no
failure mechanism ("consider adding validation") while keeping concrete
mechanisms (null dereference, N+1 query, injection). None of this proves a claim
is true; it removes claims that cannot be grounded and records confidence
honestly.

## What happens when a review is incomplete

If the model response cannot be parsed, is truncated, or verification errors,
Revora does **not** approve and does **not** claim the code is clean. The check
run is marked `neutral`, the summary says the automated review is incomplete,
and the review page shows an "incomplete" banner. If untrusted PR content
contains high-confidence instruction-like directives, approval is withheld and
the summary says so without claiming the code is clean. A publish failure is
shown as a failed check run instead.

## Inline comments, reruns and duplicates

Inline comments are anchored to RIGHT-side lines of the exact reviewed commit.
Across reruns and new commits, a finding already reported on this PR is not
posted again; it is identified by content (file, category, description), not by
line number, so code that merely moved is not re-reported. Findings that
disappear from the latest run are listed as "resolved since previous review"
(fixed, or no longer detected).

## Pre-existing versus introduced findings

Every finding is classified against the diff: `introduced by this PR`,
`pre-existing/context`, or unknown when no diff is available. Only introduced
defects drive the risk label and the blocking review decision
(`REQUEST_CHANGES`); pre-existing ones are shown and labelled but never block.
An uncertain origin is never silently treated as a regression.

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
