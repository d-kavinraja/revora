import { defineConfig } from '@playwright/test';

/**
 * Browser e2e for the bloom landing (`/`), focused on the pinned "How it
 * works" (#loop) step gate. Reuses the dev server on :3000 when it is already
 * running; starts `next dev` otherwise.
 */
export default defineConfig({
  testDir: './e2e',
  timeout: 120_000,
  expect: { timeout: 15_000 },
  fullyParallel: false,
  workers: 1,
  reporter: [['list']],
  use: {
    baseURL: 'http://localhost:3000',
    viewport: { width: 1440, height: 789 },
    // Lenis + GSAP need real (unthrottled) rAF.
    launchOptions: { args: ['--disable-renderer-backgrounding'] },
  },
  webServer: {
    command: 'npm run dev',
    url: 'http://localhost:3000',
    reuseExistingServer: true,
    timeout: 120_000,
  },
});
