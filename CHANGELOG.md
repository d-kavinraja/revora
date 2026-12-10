# Changelog

All notable changes to Revora are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html)
once release tags are introduced. Until then, detailed history lives in the
[commit log](https://github.com/d-kavinraja/revora/commits/main) and in merged
PR titles (Conventional Commits).

## [Unreleased]

### Added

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
