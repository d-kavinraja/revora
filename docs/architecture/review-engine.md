# Review engine (as built)

Revora has one review engine. A GitHub pull request, a manual run, and a Local
Review all use the same pipeline, verification, persistence, and findings model.
The input and the publish step differ; the engine does not.

## Triggers

| Trigger | Entry |
| --- | --- |
| GitHub `pull_request` webhook | `POST /api/v1/webhooks/github` → enqueue |
| Manual review | `POST /api/v1/reviews` / repository review endpoint |
| Local Review | `POST /api/v1/repositories/local/{id}/reviews` |
| Rerun / retry / restart | Review lifecycle endpoints |

The queue is a SQL table, not a brokered task queue. There is no Celery/RQ/Redis
queue.

## Pipeline stages

`backend/app/pipeline/orchestrator.py` defines the stage sequence:

| # | Stage | What it does |
| --- | --- | --- |
| 1 | `_stage_clone` | Clones the repository at the PR head (skipped for local sources) |
| 2 | `_stage_intelligence` | Runs repository-intelligence detectors |
| 3 | `_stage_indexing` | Builds the code graphs and repository index |
| 4 | `_stage_knowledge` | Loads conventions/knowledge used by retrieval |
| 5 | `_stage_retrieval` | Retrieves, ranks, compresses, and budgets context |
| 6 | `_stage_prompt` | Builds the final prompt from budgeted sections |
| 7 | `_stage_llm` | Resolves the immutable execution context and calls the provider |
| 8 | `_stage_verification` | Re-checks findings against the code and persists results |
| 9 | `_stage_publish` | Upserts the summary comment / PR review and check run (GitHub only) |

Each stage degrades gracefully: a stage failure narrows the context rather than
discarding the whole review. Publish errors do not swallow a generated summary.

## Queue and worker

`backend/app/queue/worker.py`:

- Jobs live in the review-job table and are claimed atomically with
  `SELECT ... FOR UPDATE SKIP LOCKED` on PostgreSQL; SQLite uses its own safe
  claim path (the `FOR UPDATE` clause is only emitted for PostgreSQL).
- `REVIEW_WORKER_CONCURRENCY` is the per-process slot count: **default 5, max 5**
  (`app/core/config.py`).
- Fairness prefers repositories with fewer running jobs, then the
  least-recently-completed repository, then the oldest queued job.
- Stale `running` jobs are recovered after the heartbeat timeout (max 3
  retries); stale `queued` jobs are failed by the recovery pass.
- Cancellation is status-based; the worker watches running jobs and aborts a
  cancelled task. Graceful shutdown cancels in-flight tasks and records them.
- The API process runs the worker when `REVIEW_WORKER_ENABLED=true` (the
  launchers do this). The development Compose stack runs a dedicated `worker`
  service and sets the API to `REVIEW_WORKER_ENABLED=false`, so exactly one
  worker claims jobs. The production Compose stack has no separate worker; the
  API process runs it.

Tuning details: [WORKER_CONCURRENCY.md](../operations/WORKER_CONCURRENCY.md).

## Execution context

Provider, model, and key source are resolved **once** before the review starts
and never switch mid-run:

- An explicit repository mapping is fail-fast with zero fallback.
- User routing preferences allow transient-only retries.
- `fallback_enabled` may try up to two ranked alternatives, one attempt each;
  the saved mapping is never rewritten.
- With nothing configured, the review stops with an actionable error. It never
  executes with a model the user did not resolve.

See [providers-and-routing.md](providers-and-routing.md).

## Verification and persistence

`backend/app/verification/engine.py` verifies model output against the indexed
code, removes hallucinations, de-duplicates, and ranks severity before publish.
Verification results and findings are persisted per execution; the review
workspace reads the latest verification execution that has results.

Review lifecycle actions (cancel, rerun, retry, restart) create a new review
record with a fresh execution context; existing reviews stay immutable. The
summary comment and PR review are upserted, so a PR never accumulates duplicate
Revora comments.

## Progress events

`backend/app/sse/events.py` defines:

- `stage.start`
- `stage.progress`
- `stage.complete`
- `stage.failed`
- `stage.skipped`
- log and metric events emitted by `app/sse/emitter.py`

`GET /api/v1/reviews/{review_id}/stream` (registered before the generic
`/reviews/{review_id}` route) streams progress. The SSE layer currently polls the
database; see the worker-concurrency doc for the operational note.

## Local Review differences

- No clone: the local change collector reads committed, staged, unstaged, and
  untracked changes from the registered checkout.
- No check run and no GitHub publish.
- An immutable `local_review_snapshots` row stores the diff and digest per
  execution, so reruns are reproducible.
- The review opens on the normal review page and uses the same findings,
  verification, and history model.

Full contract: [local-review.md](../features/local-review.md).

## Where to extend

| Need | Module |
| --- | --- |
| Add or change a stage | `app/pipeline/orchestrator.py` |
| Change claiming/retries | `app/queue/worker.py` |
| Add an SSE event | `app/sse/events.py`, `app/sse/emitter.py` |
| Change verification | `app/verification/engine.py` |
| Change publish/upsert | `app/github/`, `app/github_review/` |
| Change the review API | `app/api/v1/endpoints/{reviews,review_lifecycle,review_stream}.py` |

Do not add a parallel pipeline, a second worker, or a second verification pass.
