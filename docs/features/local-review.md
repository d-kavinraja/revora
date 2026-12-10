# Local Review

Status: implemented. Local Review replaces the former Local Analysis feature.

## What it is

Local Review is **not** a second AI engine. It is the existing Revora Review
Engine receiving a local Git change set instead of a GitHub pull request diff.
Everything after the input stage (prompt building, retrieval, verification,
findings, severity, file/line references, summary, history) is the shared review
path used by GitHub reviews.

## Flow

1. A local repository is registered from an absolute path inside an allowed
   root (see [unified-deployment.md](../architecture/unified-deployment.md)).
2. The user picks a base branch on the repository page. Revora previews the
   change set (`GET /api/v1/repositories/local/{id}/changes`).
3. `POST /api/v1/repositories/local/{id}/reviews` collects the change set,
   stores an immutable snapshot and enqueues the normal review job.
4. The shared review worker runs the existing pipeline against the working
   tree. Check-run creation, cloning and publishing are skipped for local
   sources; findings stay in Revora.
5. The review opens on the normal review page (`/reviews/{id}`) with progress,
   findings and history.
6. The user edits the working tree and re-runs the review. A new execution and
   a new snapshot are appended to the same review.

## Identity

A local review has no pull request, so it does not invent a PR number:

- `reviews.pr_id` is nullable and `reviews.source` is `github` or `local`.
- `reviews.repository_id` links the review to its repository.
- `review_executions.source` records how the run was triggered.
- `local_review_snapshots` stores the collected diff and its digest per
  execution (`execution_id` is unique), so a re-review is reproducible and
  never rewrites history.

The queue's `ReviewJob.pr_number` column stays non-null for compatibility;
local jobs use `0` as a placeholder and are identified by
`delivery_id = local-{execution_id}`. Nothing reads the PR number back as
identity.

## Change-set collection

`app/services/local_change_collector.py` collects, in order: committed changes
between the merge base and `HEAD`, staged changes, unstaged changes and
untracked files. Git runs with `--no-ext-diff --no-textconv --no-color` and
without external diff drivers, so no configured tool can execute during
collection. Binaries and submodules are reported, not parsed.

Limits are fixed and reported in the snapshot: 500 KiB of diff, 1 MiB per file,
300 changed files, 200 untracked files. Truncation is block-safe and recorded
(never silently dropped).

## API

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/api/v1/repositories/local/{id}/changes` | preview the change set |
| GET | `/api/v1/repositories/local/{id}/reviews` | repository-scoped review history (`status`, `limit`, `offset`) |
| POST | `/api/v1/repositories/local/{id}/reviews` | start a local review |
| GET | `/api/v1/reviews/{review_id}/local-changes` | read the stored snapshot |

All four are owner-scoped and gated by the `reviews` capability. The history
endpoint reads persisted `Review`/`ReviewExecution`/snapshot rows only: it
creates nothing, returns one row per review (newest first) with that review's
latest execution and findings, and never mixes two repositories or tenants.

The dedicated UI is `/local-repositories/{repositoryId}/reviews`; it lists the
history, filters by status and starts a new review through the existing dialog.
Each history row opens the normal review detail page (`/reviews/{reviewId}`),
which is the same workspace a GitHub review uses.

## Removed

The separate Local Analysis task architecture is gone: its worker paths, task
catalog, skills library, SSE stream, report model and UI. Historical
`local_analysis_runs` and `analysis_events` rows are kept so no data is
deleted; nothing writes them any more.

## Limitations

- The change set is a working-tree snapshot, not a commit: reviewing while
  editing can produce a diff that no commit contains.
- Binary files and submodules are listed but their contents are not reviewed.
- Very large change sets are truncated at the documented limits; the snapshot
  says so and the review states it.
- The UI can start one local review per repository at a time (HTTP 409).
