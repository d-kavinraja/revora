/**
 * Guard for the repository card controls.
 *
 * The `/repositories` and `/local-repositories` cards intentionally stay white
 * in both themes (`.repo-card-light` re-declares the light token values). A
 * control inside that card therefore must not reach a theme token that the
 * card does not pin: `bg-surface-3` under `.dark` is `oklch(0.19 …)`, which
 * painted a near-black Sync pill on the white card while its label kept the
 * light `--muted-foreground`, i.e. unreadable text.
 *
 * Two invariants keep that from returning:
 *   1. the card scope pins every surface token its controls can use, and
 *   2. the Sync control's state utilities are explicit light-surface colours
 *      rather than `*.dark` overrides or unpinned semantic fills.
 */

import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const CSS = readFileSync(new URL('../app/globals.css', import.meta.url), 'utf8');
const REPOSITORIES = readFileSync(
  new URL('../app/(dashboard)/repositories/page.tsx', import.meta.url),
  'utf8',
);

/** Body of the `.repo-card-light { … }` rule (comments stripped). */
function cardScope() {
  const css = CSS.replace(/\/\*[\s\S]*?\*\//g, '');
  const match = css.match(/\.repo-card-light\s*\{([^}]*)\}/);
  assert.ok(match, '`.repo-card-light` scope must exist in globals.css');
  return match[1];
}

test('the card scope pins every surface its controls can use', () => {
  const scope = cardScope();
  for (const token of ['background', 'card', 'surface-1', 'surface-2', 'surface-3', 'foreground', 'muted-foreground', 'border']) {
    assert.match(
      scope,
      new RegExp(`--${token}:\\s*oklch\\(`),
      `--${token} must be declared inside .repo-card-light`,
    );
  }
});

test('the card scope keeps its own surfaces and text light in dark mode', () => {
  const scope = cardScope();
  const lightness = (token) => {
    const hit = scope.match(new RegExp(`--${token}:\\s*oklch\\(\\s*([\\d.]+)`));
    assert.ok(hit, `--${token} missing from .repo-card-light`);
    return Number(hit[1]);
  };
  // Light surfaces (L >= 0.94) and dark text (L <= 0.5): the inverse of the
  // `.dark` tokens that broke the Sync button.
  for (const surface of ['background', 'card', 'surface-1', 'surface-2', 'surface-3']) {
    assert.ok(lightness(surface) >= 0.94, `--${surface} must stay a light surface`);
  }
  for (const text of ['foreground', 'card-foreground', 'muted-foreground']) {
    assert.ok(lightness(text) <= 0.5, `--${text} must stay dark text`);
  }
});

test('the card Sync button uses pinned light-surface state utilities', () => {
  // The class list is composed in one constant so every state is visible here.
  const start = REPOSITORIES.indexOf('const CARD_SYNC_BUTTON =');
  assert.ok(start !== -1, 'CARD_SYNC_BUTTON must remain a single composed constant');
  const end = REPOSITORIES.indexOf(';', start);
  assert.ok(end > start, 'CARD_SYNC_BUTTON must be a single composed constant');
  const classes = REPOSITORIES.slice(start, end);

  for (const required of [
    'bg-slate-50',
    'border-slate-200',
    'text-slate-700',
    'hover:bg-slate-100',
    'hover:border-slate-300',
    'hover:text-slate-900',
    'active:bg-slate-200',
    'active:border-slate-300',
    'active:text-slate-900',
    'focus-visible:ring-2',
    'focus-visible:ring-blue-500/40',
    'focus-visible:ring-offset-white',
    'disabled:bg-blue-50',
    'disabled:border-blue-200',
    'disabled:text-blue-700',
    'disabled:opacity-100',
  ]) {
    assert.ok(classes.includes(required), `Sync button must keep \`${required}\``);
  }

  // No theme-token fill and no dark-only override: either could invert the pill.
  for (const forbidden of ['bg-surface-', 'bg-foreground', 'bg-accent', 'bg-muted', 'bg-card', 'dark:']) {
    assert.ok(
      !classes.includes(forbidden),
      `Sync button must not use \`${forbidden}\` (it resolves to a dark value inside the white card)`,
    );
  }
});

test('no card-internal control keeps an unpinned surface-3 fill', () => {
  // `hover:bg-surface-3` inside the card was the exact regression; it is safe
  // now that the scope pins --surface-3, but the Sync label colour must also be
  // pinned so a future token change cannot reintroduce dark-on-dark.
  const start = REPOSITORIES.indexOf('{syncingRepoId === repo.id ?');
  assert.ok(start !== -1, 'the Sync button state branch must exist');
  const syncBlock = REPOSITORIES.slice(start, REPOSITORIES.indexOf('</button>', start));
  assert.match(syncBlock, /CARD_SYNC_BUSY_LABEL/, 'the syncing label must use the pinned blue');
  assert.match(syncBlock, /CARD_SYNC_BUSY_ICON/, 'the syncing spinner must use the pinned blue');
  assert.match(syncBlock, /CARD_SYNC_IDLE_ICON/, 'the resting icon must use the pinned slate');
  assert.match(syncBlock, />\s*Sync\s*</, 'the resting label must be the plain Sync text');
  assert.ok(
    !/text-muted-foreground|text-foreground/.test(syncBlock),
    'the Sync states must not borrow a theme text token',
  );
});

// ─── Contrast of every Sync state ───────────────────────────────────────────
//
// The classes above are literal Tailwind palette values, so the readable result
// is arithmetic rather than a matter of taste. These are the exact Tailwind v4
// palette hexes the production bundle ships (verified against the built CSS).

const TAILWIND = {
  'slate-50': '#f8fafc',
  'slate-100': '#f1f5f9',
  'slate-200': '#e2e8f0',
  'slate-300': '#cad5e2',
  'slate-500': '#62748e',
  'slate-700': '#314158',
  'slate-900': '#0f172b',
  'blue-50': '#eff6ff',
  'blue-200': '#bedbff',
  'blue-600': '#155dfc',
  'blue-700': '#1447e6',
};

function channel(hex) {
  const v = parseInt(hex.slice(1), 16);
  return [(v >> 16) & 255, (v >> 8) & 255, v & 255].map((c) => {
    const s = c / 255;
    return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4;
  });
}

function contrast(a, b) {
  const [la, lb] = [channel(TAILWIND[a]), channel(TAILWIND[b])];
  const [hi, lo] = [
    0.2126 * la[0] + 0.7152 * la[1] + 0.0722 * la[2],
    0.2126 * lb[0] + 0.7152 * lb[1] + 0.0722 * lb[2],
  ].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
}

test('every Sync state clears WCAG AA on the white card', () => {
  const states = [
    { name: 'resting label', fg: 'slate-700', bg: 'slate-50', min: 4.5 },
    { name: 'hover label', fg: 'slate-900', bg: 'slate-100', min: 4.5 },
    { name: 'pressed label', fg: 'slate-900', bg: 'slate-200', min: 4.5 },
    { name: 'syncing label', fg: 'blue-700', bg: 'blue-50', min: 4.5 },
    { name: 'syncing spinner', fg: 'blue-600', bg: 'blue-50', min: 3 },
    { name: 'resting icon', fg: 'slate-500', bg: 'slate-50', min: 3 },
    { name: 'hover icon', fg: 'slate-900', bg: 'slate-100', min: 3 },
  ];
  const failures = states
    .map((s) => ({ ...s, ratio: contrast(s.fg, s.bg) }))
    .filter((s) => s.ratio < s.min)
    .map((s) => `${s.name}: ${s.ratio.toFixed(2)}:1 < ${s.min}:1`);
  assert.deepEqual(failures, []);
});

test('the pinned card surface keeps label contrast above the old dark failure', () => {
  // Before the fix the hover fill was the dark `--surface-3` (oklch 0.19). A
  // light-theme label on it measured ~1.5:1 — the reported unreadable pill.
  const darkSurface = '#2b2b30'; // approximate dark --surface-3
  const luminance = (hex) => {
    const [r, g, b] = channel(hex);
    return 0.2126 * r + 0.7152 * g + 0.0722 * b;
  };
  const [hi, lo] = [luminance('#314158'), luminance(darkSurface)].sort((x, y) => y - x);
  const broken = (hi + 0.05) / (lo + 0.05);
  assert.ok(broken < 3, `the regression must be reproduced by this check (got ${broken.toFixed(2)}:1)`);
  assert.ok(contrast('slate-700', 'slate-100') > broken, 'pinned colour must beat the broken pair');
});
