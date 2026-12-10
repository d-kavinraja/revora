# Unified Revora deployment

Revora is one application with one backend, one frontend, one database schema,
and one review engine. Cloud, self-hosted, and developer-local deployments run
the same code and differ only in configuration and the capabilities the host
can actually provide.

```text
clone/install Revora -> configure backend/.env (launcher) or root .env (Compose)
-> start the existing deployment -> connect GitHub and/or local repositories
-> configure model providers -> use the capabilities enabled by this deployment
```

There is no separate "Revora Local" runtime, no desktop shell, no Python
sidecar, and no second review engine.

## Deployment modes

`DEPLOYMENT_MODE` selects validation and capability policy:

| Value | Intended host | Local filesystem repositories | Private model endpoints |
| --- | --- | --- | --- |
| `cloud` | Multi-tenant hosted service | Always rejected | Rejected; public HTTPS only |
| `self_hosted` | Operator-managed server | Opt-in, only under configured roots | Opt-in via private-endpoint setting or allowlist |
| `local` | Developer machine | Opt-in, only under configured roots | Opt-in via private-endpoint setting or allowlist |

The default mode is `self_hosted`. Unknown values fail validation at startup.

## Capability matrix

| Capability | Cloud | Self-hosted | Developer-local |
| --- | --- | --- | --- |
| GitHub App installations and PR reviews | Yes | Yes | Yes, with a public webhook URL or tunnel |
| BYOK providers (OpenAI, Anthropic, DeepSeek, etc.) | Yes | Yes | Yes |
| Managed/Revora inference | When operated | When configured with a managed inference host | When configured |
| OpenAI-compatible custom endpoints | When `OPENAI_COMPATIBLE_ENABLED=true` | Same, plus private endpoints when allowed | Same, plus private/local endpoints when allowed |
| Local filesystem repositories | No | Opt-in, deployment operator owns the host paths | Opt-in, developer owns the host paths |
| Local semantic/search indexing | Runs on the backend host that can read the repository | Same | Same |
| Repository intelligence / index / findings / story / tests | Yes | Yes | Yes |
| Review policy (persona, agents, skills, categories) | Yes | Yes | Yes |
| PostgreSQL | Required in production | Required in production | Optional (SQLite/JSON default; production refuses the fallback) |
| Redis | Optional | Optional | Optional |

Capability flags are exposed by `GET /api/v1/platform/features`. The UI hides or
disables unavailable features, and every endpoint enforces the same server-side
rule. A hidden button is never the only control.

## Storage modes

The same application supports two storage backends; the deployment mode does not
change the schema or the review engine.

| Mode | When | What is stored |
| --- | --- | --- |
| Local-first (default) | `DATABASE_URL` is empty | Embedded SQLite (`revora.db`) plus JSON documents (`repositories.json`, `reviews.json`, `users.json`, `settings.json`, `providers_and_keys.json`, `usage_events.json`) under `REVORA_LOCAL_DATA_DIR`; `storage_state.json` records the active backend |
| PostgreSQL | `DATABASE_URL` is set | The same records in PostgreSQL; production refuses the SQLite fallback |

Setting `DATABASE_URL` on a local-first install copies the local records into
PostgreSQL after writing a backup. Removing it later puts the app into
`migration_required` until the previous data is exported back, so an empty
database is never silently presented as the user's data. The full transition
and backup rules are documented in
[storage-and-database.md](storage-and-database.md).

## Local repositories are host access, not URL access

A local repository is readable only by a backend process running on the same
host as that path. A filesystem path on a developer laptop is not automatically
available to a remotely hosted backend. In cloud mode the local source is
rejected even if a user supplies a path.

Local source registration is disabled by default because `LOCAL_REPO_ROOTS`
is empty. When enabled:

- Paths must be absolute and contained by a configured root.
- `..`, NUL, device paths, URLs, and Windows reserved names are rejected.
- Symlinks and junctions are resolved; links escaping an allowed root are
  rejected unless following links is explicitly enabled.
- UNC paths require a separate explicit opt-in.
- File count, total byte size, and directory depth are capped.
- Repositories are opened read-only; Revora never executes repository code.
- The plaintext path is encrypted at rest and is never returned by the API.
- Local repositories are owner-scoped and cannot be used by GitHub-only routes.

The same repository connected by two users is stored per owner. Duplicate
connections for the same owner and path return `409`.

## Local Review

A local checkout is reviewed by the same engine that reviews pull requests: the
change set replaces the PR diff as the input. The review is stored with
`source = "local"`, a nullable `pr_id`, and an immutable per-execution diff
snapshot, so it never pretends to be a pull request. The UI opens it on the
normal review page and offers "Review changes" on the repository card. The full
contract is documented in [features/local-review.md](../features/local-review.md).

## Model endpoint policy

Custom OpenAI-compatible providers use the existing encrypted API-key store.
`base_url` is required and the API prefix must be explicit (for example
`https://host/v1`); query strings are rejected. The API key is optional for
local servers that accept unauthenticated requests.

URL validation is deployment-aware:

- Credentials, fragments, non-HTTP(S) schemes, and cloud metadata/link-local
  addresses are always rejected.
- Cloud deployments accept public HTTPS endpoints only. An allowlist never
  bypasses the private-address check.
- Self-hosted and local deployments may use private or loopback endpoints when
  `ALLOW_PRIVATE_MODEL_ENDPOINTS=true` or the host is in
  `MODEL_ENDPOINT_ALLOWLIST`. Plain HTTP is only permitted for these private
  endpoints.
- Redirects are bounded and disabled by default; response bodies for discovery
  are size- and time-capped.

The configured repository model is resolved per execution. Revora does not
silently fall back to another provider or model when a key or endpoint fails.

## Review policy

Each repository can select a reviewer persona, strictness, specialist agents,
focused skills, finding categories, ignore patterns, and repository-specific
instructions. These choices are compiled into the existing prompt builder as
additional repository rules. They do not create a second agent execution loop
or a second review engine.

The policy catalog is static and returned by
`GET /api/v1/repositories/review-policy/catalog`. Policies are owner-scoped
through the repository ownership model, including installation-derived GitHub
ownership.

## Explicit limitations

- **Local-first storage is the default.** With `DATABASE_URL` empty, Revora runs
  on embedded SQLite plus JSON documents under `REVORA_LOCAL_DATA_DIR`
  (default `~/.revora/local-workspace`); Redis is optional. Production
  (`APP_ENV` other than `development`/`testing`) refuses the SQLite fallback, so
  production requires PostgreSQL. Both Docker Compose stacks configure
  PostgreSQL; Redis remains optional for caching and in-process queues.
- **There is still one runtime and one review engine.** "Local-first" does not
  add a desktop shell, a Python sidecar, or a second review pipeline.
- **Remote backends cannot read client filesystems.** Local repository support
  is a same-host capability only.
- **Private model endpoints are not reachable from all hosts.** Docker networking,
  VPN policy, and firewall rules still apply.
- **Local mode is not a desktop application.** The browser UI still talks to a
  separately running backend.
- **Repository code is untrusted.** Indexing and review are read-only, bounded,
  and never execute repository scripts.
- **Managed inference remains optional infrastructure.** A BYOK-only deployment
  is valid and does not claim managed inference availability.

## Related documentation

- [Storage and database](storage-and-database.md) for local-first SQLite/JSON,
  PostgreSQL transitions, backups, and migrations.
- [Unified repository sources](unified-repository-sources.md) for source
  registration and ownership details.
- [Providers and routing](providers-and-routing.md) for endpoint discovery,
  BYOK routing, and managed inference.
- [Auth and security](auth-and-security.md) for sessions, ownership, and
  middleware.
- [Review engine](review-engine.md) for the pipeline and publish behavior.
- [Review workspace](../features/review-workspace.md) for findings, feedback,
  story mode, and test intelligence.
