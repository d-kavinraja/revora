import { readdirSync, readFileSync } from 'node:fs';
import { test } from 'node:test';
import assert from 'node:assert/strict';

const read = (path) => readFileSync(new URL(path, import.meta.url), 'utf8');

const css = () => read('../app/globals.css');

/**
 * The docs shell keeps its own `--docs-*` palette so documentation never
 * inherits the app's indigo/slate tokens. These tests pin the palette to
 * WCAG AA: text >= 4.5:1, UI boundaries and focus rings >= 3:1, in both
 * themes. The numbers live here (not only in a screenshot) so a token edit
 * cannot silently regress contrast.
 */
function docsTokens() {
  const light = {};
  const dark = {};
  for (const block of css().matchAll(/(^|\n)(:root(?:\.dark)?)\s*\{([\s\S]*?)\n\}/g)) {
    const target = block[2] === ':root.dark' ? dark : light;
    for (const decl of block[3].matchAll(/(--docs-[a-z0-9-]+):\s*(#[0-9a-fA-F]{6})\b/g)) {
      target[decl[1]] = decl[2].toLowerCase();
    }
  }
  return { light, dark };
}

const { light, dark } = docsTokens();

function channel(value) {
  const ratio = value / 255;
  return ratio <= 0.03928 ? ratio / 12.92 : ((ratio + 0.055) / 1.055) ** 2.4;
}

function luminance(hex) {
  const n = Number.parseInt(hex.slice(1), 16);
  return (
    0.2126 * channel((n >> 16) & 255) +
    0.7152 * channel((n >> 8) & 255) +
    0.0722 * channel(n & 255)
  );
}

function contrast(fg, bg) {
  const a = luminance(fg);
  const b = luminance(bg);
  const [high, low] = a > b ? [a, b] : [b, a];
  return (high + 0.05) / (low + 0.05);
}

/** [label, foreground token, background token, minimum ratio] */
const PAIRS = [
  ['body copy', '--docs-fg', '--docs-bg', 4.5],
  ['body copy on card', '--docs-fg', '--docs-surface', 4.5],
  ['body copy on raised surface', '--docs-fg', '--docs-surface-2', 4.5],
  ['muted text', '--docs-muted', '--docs-bg', 4.5],
  ['muted text on card', '--docs-muted', '--docs-surface', 4.5],
  ['muted text on raised surface', '--docs-muted', '--docs-surface-2', 4.5],
  ['link text', '--docs-accent', '--docs-bg', 4.5],
  ['link text on card', '--docs-accent', '--docs-surface', 4.5],
  ['active link', '--docs-accent', '--docs-accent-soft', 4.5],
  ['primary button label', '--docs-accent-fg', '--docs-accent-solid', 4.5],
  ['primary button label, hover', '--docs-accent-fg', '--docs-accent-solid-hover', 4.5],
  ['input boundary', '--docs-border-strong', '--docs-surface', 3],
  ['input boundary on page', '--docs-border-strong', '--docs-bg', 3],
  ['focus ring', '--docs-ring', '--docs-bg', 3],
  ['focus ring on card', '--docs-ring', '--docs-surface', 3],
  ['code text', '--docs-code-fg', '--docs-code-bg', 4.5],
  ['code text in header', '--docs-code-fg', '--docs-code-header', 4.5],
  ['copy button label', '--docs-muted', '--docs-code-header', 4.5],
  ['syntax comment', '--docs-tok-comment', '--docs-code-bg', 4.5],
  ['syntax command', '--docs-tok-command', '--docs-code-bg', 4.5],
  ['syntax string', '--docs-tok-string', '--docs-code-bg', 4.5],
  ['syntax path', '--docs-tok-path', '--docs-code-bg', 4.5],
  ['syntax flag', '--docs-tok-flag', '--docs-code-bg', 4.5],
  ['syntax number', '--docs-tok-number', '--docs-code-bg', 4.5],
];

for (const kind of ['info', 'tip', 'warn', 'important']) {
  PAIRS.push(
    [`${kind} callout title`, `--docs-callout-${kind}-title`, `--docs-callout-${kind}-bg`, 4.5],
    [`${kind} callout text`, `--docs-callout-${kind}-text`, `--docs-callout-${kind}-bg`, 4.5],
    [`${kind} callout edge`, `--docs-callout-${kind}-border`, `--docs-callout-${kind}-bg`, 3],
  );
}

test('the docs palette defines every role in both themes', () => {
  const lightKeys = Object.keys(light).sort();
  const darkKeys = Object.keys(dark).sort();
  assert.ok(lightKeys.length > 30, 'the docs token layer exists in globals.css');
  assert.deepEqual(darkKeys, lightKeys, 'dark theme overrides exactly the light token set');
  for (const token of lightKeys) {
    assert.match(light[token], /^#[0-9a-f]{6}$/, `${token} is a literal hex colour`);
    assert.match(dark[token], /^#[0-9a-f]{6}$/, `${token} (dark) is a literal hex colour`);
  }
});

test('docs colour pairs meet WCAG AA in light and dark', () => {
  const failures = [];
  for (const [themeName, tokens] of [
    ['light', light],
    ['dark', dark],
  ]) {
    for (const [label, fgToken, bgToken, min] of PAIRS) {
      const fg = tokens[fgToken];
      const bg = tokens[bgToken];
      assert.ok(fg, `${themeName}: ${fgToken} is defined`);
      assert.ok(bg, `${themeName}: ${bgToken} is defined`);
      const value = contrast(fg, bg);
      if (value < min) {
        failures.push(
          `${themeName} ${label}: ${fg} on ${bg} = ${value.toFixed(2)}:1 (needs ${min}:1)`,
        );
      }
    }
  }
  assert.deepEqual(failures, [], failures.join('\n'));
});

test('the docs shell remaps every Tailwind colour token to the docs palette', () => {
  const shell = /\.docs-shell\s*\{([\s\S]*?)\n\}/.exec(css())?.[1] ?? '';
  for (const [prop, token] of [
    ['background', '--docs-bg'],
    ['foreground', '--docs-fg'],
    ['card', '--docs-surface'],
    ['muted', '--docs-surface-2'],
    ['muted-foreground', '--docs-muted'],
    ['border', '--docs-border'],
    ['ring', '--docs-ring'],
    ['brand', '--docs-accent'],
    ['brand-solid', '--docs-accent-solid'],
  ]) {
    assert.match(shell, new RegExp(`--${prop}:\\s*var\\(${token}\\)`), `--${prop} reads ${token}`);
  }
});

test('theme-color meta and the boot script agree with the docs background', () => {
  const layout = read('../app/layout.tsx');
  // Docs pages paint the docs canvas; every other route keeps the app canvas.
  assert.match(
    layout,
    new RegExp(`\\{\\s*light:\\s*"${light['--docs-bg']}",\\s*dark:\\s*"${dark['--docs-bg']}"\\s*\\}`),
  );
  assert.match(layout, /\{ media: "\(prefers-color-scheme: light\)", color: "#[0-9a-f]{6}" \}/);
  assert.match(layout, /\{ media: "\(prefers-color-scheme: dark\)", color: "#[0-9a-f]{6}" \}/);
  // The boot script rewrites the meta after resolving the stored theme, so the
  // browser chrome follows the toggle rather than only the OS preference.
  assert.match(layout, /meta\[name="theme-color"\]/);
});

test('docs components carry no literal colours', () => {
  const components = readdirSync(new URL('../components/docs/', import.meta.url))
    .filter((file) => file.endsWith('.tsx'))
    .map((file) => [`components/docs/${file}`, read(`../components/docs/${file}`)]);
  const pages = [
    ['app/docs/layout.tsx', read('../app/docs/layout.tsx')],
    ['app/docs/page.tsx', read('../app/docs/page.tsx')],
    ['app/docs/[slug]/page.tsx', read('../app/docs/[slug]/page.tsx')],
  ];
  const offenders = [...components, ...pages].flatMap(([file, source]) =>
    [...source.matchAll(/#[0-9a-fA-F]{3,8}\b/g)].map((m) => `${file}: ${m[0]}`),
  );
  assert.deepEqual(offenders, [], `hard-coded colours: ${offenders.join(', ')}`);
});
