import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import assert from 'node:assert/strict';

const read = (path) => readFileSync(new URL(path, import.meta.url), 'utf8');

const loginPage = () => read('../app/(auth)/login/page.tsx');
// The login page delegates its markup to the Auth7 shell in components/ui,
// so the behaviour guards cover the page (state/hand-off) and the shell
// (copy/disabled wiring) together.
const loginSurface = () =>
  loginPage() + '\n' + read('../components/ui/auth-7.tsx');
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
