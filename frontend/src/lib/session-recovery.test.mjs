/**
 * Regression coverage for backend wake-up recovery.
 *
 * The project uses node:test without a DOM renderer. This file exercises the
 * real restore module with mocked fetch responses, then pins the client
 * component wiring that owns the recovery navigation and timer cleanup.
 */
import assert from 'node:assert/strict';
import { existsSync, readFileSync } from 'node:fs';
import { registerHooks } from 'node:module';
import { extname, resolve } from 'node:path';
import test from 'node:test';
import { fileURLToPath, pathToFileURL } from 'node:url';

const sourceRoot = fileURLToPath(new URL('../', import.meta.url));

// Resolve the frontend's @/* TypeScript aliases while loading the real client
// module in Node. No browser or external test dependency is needed.
registerHooks({
  resolve(specifier, context, nextResolve) {
    if (!specifier.startsWith('@/')) return nextResolve(specifier, context);

    const candidate = resolve(sourceRoot, specifier.slice(2));
    const resolvedPath = extname(candidate)
      ? candidate
      : [candidate, `${candidate}.ts`, `${candidate}.tsx`, `${candidate}.mjs`].find(existsSync);
    if (!resolvedPath) {
      throw new Error(`Unable to resolve frontend alias: ${specifier}`);
    }
    return { url: pathToFileURL(resolvedPath).href, shortCircuit: true };
  },
});

// Zustand's persisted store needs a browser-like storage object only while the
// real auth module is evaluated. The tested restore behavior itself uses the
// store directly, not localStorage.
const memoryStorage = new Map();
globalThis.window = globalThis;
globalThis.localStorage = {
  getItem: (key) => memoryStorage.get(key) ?? null,
  setItem: (key, value) => memoryStorage.set(key, String(value)),
  removeItem: (key) => memoryStorage.delete(key),
};

const { restoreSession } = await import('./api.ts');
const { useAuthStore } = await import('../store/useAuthStore.ts');
const { claimWakeRedirect, resetWakeRedirect } = await import('./wake-guard.ts');

const read = (relativePath) => readFileSync(new URL(relativePath, import.meta.url), 'utf8');
const wakePage = read('../app/waking-up/page.tsx');
const dashboardLayout = read('../app/(dashboard)/layout.tsx');
const overlay = read('../components/ui/ServerStatusOverlay.tsx');

function deferred() {
  let resolvePromise;
  const promise = new Promise((resolve) => {
    resolvePromise = resolve;
  });
  return { promise, resolve: resolvePromise };
}

function resetAuthStore() {
  useAuthStore.setState({
    token: null,
    user: null,
    isAuthenticated: false,
    sessionChecked: false,
    restoreReason: null,
  });
}

function authenticatedResponse() {
  return new Response(
    JSON.stringify({
      id: 'recovered-user',
      email: 'recovered@example.com',
      name: 'Recovered User',
      role: 'user',
    }),
    { status: 200, headers: { 'content-type': 'application/json' } },
  );
}

test('ordinary concurrent session restores remain single-flight', async () => {
  resetAuthStore();
  const originalFetch = globalThis.fetch;
  const response = deferred();
  let calls = 0;
  globalThis.fetch = () => {
    calls += 1;
    return response.promise;
  };

  try {
    const first = restoreSession();
    const second = restoreSession();
    assert.strictEqual(second, first);
    assert.equal(calls, 1);

    response.resolve(authenticatedResponse());
    assert.deepEqual(await first, { ok: true });
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test('an anonymous probe is a normal answer, not a failed request', async () => {
  resetAuthStore();
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async () =>
    new Response(JSON.stringify({ authenticated: false }), {
      status: 200,
      headers: { 'content-type': 'application/json' },
    });

  try {
    const outcome = await restoreSession();
    assert.deepEqual(outcome, { ok: false, reason: 'unauthorized' });
    const state = useAuthStore.getState();
    assert.equal(state.isAuthenticated, false);
    assert.equal(state.restoreReason, 'unauthorized');
    assert.equal(state.sessionChecked, true);
    // The BFF maps the upstream 401 to this explicit marker instead of
    // relaying a guaranteed console error.
    const route = read('../app/api/auth/me/route.ts');
    assert.match(route, /authenticated: false/);
    assert.match(route, /x-revora-auth/);
    assert.match(route, /response\.status === 401/);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test('forced recovery supersedes a late pre-recovery 502 without re-latching auth state', async () => {
  resetAuthStore();
  const originalFetch = globalThis.fetch;
  const staleResponse = deferred();
  let calls = 0;
  globalThis.fetch = () => {
    calls += 1;
    return calls === 1 ? staleResponse.promise : Promise.resolve(authenticatedResponse());
  };

  try {
    const staleRestore = restoreSession();
    const recoveredRestore = restoreSession({ force: true });
    assert.notStrictEqual(recoveredRestore, staleRestore);
    assert.equal(calls, 2, 'a forced restore must not reuse the stale request');

    assert.deepEqual(await recoveredRestore, { ok: true });
    assert.equal(useAuthStore.getState().isAuthenticated, true);
    assert.equal(useAuthStore.getState().restoreReason, null);

    staleResponse.resolve(
      new Response(JSON.stringify({ detail: 'upstream unavailable' }), {
        status: 502,
        headers: { 'content-type': 'application/json' },
      }),
    );
    assert.deepEqual(await staleRestore, { ok: false, reason: 'unreachable' });

    const state = useAuthStore.getState();
    assert.equal(state.isAuthenticated, true);
    assert.equal(state.sessionChecked, true);
    assert.equal(state.restoreReason, null);
    assert.equal(state.user?.email, 'recovered@example.com');
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test('a confirmed recovery resets the coordinated wake redirect claim', () => {
  resetWakeRedirect();
  assert.equal(claimWakeRedirect('/dashboard'), true);
  assert.equal(claimWakeRedirect('/dashboard'), false);
  resetWakeRedirect();
  assert.equal(claimWakeRedirect('/dashboard'), true);
  resetWakeRedirect();
});

test('waking-up clears the latch, forces a fresh restore, and has one dashboard exit', () => {
  const clearLatchAt = wakePage.indexOf('useAuthStore.setState({ restoreReason: null })');
  const forcedRestoreAt = wakePage.indexOf('await restoreSession({ force: true })');
  const successAt = wakePage.indexOf("if (outcome.ok)");
  assert.ok(clearLatchAt >= 0, 'recovery must clear the stale unreachable latch');
  assert.ok(forcedRestoreAt > clearLatchAt, 'the fresh restore must follow latch clearing');
  assert.ok(successAt > forcedRestoreAt, 'navigation must depend on the fresh restore outcome');
  assert.match(
    wakePage,
    /if \(outcome\.ok\) \{[\s\S]{0,240}?resetWakeRedirect\(\);[\s\S]{0,240}?setStatus\('alive'\);/,
  );
  assert.match(
    wakePage,
    /outcome\.reason === 'unreachable'[\s\S]{0,240}?setStatus\('waking'\);/,
  );
  assert.match(
    wakePage,
    /router\.replace\(`\/login\?reason=\$\{encodeURIComponent\(outcome\.reason\)\}`\);/,
  );
  assert.equal(
    (wakePage.match(/router\.replace\(redirect\)/g) ?? []).length,
    1,
    'only the confirmed alive state may navigate back to the dashboard',
  );
});

test('dashboard consumes an unreachable latch before redirecting to wake-up', () => {
  assert.match(
    dashboardLayout,
    /if \(restoreReason === 'unreachable'\) \{[\s\S]{0,320}?useAuthStore\.setState\(\{ restoreReason: null \}\);[\s\S]{0,240}?router\.replace\(`\/waking-up\?redirect=/,
  );
});

test('overlay cancels and replaces its recovery timer before declaring recovery', () => {
  assert.match(
    overlay,
    /const recoverTimerRef = useRef<ReturnType<typeof setTimeout> \| null>\(null\);/,
  );
  assert.match(
    overlay,
    /if \(recoverTimerRef\.current\) clearTimeout\(recoverTimerRef\.current\);[\s\S]{0,160}?recoverTimerRef\.current = setTimeout\(/,
  );
  assert.match(
    overlay,
    /recoverTimerRef\.current = null;[\s\S]{0,100}?resetWakeRedirect\(\);[\s\S]{0,100}?setServerState\('alive'\);/,
  );
  assert.match(
    overlay,
    /return \(\) => \{[\s\S]{0,320}?clearTimeout\(recoverTimerRef\.current\);[\s\S]{0,120}?recoverTimerRef\.current = null;/,
  );
  const cancellationStart = overlay.indexOf('let cancelled = false;');
  const cancellationGuard = overlay.indexOf('if (cancelled) return;', cancellationStart);
  const cancellationCleanup = overlay.indexOf('cancelled = true;', cancellationGuard);
  assert.ok(cancellationStart >= 0, 'the effect must track cleanup');
  assert.ok(cancellationGuard > cancellationStart, 'late health responses must be ignored');
  assert.ok(cancellationCleanup > cancellationGuard, 'cleanup must invalidate in-flight health work');
});

test('landing and docs stay reachable while the backend is unreachable', () => {
  // The overlay's public-content exemption covers / and /docs (with
  // subpaths) through the same isExcluded gate that suppresses both the
  // initial wake redirect and the down overlay.
  assert.match(overlay, /function isPublicContentPath\(pathname: string \| null\): boolean \{/);
  assert.match(overlay, /path === '\/' \|\| path === '\/docs' \|\| path\.startsWith\('\/docs\/'\)/);
  assert.match(overlay, /const isExcluded =\s*\n?\s*isPublicContentPath\(pathname\) \|\|/);
  // The rest of the wake behavior is unchanged: other routes still redirect
  // to waking-up on the initial failed probe.
  assert.match(overlay, /router\.replace\(`\/waking-up\?redirect=\$\{encodeURIComponent\(pathname\)\}`\)/);
});

test('waking-up offers Back to Website and Documentation escape hatches', () => {
  assert.match(wakePage, /<Link\s*\n?\s*href="\/"/);
  assert.match(wakePage, /Back to Website/);
  assert.match(wakePage, /href=\{DOCS_URL\}/);
  assert.match(wakePage, />\s*\n?\s*Documentation\s*\n?\s*</);
  // Centered hero action group beneath the Attempt pill (via the meadow
  // heroActions slot), not top-corner overlay buttons.
  assert.match(wakePage, /heroActions=\{/);
  assert.match(wakePage, /mt-5 flex flex-wrap items-center justify-center gap-2\.5 sm:mt-6 sm:gap-3/);
  assert.doesNotMatch(wakePage, /absolute inset-x-0 top-0/);
});
