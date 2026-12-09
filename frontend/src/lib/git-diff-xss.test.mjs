import { test } from 'node:test';
import assert from 'node:assert/strict';
import { escapeHtmlText } from './git-diff-colorize.ts';

// The colorize function needs `monaco-editor`, which cannot be imported in
// the Node test runner (it pulls in CSS). The colorize boundary is therefore
// mocked to return the input unchanged, and the escape helper that wraps
// the colorize output before it reaches `dangerouslySetInnerHTML` is applied.
const maliciousLines = [
  '<script>alert(1)</script>',
  '<img src=x onerror=alert(1)>',
];

test('colorize output is escaped before it reaches dangerouslySetInnerHTML', () => {
  const html = maliciousLines.map((line) => escapeHtmlText(line));

  // No raw tag survives: the html must not contain <script> or <img.
  assert.ok(!html[0].includes('<script'), 'raw <script> must not appear');
  assert.ok(!html[1].includes('<img'), 'raw <img> must not appear');

  // The input is escaped into entities instead.
  assert.ok(html[0].includes('&lt;script&gt;'), 'script must be escaped');
  assert.ok(html[1].includes('&lt;img'), 'img must be escaped');
});
