# Unified repository sources

The `Repository` row is the single source of truth for both GitHub App
repositories and host-local filesystem repositories. `source_kind` selects
the source adapter: `github` (default) or `local_fs`.

## GitHub sources

GitHub repositories remain tied to an `Installation`. Ownership is resolved
through the installation owner. Webhooks, check runs, and PR publication only
apply to GitHub sources.

## Local filesystem sources

Local rows store an encrypted path (`local_path_encrypted`), a normalized
owner-scoped hash (`local_path_hash`), a display-safe root label, and source
metadata. The plaintext path is never returned in API responses or logs.

Registration rejects:

- relative paths, `..` traversal, NUL bytes, URLs, and device paths;
- paths outside every configured `LOCAL_REPO_ROOTS` entry;
- symlinks or junctions that resolve outside an allowed root, unless
  `LOCAL_REPO_FOLLOW_SYMLINKS=true`;
- UNC paths unless `LOCAL_REPO_ALLOW_UNC=true`;
- Windows reserved device names;
- repositories above the file-count, byte-size, or path-depth limits.

Local analysis reuses the existing repository intelligence and indexing
services over a read-only workspace. It does not execute repository code,
push to GitHub, create pull requests, or run the PR-centric publish pipeline.

## Ownership

A user can access a repository when they own it directly (`owner_id`) or when
they own the GitHub installation that backs it. Local rows are always owned
directly. GitHub-only endpoints reject `local_fs` rows.

Duplicate local connections for the same owner and normalized path return
`409 Conflict`. Two users may connect the same host path independently.

## API

- `GET /api/v1/repositories` — unified list.
- `GET /api/v1/repositories/local` — local rows.
- `POST /api/v1/repositories/local` — register a path.
- `POST /api/v1/repositories/local/{id}/validate` — revalidate host access.
- `POST /api/v1/repositories/local/{id}/analyze` — queue analysis.

Errors are sanitized. Responses expose status, counts, duration, and a safe
root label, never raw filesystem paths or stack traces.

## Related

- [Storage and database](storage-and-database.md) — local-first storage,
  ownership, and migrations.
- [Auth and security](auth-and-security.md) — owner-scoped access and path
  validation.
- [Local Review](../features/local-review.md) — the review flow built on local
  sources.
