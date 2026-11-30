import { expect, test, type Page } from '@playwright/test';

/**
 * Acceptance criterion 1 for the #loop ("How it works") desktop step gate:
 * while the section is locked, its bounding top must be 0 ±1px, scrolling
 * down and up, slow and fast, at every supported desktop viewport.
 *
 * Run: npx playwright test e2e/loop-lock.spec.ts
 * Measurements-only (baseline) run: LOOP_LOCK_STRICT unset.
 * Hard assertions: LOOP_LOCK_STRICT=1.
 */

const VIEWPORTS: Array<[number, number]> = [
  [1280, 620],
  [1366, 657],
  [1440, 789],
  [1536, 730],
  [1920, 960],
  [2560, 1300],
];

const STRICT = process.env.LOOP_LOCK_STRICT === '1';

async function loopTop(page: Page): Promise<number> {
  return page.evaluate(() => {
    const el = document.querySelector('#loop');
    return el ? Math.round(el.getBoundingClientRect().top * 100) / 100 : Number.NaN;
  });
}

/** Repeated wheel batches in one direction until scrollY freezes (gate locked). */
async function wheelUntilLocked(page: Page, dir: 1 | -1, fast: boolean): Promise<number> {
  const seen: number[] = [];
  for (let i = 0; i < 80; i++) {
    await page.mouse.wheel(0, dir * (fast ? 1400 : 280));
    await page.waitForTimeout(fast ? 70 : 150);
    const y = await page.evaluate(() => window.scrollY);
    seen.push(y);
    const n = seen.length;
    if (n >= 3 && seen[n - 1] === seen[n - 2] && seen[n - 2] === seen[n - 3]) return y;
  }
  return seen[seen.length - 1] ?? -1;
}

/** Step through the gate one gesture at a time and confirm the pin holds. */
async function stepAndMeasure(page: Page, dir: 1 | -1): Promise<number> {
  const before = await page.evaluate(() => window.scrollY);
  await page.mouse.wheel(0, dir * 600);
  await page.waitForTimeout(1200); // longer than the gate's 0.85s step lock
  const after = await page.evaluate(() => window.scrollY);
  // While locked, a step must not change the scroll position at all.
  expect(Math.abs(after - before)).toBeLessThanOrEqual(1);
  return loopTop(page);
}

for (const [width, height] of VIEWPORTS) {
  test(`#loop locks at top=0 at ${width}x${height}`, async ({ page }) => {
    test.setTimeout(180_000);
    const results: Record<string, number | string> = { viewport: `${width}x${height}` };

    await page.setViewportSize({ width, height });
    // Keep the landing on-screen regardless of backend state: the root
    // ServerStatusOverlay redirects "/" to /waking-up on a failed health
    // probe, which would move #loop out of the document mid-test.
    await page.route('**/api/v1/health*', (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: '{"status":"ok"}' }),
    );
    await page.route('**/api/v1/platform/announcements*', (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: '[]' }),
    );
    await page.goto('/');
    await page.waitForFunction(
      () => !document.querySelector('.bloom')?.hasAttribute('data-intro'),
      undefined,
      { timeout: 45_000 },
    );
    await page.mouse.move(width / 2, height / 2);

    // ── Down, slow ────────────────────────────────────────────────────────
    await wheelUntilLocked(page, 1, false);
    results.topDownSlow = await loopTop(page);
    results.step2Down = await stepAndMeasure(page, 1);
    results.step3Down = await stepAndMeasure(page, 1);

    // ── Leave downward (gate release scrolls to #cta), return fast ───────
    // -- Leave downward (at step 3 one more gesture releases -> #cta), return fast
    await page.mouse.wheel(0, 900);
    await page.waitForTimeout(1800);
    await wheelUntilLocked(page, -1, true); // enters back at step 3
    results.topUpFast = await loopTop(page);

    // -- Leave upward: 3 -> 2 -> 1 -> release (-> #models), return fast down
    await page.mouse.wheel(0, -600);
    await page.waitForTimeout(1100); // step to 2
    await page.mouse.wheel(0, -600);
    await page.waitForTimeout(1800); // release at step 1 -> #models
    await wheelUntilLocked(page, 1, true); // re-enter downward
    results.topDownFast = await loopTop(page);

    // -- Walk to step 3, release downward, return slow
    await page.mouse.wheel(0, 600);
    await page.waitForTimeout(1100); // step to 2
    await page.mouse.wheel(0, 600);
    await page.waitForTimeout(1100); // step to 3
    await page.mouse.wheel(0, 600);
    await page.waitForTimeout(1800); // release -> #cta
    await wheelUntilLocked(page, -1, false); // enter back, slow
    results.topUpSlow = await loopTop(page);
    const tops = ['topDownSlow', 'step2Down', 'step3Down', 'topUpFast', 'topDownFast', 'topUpSlow'];
    const lines = tops.map((k) => `${k}=${results[k]}`);
    console.log(`[loop-lock] ${width}x${height}: ${lines.join('  ')}`);

    if (STRICT) {
      for (const key of tops) {
        const value = results[key];
        expect(typeof value, `${key} at ${width}x${height} is numeric`).toBe('number');
        expect(Math.abs(value as number), `${key} at ${width}x${height}`).toBeLessThanOrEqual(1);
      }
    }
  });
}
