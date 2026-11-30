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
  `providers/`, `plans/`, `operations/`) with an index in `docs/README.md`.
- `.editorconfig` and `.gitattributes`.

### Changed

- `.gitignore` hygiene: the blanket `.github` and `docs/` ignore rules were
  replaced with targeted rules so GitHub community files and docs are tracked,
  while local agent state and audit artifacts remain untracked.
