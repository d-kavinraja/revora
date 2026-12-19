# Review lifecycle and execution history

A review is one row per pull request lifecycle, with one execution row per run.
Rerun, retry, and restart reuse the review row; they never create a second review
for the same PR.

Modules and files: `backend/app/services/review_lifecycle.py`,
`backend/app/api/v1/endpoints/review_lifecycle.py`,
`backend/app/api/v1/endpoints/reviews.py` (cancel),
`backend/app/services/review_execution_service.py`,
`backend/app/models/review.py`, `backend/app/models/execution.py`,
`backend/app/queue/dispatcher.py`, `backend/app/queue/worker.py`.

## Data model

| Row | Cardinality | Holds |
|---|---|---|
| `Review` | One per PR (or local change set) | Current status, summary, stats, repository/PR links |
| `ReviewExecution` | One per run | `execution_number`, status, provider, model, key id, token counts, cost, timeline, error, diff snapshot |

History therefore has two levels: older `Review` rows (pre-unification reviews)
and the executions attached to the current row. `get_review_history()` returns
both and does not paginate the execution list, so its length is the authoritative
execution count.

## Statuses and the action matrix

| Action | Allowed status | Endpoint | Effect |
|---|---|---|---|
| Rerun | `completed` | `POST /api/v1/reviews/{id}/rerun` | New execution on the same review row |
| Retry | `failed`, `timed_out` | `POST /api/v1/reviews/{id}/retry` | New execution |
| Restart | `stopped`, `cancelled` | `POST /api/v1/reviews/{id}/restart` | New execution |
| Cancel | `queued`, `pending`, `running` | `POST /api/v1/reviews/{id}/cancel` | Moves to `cancelled`, cancels the queue job, closes the check run |

`_ALLOWED_ACTIONS` in `review_lifecycle.py` is the source of truth. The asymmetry
is deliberate: rerun on an active review would permit two executions for the same
PR, so active statuses expose cancel only.

Error mapping (`_handle_error`):

- `409` — `ReviewLifecycleConflict`: another active review for the same PR
  exists (the rerun is refused instead of starting a second execution).
- `400` — malformed review id, or a `ValueError` from the service, including an
  action outside its allowed status.
- `500` — a `ProgrammingError` naming a missing table is reported as “Database
  schema is out of date”; everything else is sanitized before it reaches the
  client.

All three lifecycle actions require the `review_initiation` feature flag
(`require_feature`), call `_ensure_review_access`, and audit the acting user,
address, and user agent.

## Cancel specifics

Cancel lives in `reviews.py` rather than the lifecycle module because it also
touches GitHub:

1. `UPDATE ... WHERE status IN ('queued','pending','running')` — the predicate
   prevents cancelling a review that finished first.
2. `mark_execution_final(..., "cancelled", error_message="Cancelled by user")`.
3. The review job is moved to `JobStatus.CANCELLED`. For local reviews the job is
   matched to that exact review id, never by prefix.
4. The GitHub check run is completed as `cancelled` with a short summary; a GitHub
   failure is logged but does not undo the local cancel.

## Diff snapshots

An execution stores `diff_text` and `diff_digest`. `_lifecycle_action()` calls
`get_execution_diff_snapshot()` and records `snapshot_execution_id` and
`diff_digest` on the new execution when a snapshot exists.

- GitHub reviews still clone and review the PR head through the normal pipeline;
  the snapshot is the reproducible record of what was reviewed.
- Local reviews use the immutable change-set snapshot as the input, so a rerun
  reviews the same changes even if the checkout has moved on.

Each execution resolves routing again and records the provider, model, and key
that actually served it. There is no mid-run model switch.

## Related

- [Review engine](../architecture/review-engine.md)
- [Local Review](local-review.md)
- [Review workspace](review-workspace.md)
- [Admin platform](admin-platform.md)
