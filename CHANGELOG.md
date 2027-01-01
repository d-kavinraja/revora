# Changelog

All notable changes to Revora are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html)
once release tags are introduced. Until then, detailed history lives in the
[commit log](https://github.com/d-kavinraja/revora/commits/main) and in merged
PR titles (Conventional Commits).

## [Unreleased]

### Added

- A cost budget can cover a single API key (migration `budgetkey001`). When it is
  spent, calls with that key are refused and other keys go on. Deleting a key
  deletes its budgets.
- AI API (aiapi.network) as a built-in bring-your-own-key provider (migration
  `aiapinetwork001`): live model list with context windows, output limits and
  prices, and key checks that never run a completion.
- TrustedRouter as a built-in bring-your-own-key provider (migration
  `trustedrouter001`): live model list with context windows and output limits,
  and key checks that never run a completion.
- PR review trust hardening: strict fail-closed response parsing (usable
  findings required for a non-empty payload; malformed or truncated responses
  can never become an approved empty review), safe line-number normalisation,
  hunk-aware diff parsing, category-aware specificity checks, claim/snippet
  support scoring, strict evidence path resolution, and cross-run finding
  reconciliation (unchanged findings are not re-posted; disappeared findings
  are listed as resolved).
- `verification_results.introduced_by_pr` (migration `rrtrust001`) and the
  origin policy: only PR-introduced findings drive risk and blocking review
  decisions.
- Opt-in `REVIEW_PROMPT_TOKEN_BUDGET` (default 16000, clamped 4000–64000) for
  the PR review prompt/context budget.
- Offline review benchmark `backend/scripts/eval_reviews.py` with fixtures in
  `backend/tests/fixtures/review_eval/` (deterministic regression fixture, not
  a claim of real-world precision).

- In-app documentation registry is now generated from
  `frontend/src/content/docs/*.md` by `frontend/scripts/build-docs-content.mjs`.
  `npm run docs:build` regenerates it, `npm run docs:check` fails when it is
  stale, and `predev`/`prebuild` keep it current. A parity test covers registry
  membership, section order, `/docs/<slug>` links, archive exclusion, and stale
  output.
- In-app guides: first-run setup and recovery, admin portal, environment
  variables, storage and migrations, review lifecycle, and API/health.
- Repository docs: `docs/getting-started/installation.md`,
  `docs/getting-started/first-run-setup.md`,
  `docs/operations/environment-manager.md`,
  `docs/operations/admin-recovery.md`, `docs/features/review-lifecycle.md`,
  `docs/reference/environment-variables.md`, and `docs/reference/cli.md`.
- Repository community-health files: Code of Conduct, Support guide,
  issue/PR templates, `CODEOWNERS`, Dependabot config, and CI workflows
  (backend tests, frontend build, secret scan).
- Organized documentation under `docs/` (`architecture/`, `features/`,
  `providers/`, `operations/`, `development/`, `reference/`) with an index in
  `docs/README.md`.
- As-built architecture docs: overview, review engine, context engine,
  storage/database, providers/routing, and auth/security.
- Feature docs for chat and the admin platform; development/testing,
  backend reference, and operations/troubleshooting.
- Root `AGENTS.md` with the authoritative agent contract; expanded
  `frontend/README.md`.
- `compose.env.example` documenting the Compose-only environment.
- `.editorconfig` and `.gitattributes`.

### Changed

- `README.md` quick start is now one ordered path (prerequisites, Compose or
  launcher, first-run administrator, provider key), with the duplicated installer
  section removed, the storage section retitled, and the documented frontend
  variables corrected (`NEXT_PUBLIC_GITHUB_CLIENT_ID` removed;
  `NEXT_PUBLIC_DOCS_URL` added).
- Corrected documentation to match the code: lifecycle actions reuse the review
  row and append an execution (they do not create new reviews); storage
  transitions reconcile conflicts by `updated_at` with `source_wins` as the CLI
  and automatic default; SQLite creates and verifies its own schema while Alembic
  owns PostgreSQL; the admin environment page is **System → Environment**;
  `NEXT_PUBLIC_GITHUB_REDIRECT_URI` is preserved but unread.
- `docs/operations/WORKER_CONCURRENCY.md` is now
  `docs/operations/review-worker.md` (old path is a redirect);
  `docs/features/kllm-cloud-review-routing.md` moved to `docs/archive/` because
  it records a pending product decision rather than settled behaviour.
- `.gitignore` hygiene: the blanket `.github` and `docs/` ignore rules were
  replaced with targeted rules so GitHub community files and docs are tracked,
  while local agent state and audit artifacts remain untracked.
- `docker-compose.yml` reads the project-root `.env` (was a missing,
  gitignored `.env.instabox`), so the documented Compose quick start matches
  the files on disk.
- `README.md` setup is split into Docker Compose and no-Docker launcher paths,
  each naming the env file it actually reads.
- Corrected stale claims: worker concurrency default (5, not 1), the eighth
  code graph name (`file`, not `dependency`), local-first SQLite/JSON as the
  default storage with PostgreSQL optional outside production, and the
  provider-key setup (in-app BYOK only; no key required in `.env`).
- Consolidated five drifted retrieval/ranking/budget/compression/cache pages
  and `model-endpoints.md` into the as-built pages; originals are redirects.
- Moved the historical BYOK orchestrator and prompt-builder plans to
  `docs/archive/` with a status banner.
- `SECURITY.md` no longer references the retired MouthMap service.

## [1.4.0]

### Added

- Revora Cloud desktop application (`desktop/`): a Pake/Tauri native shell
  around the deployed website for Windows, macOS and Linux, with pinned-source
  bootstrap, per-platform build and verification scripts, GitHub Actions
  workflows that build on native runners, and documentation in
  `docs/features/desktop-app.md`. It does not package the Revora Local runtime.
- Tag-triggered desktop release workflow (`desktop-release.yml`): it accepts
  only `vX.Y.Z` tags on `main` with a matching CHANGELOG section, reuses the
  three platform builds through `workflow_call`, assembles the six installers
  and a combined `SHA256SUMS.txt`, uploads them to a draft GitHub Release,
  re-downloads and re-verifies every asset, and only then publishes. A
  published release is never overwritten; a stale draft is deleted and rebuilt.
- Revora Cloud Desktop on the website: a desktop section on the landing page,
  a `/desktop` download page for Windows, macOS and Linux, and nine desktop
  guides (overview, downloads, per-platform installation, per-distribution
  Linux, troubleshooting) in the in-app documentation.
- Centralized desktop download configuration
  (`frontend/src/lib/desktop-downloads.ts`) using the stable
  `releases/latest/download/<asset>` URLs, with the release availability flag
  and link-consistency tests.

### Changed

- Desktop downloads are now a single clean artifact per platform: one
  `installers/` folder holding the canonical installers plus `SHA256SUMS.txt`.
  Build logs, verification reports and per-file checksums stay in the workflow
  job log instead of being uploaded separately; the macOS DMG uses a
  Revora-branded background with Gatekeeper guidance, and Linux verification
  now checks the installed package identity, menu entry, icons and package
  removal. Installation instructions were expanded in
  `docs/features/desktop-app.md` and `desktop/docs/`.
- Desktop workflows now run on pull requests that touch `desktop/**` or the
  workflow itself, on manual dispatch, and as reusable `workflow_call`
  workflows for the release pipeline; the temporary feature-branch push
  trigger is removed. They still never publish a release themselves and keep
  `contents: read`.
- Frontend CI also validates the generated documentation registry
  (`npm run docs:check`).
- Setup and Documentation navigation entries now use distinct icons.

### Known limitations

- The Windows MSI is unsigned, and the macOS build is ad-hoc signed only and
  not notarized; SmartScreen and Gatekeeper warnings are expected and
  documented. Real macOS and Linux desktop-session GUI behaviour is not fully
  proven.
- Revora Local is a separate product under planning and development; it is not
  included in these installers.
