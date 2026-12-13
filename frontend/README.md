# Revora Frontend

The Next.js 16 (App Router) + React 19 + TypeScript frontend for
[Revora](../README.md) — Tailwind CSS 4, Zustand state, shadcn/ui-style
components in `src/components/ui/`, and colocated unit tests in `src/lib/`.

Requires Node.js 22.18+ (CI uses Node 24): the unit tests import TypeScript
modules directly, using Node's native type stripping.

Start with the root [AGENTS.md](../AGENTS.md) for the project-wide contract, and
[AGENTS.md](AGENTS.md) in this directory for Next.js-specific rules.

## Route groups

```
src/app/
├── (home)/            # marketing landing page
├── (auth)/            # login, register, onboarding shell
├── (dashboard)/       # signed-in app
│   ├── dashboard/     # overview
│   ├── repositories/  # GitHub + local repositories
│   ├── local-repositories/[id]/{page,reviews}
│   ├── reviews/{page,[id]}
│   ├── chat/          # temporary + persistent chat
│   ├── usage/  analytics/
│   ├── guide/  profile/
│   └── settings/{providers,api-keys,routing,review-policy,usage,analytics,health,kllm,kllm-cloud}
├── setup/             # first-run administrator setup (unauthenticated, inert once complete)
├── admin/             # separate admin console (+ admin login, auth callback)
│   └── (console)/environment/  # environment editor (backend/.env, frontend/.env.local)
├── auth/callback/     # GitHub OAuth callback
├── maintenance/       # planned-maintenance screen
└── waking-up/         # cold-start / wake-up screen
```

## Structure

```
src/
├── app/               # App Router pages, layouts, BFF route handlers
│   └── api/
│       ├── auth/      # BFF: start, exchange, local-session, me, logout
│       ├── admin/auth # BFF: admin login, session, logout
│       └── setup/     # BFF: setup status, initialize (relays the admin cookie)
├── components/        # admin, auth, chat, layout, onboarding, seo, shared, ui, usage
├── lib/               # API transport, SSE, stores, formatting, *.test.mjs
├── hooks/  store/     # React hooks and Zustand stores
└── proxy.ts           # edge proxy: auth guard, maintenance, safe redirects
```

## `src/proxy.ts` (edge proxy)

`proxy.ts` is **not** the backend API proxy. It runs at the edge and:

- guards signed-in routes by reading the session cookie,
- redirects to `/maintenance` when maintenance mode is on,
- validates redirect targets so an open redirect is not possible.

The backend remains the authorization boundary. The edge guard is a UX
convenience, not a security control.

## API transport: proxy (default) vs direct

| Mode | Env | Use |
| --- | --- | --- |
| Same-origin proxy (default) | unset `NEXT_PUBLIC_USE_API_PROXY` (or `true`) + `BACKEND_ORIGIN` | Browser calls `/api/v1`; `next.config.ts` rewrites to the backend |
| Direct | `NEXT_PUBLIC_USE_API_PROXY=false` + `NEXT_PUBLIC_API_URL` | Local development without the rewrite; browser calls the backend cross-origin (CORS) |

The decision comes from `src/lib/api-transport.ts`, one module shared by the
axios client and the rewrite, so the browser can never request a same-origin
`/api/v1` path the server did not install. `BACKEND_ORIGIN` is **server-only**;
production requires it, development falls back to `127.0.0.1:8000`. The rewrite
proxy timeout is raised to outlast the backend's streaming read timeout.

## Auth and sessions

- GitHub OAuth starts through the BFF (`src/app/api/auth/start`), exchanges the
  code (`.../exchange`), and reads the session (`.../me`).
- Local mode uses `src/app/api/auth/local-session`.
- The session is an HttpOnly cookie written by the backend. Do not move tokens
  into `localStorage` or a client-readable cookie.
- The admin console has its own BFF routes under `src/app/api/admin/auth/*`.
- `/setup` and its BFF routes (`src/app/api/setup/*`) exist only while the backend
  reports `required`; the edge proxy sends every other page there until an
  administrator exists, and the create response's session cookie is relayed so
  the first administrator is signed in immediately.
- `src/lib/setup.ts` and `src/lib/env-config.ts` hold the pure validation and
  change-set logic; their tests run under `npm test` without a backend.

Environment editing, restart semantics, and the operator CLI:
[environment-configuration.md](../docs/operations/environment-configuration.md).

Backend details: [auth-and-security.md](../docs/architecture/auth-and-security.md).

## Streaming

SSE parsing and reconnection live in `src/lib/` (`sse-stream`, `stream-lifecycle`,
`chat-stream-parser`) next to the stores that consume them. Tests cover parsing,
reconnect, and teardown as pure modules — no running backend required.

## Development

```bash
npm install
npm run dev        # http://localhost:3000 (expects the backend on :8000)
```

Configuration is documented in [`.env.example`](.env.example) — copy it to
`.env.local`. Same-origin proxy mode is the default; direct mode
(`NEXT_PUBLIC_USE_API_PROXY=false` + `NEXT_PUBLIC_API_URL`) is an explicit
local-development opt-out.

## Checks (run before pushing — see [CONTRIBUTING.md](../CONTRIBUTING.md))

```bash
npx tsc --noEmit   # typecheck
npm run lint       # eslint
npm test           # unit tests (node's test runner, src/lib/*.test.mjs)
npm run build      # production build
```

Test-writing rules and CI details: [testing.md](../docs/development/testing.md).

## Notes

- `public/` holds the Revora logos and shared assets (`revora-logo.png`,
  `model-lab-demo.gif`, …); the provider banner used by the root README lives in
  [`docs/assets/`](../docs/assets/images/).
- Never hardcode a provider or model in the UI; read the provider catalogue and
  routing state from the API (see
  [providers-and-routing.md](../docs/architecture/providers-and-routing.md)).
