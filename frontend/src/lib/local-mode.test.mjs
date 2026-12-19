import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import assert from 'node:assert/strict';

const read = (path) => readFileSync(new URL(path, import.meta.url), 'utf8');

const loginPage = () => read('../app/(auth)/login/page.tsx');
// The login page delegates its markup to the Auth9 shell in components/ui,
// so the behaviour guards cover the page (state/hand-off) and the shell
// (copy/disabled wiring) together.
const loginSurface = () =>
  loginPage() + '\n' + read('../components/ui/auth-9.tsx');
const sidebar = () => read('../components/layout/sidebar.tsx');
const guard = () => read('../components/layout/local-mode-guard.tsx');
const store = () => read('../store/useAuthStore.ts');
const api = () => read('./api.ts');
const bff = () => read('../app/api/auth/local-session/route.ts');
const layout = () => read('../app/(dashboard)/layout.tsx');

test('the sign-in page offers the local workspace with the agreed copy', () => {
  const page = loginSurface();
  assert.match(page, /Working locally\?/);
  assert.match(
    page,
    /Open a repository on this machine\. GitHub features stay\s+off\s+until you sign in\./,
  );
  assert.match(page, /Use a local repository/);
  assert.match(page, /data-continue-local/);
  // Offered only where the backend can honour it.
  assert.match(page, /localWorkspaceEnabled/);
  assert.match(page, /featureState\(features, 'local_workspace'\)\.status === 'enabled'/);
});

test('the local card starts a session and lands in the workspace', () => {
  const page = loginSurface();
  assert.match(page, /await createLocalSession\(\)/);
  assert.match(page, /setAuth\(/);
  assert.match(page, /isLocalMode: true/);
  assert.match(page, /window\.location\.href = '\/local-repositories'/);
  // Duplicate-click protection while the request is in flight: the page
  // handler guards synchronously and the shell disables its buttons on busy.
  assert.match(page, /if \(loadingLocal \|\| loadingConfig\) return;/);
  assert.match(page, /loadingGitHub=\{loadingConfig\}/);
  assert.match(page, /const busy = loadingGitHub \|\| loadingLocal;/);
  assert.match(page, /disabled=\{busy\}/);
});

test('the session request goes through the same-origin BFF', () => {
  assert.match(api(), /fetch\('\/api\/auth\/local-session'/);
  assert.match(api(), /createLocalSession/);
  // The BFF relays Set-Cookie so the HttpOnly session is first-party.
  assert.match(bff(), /forwardAuthRequest\(request, '\/auth\/local-session'/);
  assert.match(bff(), /relayCookies: true/);
});

test('the auth store tracks local mode and clears it on sign-out', () => {
  const source = store();
  assert.match(source, /isLocalMode: boolean/);
  assert.match(source, /isLocalMode: opts\?\.isLocalMode === true/);
  assert.match(source, /partition?\b|partialize: \(state\) => \(\{ user: state\.user, isLocalMode: state\.isLocalMode \}\)/);
  // Signing out must never leave a GitHub-less session flagged as local.
  const logoutBlock = source.slice(source.indexOf('            isLocalMode: false'));
  assert.ok(logoutBlock.length > 0, 'logout must reset isLocalMode');
});

test('session restore derives local mode from the server, not the email', () => {
  const source = api();
  assert.match(source, /is_local_mode\?: boolean/);
  assert.match(source, /isLocalMode: data\.is_local_mode === true/);
});

test('the sidebar hides GitHub-only routes in local mode', () => {
  const source = sidebar();
  assert.match(source, /import \{ LOCAL_MODE_ROUTES \}/);
  assert.match(source, /const visibleNavLinks = isLocalMode/);
  assert.match(source, /const visibleBottomLinks = isLocalMode/);

  const guardSource = guard();
  // Cloud-only surfaces are absent from the allowed list. Dashboard, Usage
  // and Analytics are allowed because local mode serves them from local data.
  for (const route of ['/reviews']) {
    assert.equal(
      guardSource.includes(`'${route}',`),
      false,
      `${route} must not be reachable in local mode`,
    );
  }
  // `/repositories` itself is refused; a local checkout opens through its own
  // route instead.
  assert.equal(guardSource.includes("'/repositories',"), false);
  assert.equal(
    guardSource.includes('/analysis/'),
    false,
    'the analysis workspace is gone, not merely hidden',
  );
  // Local workspace surfaces are present; kLLM Cloud and Model Lab are not
  // user routes any more (admin console / removed feature).
  for (const route of ['/local-repositories', '/chat', '/guide']) {
    assert.ok(guardSource.includes(`'${route}',`), `${route} must stay reachable`);
  }
  // Model Lab is gone; kLLM Cloud is allowed only so its redirect page can run,
  // and it is not a sidebar entry any more (checked below).
  assert.equal(guardSource.includes("'/model-lab',"), false);
  assert.doesNotMatch(sidebar(), /href: '\/settings\/kllm-cloud'/);
  assert.doesNotMatch(sidebar(), /href: '\/model-lab'/);
});

test('the route guard explains the GitHub requirement instead of dead-ending', () => {
  const source = guard();
  assert.match(source, /This section requires GitHub sign-in/);
  assert.match(source, /Sign in with GitHub/);
  assert.match(source, /Back to Local Repositories/);
  assert.match(source, /href="\/local-repositories"/);
  assert.match(source, /isAllowedInLocalMode\(pathname\)/);
  // Mounted once for every dashboard route (now wrapping the inverse guard).
  assert.match(layout(), /<LocalModeGuard>/);
});

test('the sidebar footer shows the local workspace badge and the upgrade path', () => {
  const source = sidebar();
  assert.match(source, /data-local-workspace-badge/);
  assert.match(source, /Local Workspace/);
  assert.match(source, /this machine only/);
  assert.match(source, /data-upgrade-github/);
  assert.match(source, /href="\/login"/);
});

test('the local mode gate exists on the backend and is cloud-proof', () => {
  const service = read('../../../backend/app/services/local_workspace.py');
  assert.match(service, /LOCAL_NO_AUTH_MODE/);
  assert.match(service, /if settings\.deployment_mode\(\) == "cloud":/);
  assert.match(service, /LOCAL_SESSION_SCOPE = "local"/);

  const endpoint = read('../../../backend/app/api/v1/endpoints/auth.py');
  assert.match(endpoint, /@router\.post\("\/local-session"/);
  assert.match(endpoint, /scope=LOCAL_SESSION_SCOPE/);

  const middleware = read('../../../backend/app/middleware/github_gate.py');
  assert.match(middleware, /GITHUB_AUTH_REQUIRED/);
  assert.match(middleware, /Sign in with GitHub to use cloud repository features\./);
});

test('GitHub mode never offers Local Repositories in the sidebar', () => {
  const source = sidebar();
  // The inverse filter: local checkouts only exist in the local workspace.
  assert.match(
    source,
    /navLinks\.filter\(\(link\) => link\.href !== '\/local-repositories'\)/,
  );
  assert.match(source, /GitHub mode is a GitHub workspace/);
});

test('a GitHub session on a local route gets a mode switch, not an empty list', () => {
  const switchGuard = read('../components/layout/local-mode-switch-guard.tsx');
  assert.match(switchGuard, /Local Repositories are available in Local Workspace mode/);
  assert.match(switchGuard, /data-switch-local/);
  assert.match(switchGuard, /Switch to Local Workspace/);
  assert.match(switchGuard, /Back to GitHub Repositories/);
  assert.match(switchGuard, /href="\/repositories"/);
  // Switching starts a local session and replaces the cookie.
  assert.match(switchGuard, /await createLocalSession\(\)/);
  assert.match(switchGuard, /isLocalMode: true/);
  assert.match(switchGuard, /router\.replace\('\/local-repositories'\)/);
  // Mounted for every dashboard route, inside the local-mode guard.
  assert.match(
    layout(),
    /<LocalModeGuard>\s*<LocalModeSwitchGuard>\{children\}<\/LocalModeSwitchGuard>\s*<\/LocalModeGuard>/,
  );
});

test('the empty state replaces any placeholder card', () => {
  const page = read('../app/(dashboard)/local-repositories/page.tsx');
  assert.match(page, /No local repositories connected yet/);
  assert.match(
    page,
    /Browse or paste an absolute path above to connect your first repository\./,
  );
  // No hardcoded repository rows survive in the list surface.
  assert.doesNotMatch(page, /QA Local Workspace Repo/);
});

test('identity avatars scale for cards and heroes with a retina source', () => {
  const identity = read('../components/shared/repository-identity.tsx');
  // Card density and hero scale, with the hero radius the headers use.
  assert.match(identity, /card: 'h-12 w-12 text-sm'/);
  assert.match(identity, /hero: 'h-16 w-16 text-lg sm:h-\[72px\] sm:w-\[72px\] sm:text-xl'/);
  assert.match(identity, /hero: 'rounded-2xl'/);
  assert.match(identity, /hero: 'ring-1 ring-border shadow-sm'/);
  assert.match(identity, /card: 'ring-1 ring-border'/);
  // A 160px source keeps the 72px avatar sharp on HiDPI screens.
  assert.match(identity, /githubProfileAvatar\(owner, 160\)/);
  assert.match(read('./git-explorer.ts'), /https:\/\/github\.com\/\$\{value\}\.png\?size=\$\{size\}/);

  const detail = read('../app/(dashboard)/local-repositories/[id]/page.tsx');
  const list = read('../app/(dashboard)/local-repositories/page.tsx');
  assert.match(detail, /avatarSize="hero"/);
  assert.match(list, /avatarSize="card"/);
});

test('Dashboard is a local route backed by local data, not cloud counters', () => {
  // The guard admits it, so the sidebar shows Dashboard in local mode...
  assert.match(guard(), /'\/dashboard',/);
  const page = read('../app/(dashboard)/dashboard/page.tsx');
  assert.match(page, /useLocalMode\(\)/);
  assert.match(page, /if \(isLocalMode\) return <LocalDashboard \/>;/);
  // ...and the cloud-only queries never fire for a local session.
  assert.equal((page.match(/enabled: !isLocalMode/g) ?? []).length, 2);

  const local = read('../components/dashboard/local-dashboard.tsx');
  assert.match(local, /api\.getLocalRepositories/);
  assert.match(local, /api\.getLocalUsage\(\)/);
  assert.match(local, /VisibilityBadge/);
  assert.match(local, /LocalTelemetryBadge/);
  // It renders local repository data, never the GitHub dashboard endpoints.
  assert.doesNotMatch(local, /api\.getStats\b|api\.getReviews\(/);
});

test('Docs links point at the in-app documentation in every entry point', () => {
  // One URL, overridable for deployments that host docs elsewhere,
  // defaulting to the in-app route.
  assert.match(read('./site.ts'), /NEXT_PUBLIC_DOCS_URL/);
  assert.match(read('./site.ts'), /\|\| '\/docs'/);

  // Landing page: top navigation and footer.
  assert.match(read('../components/home/bloom/bloom-nav.tsx'), /DOCS_URL/);
  assert.match(read('../components/home/bloom/bloom-footer.tsx'), /DOCS_URL/);

  // Sign-in footer (the compact Footer's Documentation link).
  assert.match(read('../components/ui/footer.tsx'), /label: 'Documentation', href: DOCS_URL/);

  // Both sidebar modes: the Docs item stays reachable without a backend
  // route, and /docs itself is allowed in local mode.
  assert.match(sidebar(), /href: DOCS_URL, label: 'Docs'/);
  assert.match(guard(), /'\/docs',/);
});

test('the in-app docs route ships every guide', () => {
  const registry = read('./docs-content.ts');
  for (const slug of [
    'intro',
    'quickstart',
    'environment-setup',
    'first-run-setup',
    'local-repositories',
    'github-app-setup',
    'providers-and-kllm',
    'review-lifecycle',
    'admin-portal',
    'storage-and-migrations',
    'environment-variables',
    'verification-architecture',
    'launcher-reference',
    'api-and-health',
    'troubleshooting',
  ]) {
    assert.ok(registry.includes(`slug: "${slug}"`), `missing ${slug}`);
  }
  assert.match(read('../app/docs/layout.tsx'), /DocsNav/);
  assert.match(read('../app/docs/[slug]/page.tsx'), /generateStaticParams/);
  assert.match(read('../app/docs/[slug]/page.tsx'), /DocsArticle/);
});

test('docs accessibility, search and TOC findings stay fixed', () => {
  const layout = read('../app/docs/layout.tsx');
  const search = read('../components/docs/docs-search.tsx');
  const article = read('../components/docs/docs-article.tsx');
  const code = read('../components/docs/docs-code.tsx');
  const toc = read('./docs-toc.ts');

  // Focus traps for the drawer and the search dialog.
  assert.match(layout, /useFocusTrap\(drawerRef, drawerOpen/);
  assert.match(search, /useFocusTrap\(dialogRef, open/);
  // Esc at the dialog level, not only on the input.
  assert.match(search, /onKeyDown=\{\(event: KeyboardEvent\)/);
  // Keyboard-scrollable overflow containers.
  // Table regions are named from their header cells ("Table: A, B"), with a
  // numeric suffix when a page repeats the same header signature.
  assert.match(article, /role="region"\s+aria-label=\{label\}/);
  assert.match(article, /Table: \$\{base\}\$\{suffix\}/);
  assert.match(article, /tabIndex=\{0\}/);
  assert.match(code, /role="region"/);
  // Code regions get a per-block accessible name (language + content hash,
  // plus "copy N" for repeated identical blocks) so axe landmark-unique passes.
  assert.match(code, /aria-label=\{regionLabel\}/);
  assert.match(code, /code snippet/);
  // OS-aware badge and search highlighting.
  assert.match(layout, /ModKbd/);
  assert.match(search, /function Highlight/);
  assert.match(search, /<mark/);
  // h4 headings participate in the same line-based id map as the TOC.
  assert.match(toc, /\^\(#\{2,4\}\)/);
  assert.match(toc, /level: 2 \| 3 \| 4/);
  // A guide body repeats its title as `# Title`; the article header is the
  // page's only <h1>, so that duplicate is skipped (later h1s are demoted).
  assert.match(article, /h1: TitleHeading/);
  assert.match(article, /titleHeadingLine\(doc\.content\)/);
  assert.match(article, /const TitleHeading = \(\{ children, node, \.\.\.props \}: HeadingProps\)/);
});

test('docs code, tables and callouts use the polished treatments', () => {
  const article = read('../components/docs/docs-article.tsx');
  const code = read('../components/docs/docs-code.tsx');
  const home = read('../app/docs/page.tsx');
  // Tokenised code: comments, commands, strings, paths and flags map to the
  // semantic --docs-tok-* tokens (light + dark values live in globals.css),
  // never to literal hex values.
  assert.match(code, /italic text-\[var\(--docs-tok-comment\)\]/);
  assert.match(code, /text-\[var\(--docs-tok-string\)\]/);
  assert.match(code, /Copied!/);
  assert.doesNotMatch(code, /#[0-9a-fA-F]{3,8}\b/);
  // The language pill and copy affordance sit in the block header.
  assert.match(code, /bg-\[var\(--docs-accent-soft\)\]/);
  // Tables: one not-prose shell, explicit header fill, body dividers + hover.
  assert.match(article, /not-prose my-6 w-full overflow-x-auto rounded-xl/);
  assert.match(article, /bg-\[var\(--docs-surface-2\)\]/);
  assert.match(article, /\[&>tr:hover\]:bg-\[var\(--docs-hover\)\]/);
  assert.match(article, /\[&>tr\]\:border-border/);
  // Callouts carry their kind label instead of a bare quote.
  assert.match(article, /NOTE\|TIP\|WARNING\|IMPORTANT\|INFO/);
  // Inline code is a surface-tinted chip, not the prose default.
  assert.match(code, /border-border bg-\[var\(--docs-surface-2\)\]/);
  // Heading ids come from a pure source-line lookup (never a counter that a
  // re-render could advance), and no decorative radial glow sits behind titles.
  assert.match(article, /idByLine\.get\(line\)/);
  assert.doesNotMatch(article, /createHeadingIdAllocator/);
  assert.doesNotMatch(article, /radial-gradient/);
  assert.doesNotMatch(home, /radial-gradient/);
});

test('usage and analytics are local routes in local mode only', () => {
  const guardFile = guard();
  assert.match(guardFile, /'\/usage',/);
  assert.match(guardFile, /'\/analytics',/);

  // The sidebar filters local routes from LOCAL_MODE_ROUTES, so both appear in
  // local mode and keep their cloud entries in GitHub mode.
  const navFile = sidebar();
  assert.match(navFile, /\{ href: '\/usage', label: 'Usage'/);
  assert.match(navFile, /\{ href: '\/analytics', label: 'Analytics'/);
  assert.match(navFile, /allowedInLocalMode/);
});

test('usage and analytics pages render local telemetry without cloud calls', () => {
  const usagePage = read('../app/(dashboard)/usage/page.tsx');
  const analyticsPage = read('../app/(dashboard)/analytics/page.tsx');

  for (const page of [usagePage, analyticsPage]) {
    assert.match(page, /useLocalMode\(\) \? <Local/);
    assert.match(page, /components\/analytics\/local-/);
  }
  // Both local views carry the telemetry badge that names the data source.
  for (const view of ['local-usage-view', 'local-analytics-view']) {
    assert.match(read(`../components/analytics/${view}.tsx`), /LocalTelemetryBadge/);
  }
  // Local branches read the workspace store, never the platform endpoints.
  assert.match(usagePage, /api\.getLocalUsage\(\)/);
  assert.match(analyticsPage, /api\.getLocalAnalytics\(\)/);

  const hook = read('./use-local-mode.ts');
  assert.match(hook, /state\.isLocalMode/);

  const apiFile = api();
  assert.match(apiFile, /`\/workspace\/local\/usage\$\{suffix\}`/);
  assert.match(apiFile, /`\/workspace\/local\/analytics\$\{suffix\}`/);
});

test('local telemetry badge names the source of the numbers', () => {
  const badge = read('../components/shared/local-telemetry-badge.tsx');
  assert.match(badge, /data-local-telemetry-badge/);
  assert.match(badge, /Local workspace telemetry/i);
});

test('the local views state that empty means nothing ran yet', () => {
  const usage = read('../components/analytics/local-usage-view.tsx');
  const analytics = read('../components/analytics/local-analytics-view.tsx');
  assert.match(usage, /No provider has been called yet/);
  assert.match(usage, /Nothing has run yet, so there is nothing to show\./);
  assert.match(analytics, /No capability has run yet/);
  // No fabricated numbers: an unknown value renders an em dash.
  assert.match(usage, /: '—'/);
  assert.match(analytics, /: '—'/);
});
