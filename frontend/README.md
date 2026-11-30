# Revora Frontend

The Next.js 16 (App Router) + React 19 + TypeScript frontend for
[Revora](../README.md) — Tailwind CSS 4, Zustand state, shadcn/ui-style
components in `src/components/ui/`, and colocated unit tests in `src/lib/`.

Requires Node.js 22.18+ (CI uses Node 24): the unit tests import TypeScript
modules directly, using Node's native type stripping.

## Structure

```
src/
├── app/
│   ├── (home)/        # landing page
│   ├── (auth)/        # login / onboarding flows
│   ├── (dashboard)/   # signed-in app (repos, reviews, chat, usage, settings)
│   ├── admin/         # admin console (announcements, audit, …)
│   ├── maintenance/   # planned-maintenance screen
│   ├── waking-up/     # cold-start / wake-up screen
│   └── auth/callback/ # GitHub OAuth callback
├── components/        # admin, auth, chat, home (bloom/), layout, onboarding, seo, shared, ui, usage
├── lib/               # ~50 modules; unit tests live next to them as *.test.mjs
├── hooks/  store/     # React hooks and Zustand stores
└── proxy.ts           # API proxy helpers
```

## Development

```bash
npm install
npm run dev        # http://localhost:3000 (expects the backend on :8000)
```

Configuration is documented in [`.env.example`](.env.example) — copy it to
`.env.local`. Local development uses direct mode
(`NEXT_PUBLIC_API_URL=http://localhost:8000/api/v1`); same-origin proxy mode
(`NEXT_PUBLIC_USE_API_PROXY=true` + server-only `BACKEND_ORIGIN`) is for
production deployments.

## Checks (run before pushing — see [CONTRIBUTING.md](../CONTRIBUTING.md))

```bash
npx tsc --noEmit   # typecheck
npm run lint       # eslint
npm test           # unit tests (node's test runner, src/lib/*.test.mjs)
npm run build      # production build
```

## Notes

- `public/` holds the Revora logos and shared assets (`revora-logo.png`,
  `model-lab-demo.gif`, …); the provider banner used by the root README lives in
  [`docs/assets/`](../docs/assets/images/).
- `AGENTS.md` and `CLAUDE.md` carry notes for AI coding agents working in this
  directory.
