/**
 * Guard for the muted-text token.
 *
 * `.dark` `--muted-foreground` used to be `oklch(0.55 0 0)`, which measures
 * 4.15:1 on `--surface-1` and 4.00:1 on `--surface-2` — below the 4.5:1 AA
 * floor for normal text. Phase C.1 raised it to `oklch(0.58 0 0)`. This test
 * re-derives the ratios from the shipped CSS so the token cannot regress.
 *
 * Pure Node: reads `globals.css`, converts OKLCH to linear sRGB, applies the
 * WCAG relative-luminance formula.
 */

import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const CSS = readFileSync(new URL('../app/globals.css', import.meta.url), 'utf8');
const MIN_RATIO = 4.5;

function oklchToLinear(value) {
  const match = value.match(/oklch\(\s*([\d.]+)\s+([\d.]+)\s+([\d.]+)\s*\)/);
  assert.ok(match, `unsupported colour value: ${value}`);
  const [L, C, H] = match.slice(1, 4).map(Number);
  const a = C * Math.cos((H * Math.PI) / 180);
  const b = C * Math.sin((H * Math.PI) / 180);
  const l = (L + 0.3963377774 * a + 0.2158037573 * b) ** 3;
  const m = (L - 0.1055613458 * a - 0.0638541728 * b) ** 3;
  const s = (L - 0.0894841775 * a - 1.291485548 * b) ** 3;
  const clamp = (v) => Math.min(1, Math.max(0, v));
  return [
    clamp(4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s),
    clamp(-1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s),
    clamp(-0.0041960863 * l - 0.7034186147 * m + 1.707614701 * s),
  ];
}

function luminance(linear) {
  return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2];
}

function contrast(a, b) {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
}

function token(body, name) {
  const hit = body.match(new RegExp(`--${name}:\\s*([^;]+);`));
  return hit ? hit[1].trim() : null;
}

/** Every CSS block that resolves --muted-foreground against a known surface. */
function mutedPairs() {
  const css = CSS.replace(/\/\*[\s\S]*?\*\//g, '');
  const pairs = [];
  for (const block of css.matchAll(/([^{}]+)\{([^{}]*)\}/g)) {
    const selector = block[1].trim();
    const body = block[2];
    const muted = token(body, 'muted-foreground');
    if (!muted || !muted.startsWith('oklch(')) continue;
    const surfaces = {
      background: token(body, 'background'),
      'surface-1': token(body, 'surface-1'),
      'surface-2': token(body, 'surface-2'),
    };
    for (const [name, value] of Object.entries(surfaces)) {
      if (!value || !value.startsWith('oklch(')) continue;
      pairs.push({ selector, muted, surface: name, value });
    }
  }
  return pairs;
}

test('every theme keeps muted text above the AA floor on its own surfaces', () => {
  const pairs = mutedPairs();
  // :root, .dark, .admin-light, .admin-dark, .repo-card-light (surfaces only).
  assert.ok(pairs.length >= 10, `expected theme pairs, got ${pairs.length}`);
  const failures = [];
  for (const pair of pairs) {
    const ratio = contrast(oklchToLinear(pair.muted), oklchToLinear(pair.value));
    if (ratio < MIN_RATIO) {
      failures.push(`${pair.selector} ${pair.muted} on --${pair.surface} = ${ratio.toFixed(2)}:1`);
    }
  }
  assert.deepEqual(failures, []);
});

test('the dark theme is the case that previously failed', () => {
  const dark = mutedPairs().filter((pair) => pair.selector === '.dark');
  assert.equal(dark.length, 3);
  for (const pair of dark) {
    const ratio = contrast(oklchToLinear(pair.muted), oklchToLinear(pair.value));
    // 0.55 measured 4.15:1 / 4.00:1; 0.58 measures 4.70:1 / 4.53:1.
    assert.ok(ratio >= 4.5, `.dark ${pair.muted} on --${pair.surface} = ${ratio.toFixed(2)}:1`);
    assert.ok(ratio < 5.5, 'muted text must stay visually subordinate to --foreground');
  }
});
