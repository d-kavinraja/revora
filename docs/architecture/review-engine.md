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
| 1 | `_stage_clone` | Clones the repository at the PR head SHA and best-effort fetches the base SHA (skipped for local sources) |
| 2 | `_stage_intelligence` | Runs repository-intelligence detectors |
| 3 | `_stage_indexing` | Builds the code graphs and repository index |
| 4 | `_stage_knowledge` | Loads conventions/knowledge used by retrieval |
| 5 | `_stage_retrieval` | Retrieves, ranks, compresses, and budgets context |
| 6 | `_stage_prompt` | Builds the final prompt from budgeted sections, including sanitized PR title/description, base/head SHA and a model-aware token budget |
| 7 | `_stage_llm` | Resolves the immutable execution context and calls the provider |
| 8 | `_stage_verification` | Re-checks findings against the code and persists results (fails closed on error) |
| 9 | `_stage_publish` | Upserts the summary comment / PR review and check run (GitHub only) |

Retrieval, knowledge, and indexing failures narrow the context rather than
discarding the whole review. Verification is different: a verification failure,
truncated model output, or unparseable model response is recorded as an
incomplete review (see below), never as an approval. Publish errors do not
swallow a generated summary.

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

Tuning details: [review-worker.md](../operations/review-worker.md).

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

## Prompt and input integrity

- PR title, PR description, issue text, the diff, and retrieved code snippets
  are labelled as untrusted data in the prompt; `sanitize_input` redacts
  secrets from retrieved snippets and code fences are escaped.
- `_stage_prompt` selects `repo_size` from repository statistics and a token
  budget from `REVIEW_PROMPT_TOKEN_BUDGET` (default 16000, clamped 4000–64000).
  Oversized `review_context`/`relevant_code` sections keep 70% of the head and
  30% of the tail so later files and the closing fence survive.
- The prompt includes the reviewed head SHA and base SHA when available.
- `security/content_guard.detect_untrusted_instruction` uses narrow
  high-confidence rules (instruction override, prompt exfiltration, approval
  manipulation, role override and control markers) for PR content. Ordinary
  `system:`, `filesystem:`, documentation prose and code strings do not trigger
  it or get stripped. Safe rule labels are recorded in verification metrics for
  internal diagnostics; matched PR content and secrets are never placed in the
  public summary.

## Verification and persistence

`backend/app/verification/engine.py` verifies model output against the indexed
code, removes hallucinations, de-duplicates, and ranks severity before publish.
Verification results and findings are persisted per execution; the review
workspace reads the review's latest execution, so a clean rerun shows no stale
findings from an earlier run.

Trust hardening:

- **Evidence gate** — `verification/pipeline.py` rejects any finding for which
  `EvidenceEngine.generate` returns no source evidence (`reason_category`
  `NO_EVIDENCE`); findings are marked verified only after evidence is attached.
- **Near-duplicate reconciliation** — same file/category with an identical or
  near-identical description, or within two lines with overlapping terms, is
  rejected as `DUPLICATE`.
- **No heuristic boosts** — Performance, Architecture, Rule, and missing-tool
  Security validators add `0.0`; they no longer inflate confidence without a
  deterministic tool result.
- **Diff scope / origin** — `verification/diff_scope.py` parses the reviewed
  diff; findings on added lines are marked `introduced_by_pr=true`, findings on
  context lines in a hunk `false`, and unknown/outside lines `null`. The
  boolean is persisted on `verification_results.introduced_by_pr` (migration
  `rrtrust001`, a nullable boolean applied by `alembic upgrade head`; the
  launchers run it for PostgreSQL and existing rows stay valid).
- **Fail-closed parsing** — `VerificationResult` carries `parse_ok`,
  `llm_truncated`, and `verification_error`; a verification exception produces
  `parse_ok=false` with zero verified findings. A non-empty finding payload in
  which no entry is a usable finding object (e.g. `{"findings": [1, 2, 3]}`)
  also yields `parse_ok=false`, so it can never become an approved empty
  review; a partially-valid payload keeps its usable findings.
- **Line-number normalisation** - model-supplied line numbers are coerced to a
  positive int or dropped (`None`); a malformed value can never raise and
  terminate the review, and it is never used as an inline anchor.
- **Strict file identity** - the evidence and repository validators resolve the
  cited path exactly, or by a *unique* suffix match; an ambiguous basename is
  rejected instead of attaching evidence from an unrelated file.
- **Category-aware specificity** - `validators.SpecificityValidator` rejects
  generic preferences without a failure mechanism and category claims with no
  category signal. It is a plausibility check, not a proof of correctness.
- **Claim/snippet support** - when a snippet was extracted, overlap between the
  claim's meaningful tokens and the snippet is recorded (`claim_supported`); a
  clearly unrelated snippet lowers confidence and can reject an already-weak
  finding. Unknown is not treated as unsupported.
- **Origin policy** - only findings with `introduced_by_pr=true` drive the risk
  label and a blocking `REQUEST_CHANGES` decision. Pre-existing findings and
  findings of unknown origin are labelled context and never raise PR risk or
  block. A single introduced `high` blocks, as does a single introduced
  `critical`. Severity aliases (`P0`/`blocker`, `P1`, ...) are normalised; an
  unknown severity fails safe to `medium`.
- **Changed-line evidence gate** - when a reviewed diff is available, every
  actionable finding must reference a file in that diff and an added/modified
  line inside the reviewed hunks. Findings on untouched files, unchanged
  context lines, deleted lines or invalid anchors are rejected before evidence
  or risk calculation with explicit `NOT_IN_PR_DIFF`, `UNCHANGED_LINE` or
  `INVALID_LINE_ANCHOR` reasons.
- **Withheld approval** - high-confidence instruction-like content withholds
  `APPROVE` and reports `medium` risk with no positive-feedback claim, even
  when the model returned zero findings. Clean reruns report previously seen
  fingerprints as resolved.

## Publication integrity

`github_review/generator.py` only emits `APPROVE` when the finding set is a
valid structured result, verification did not fail, and the model response was
not truncated; otherwise it emits a `COMMENT` with an explicit “Automated review
incomplete” warning and medium risk. Findings include “Introduced by this PR” or
“Pre-existing or context line” labels, and the footer records the reviewed
commit SHA.

`pipeline/orchestrator.py` filters inline comments through `DiffScope` and
`inline_anchor_allowed`; skipped anchors are counted in
`stats.inline_comments_skipped` instead of failing the whole review. GitHub
review creation passes `commit_id` (head SHA) so the review is pinned to the
snapshot that was analyzed.

Cross-run reconciliation happens before inline comments are posted:
`verification/reconciliation.py` compares this run's finding fingerprints with
the PR's most recent previous completed run (via `verification_results`, joined
to the PR). Findings already reported are suppressed rather than re-posted;
findings absent from the latest run are listed as "Resolved Since Previous
Review" (fixed, or no longer detected); a finding reintroduced after being
absent is posted again because it is not in the latest prior run. The summary
comment is upserted and stays in sync with the latest run. Publication is
serialised per PR in-process (`_publish_lock`); across processes the queue
dispatcher already supersedes in-flight runs for a PR.

The check run concludes `failure` when publication failed, `neutral` when
verification was incomplete, and `success` only for a complete review.

Pull-request diffs are fetched pinned to the webhook snapshot: `get_pr_diff`
checks the live PR head and, if it moved, requests the SHA-pinned
`/compare/{base_sha}...{expected_head_sha}` diff (raising
`PRSnapshotMismatchError` when no base SHA is available). The base SHA is
recorded in the sync reconcile payload.

## Evaluation benchmark

`backend/scripts/eval_reviews.py` runs the real verification pipeline and
summary generator over `tests/fixtures/review_eval/cases.json` and reports gate
accuracy, precision/recall, duplicate rate, evidence validity, anchor validity,
and latency. It is a deterministic regression fixture, not a claim of
real-world precision: precision/recall are labelled exploratory, anchor
checking uses the same `filter_anchorable_comments` code as production, and
evidence validity checks that each published path/line exists in the reviewed
tree (a location check, not a correctness proof).

Review lifecycle actions (cancel, rerun, retry, restart) reuse the review row
and append a new `ReviewExecution` (see `docs/features/review-lifecycle.md`).
The summary comment and PR review are upserted, so a PR never accumulates
duplicate Revora comments.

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
