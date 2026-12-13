---
id: review-lifecycle
title: Review Lifecycle & Execution History
slug: /review-lifecycle
description: Rerun, retry, restart and cancel semantics, immutable execution snapshots, and where history lives.
section: Core Workflows
order: 8
---

# Review Lifecycle & Execution History

A review is not a single request that either works or disappears. Revora keeps
**one review record per pull request (or local change set)** and appends a
**new execution** every time it runs. That is what makes reruns reproducible and
history readable.

## One review, many executions

| Row | Lifetime | Holds |
|---|---|---|
| `Review` | The whole PR lifecycle | Current status, latest summary and stats, repository/PR links |
| `ReviewExecution` | One per run | Provider, model, key id, token counts, cost, timeline, status, error, and the diff snapshot |

Rerun, retry, and restart **reuse the existing review row** (status and summary
are updated in place) and append an execution. The row is never duplicated for
the same PR, and a completed execution stays readable even while a newer run is
queued or failing.

Execution numbers are sequential per review and unpaginated in the history
response, so the list length is the authoritative count.

## Actions and allowed statuses

| Action | Allowed when the review is | Endpoint |
|---|---|---|
| Rerun | `completed` | `POST /api/v1/reviews/{id}/rerun` |
| Retry | `failed` or `timed_out` | `POST /api/v1/reviews/{id}/retry` |
| Restart | `stopped` or `cancelled` | `POST /api/v1/reviews/{id}/restart` |
| Cancel | `queued`, `pending`, or `running` | `POST /api/v1/reviews/{id}/cancel` |

The matrix exists because a second execution for the same PR must never be
started by accident. An action outside its status column is refused with `400`;
a rerun attempted while a newer review for the same PR is still active is
`409`. Unknown ids answer `404`; malformed ids answer `400`.

All three lifecycle actions require the `review_initiation` feature flag, are
owner-scoped through the same review-access check as the rest of the review API,
and record who asked from which address and user agent.

### Cancel

`POST /api/v1/reviews/{id}/cancel` is part of the review endpoints, not the
lifecycle trio. It atomically moves the review to `cancelled` (the status
predicate prevents cancelling a run that finished in the meantime), marks the
current execution and its queue job cancelled, and closes the GitHub check run
as `cancelled` with a short summary. For a local review it cancels only that
review's job — never another review's job by prefix.

## Reruns reuse the diff snapshot

An execution stores the diff it reviewed (`diff_text` and `diff_digest`) so a
rerun can reproduce the same input instead of re-deriving a moving working tree:

- When a prior execution has a snapshot, the new execution records its
  `snapshot_execution_id` and `diff_digest`.
- For GitHub reviews the pipeline still fetches the PR head through the normal
  clone path; the snapshot is what the receipt and history display.
- For local reviews, the immutable change-set snapshot is the review input, so
  a rerun reviews the same changes even if the checkout has moved on.

Every execution carries its own model context. A rerun never switches provider,
model, or key mid-run; it resolves routing again for the new execution and
records what it used.

## Where to see it

- **Review detail** — current status, latest summary, findings, verification
  receipt.
- **History** — `GET /api/v1/reviews/{id}/history` returns the PR's review
  lifecycles plus every execution for the current row, with execution numbers,
  statuses, models, tokens, and costs.
- **Timeline** — `GET /api/v1/reviews/{id}/timeline` returns the ordered stage
  events for the current execution.
- **Usage and analytics** — each model call is recorded per execution.

The same history backs GitHub reviews and local reviews; local runs simply skip
clone, check-run, and publish steps.

## Related reading

- [How Revora verifies findings](/docs/verification-architecture)
- [Local repositories](/docs/local-repositories)
- [GitHub App setup](/docs/github-app-setup)
- [Troubleshooting](/docs/troubleshooting)
