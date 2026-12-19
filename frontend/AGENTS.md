<!-- BEGIN:nextjs-agent-rules -->

## This is NOT the Next.js you know

This version has breaking changes — APIs, conventions, and file structure may all differ from your training data. Read the relevant guide in `node_modules/next/dist/docs/` (resolved from this file's directory; in monorepos the `next` package may not be visible from the repo root) before writing any code. Heed deprecation notices.

This block is written and re-added by `next dev` — verify at `node_modules/next/dist/server/lib/generate-agent-files.js`. Removing it from a diff only re-creates the uncommitted change; committing it with your work keeps the tree clean.

<!-- END:nextjs-agent-rules -->

## Revora frontend (project-specific)

Parent contract: [../AGENTS.md](../AGENTS.md).

- Next.js 16 App Router with React 19 and TypeScript. Read the bundled docs in
  `node_modules/next/dist/docs/` before relying on older Next.js conventions.
- `src/proxy.ts` is the edge proxy (auth guard, maintenance, safe redirects);
  it is not the backend API proxy.
- Same-origin mode is the default: the browser calls `/api/v1` and Next rewrites
  it to `BACKEND_ORIGIN`, which is server-only and must never reach the client.
  Direct mode (`NEXT_PUBLIC_USE_API_PROXY=false` + `NEXT_PUBLIC_API_URL`) is an
  explicit local-development opt-out.
- BFF route handlers live under `src/app/api/auth/*`; sessions are HttpOnly
  cookies. Do not move tokens into `localStorage`.
- Unit tests are colocated as `src/lib/*.test.mjs` and run with `npm test`
  (Node's test runner, Node 22.18+). Typecheck with `npx tsc --noEmit`, lint
  with `npm run lint`, and build with `npm run build`.

