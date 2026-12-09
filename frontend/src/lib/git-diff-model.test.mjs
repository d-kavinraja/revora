import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import assert from 'node:assert/strict';

import {
  alignHunkForSplit,
  diffLanguage,
  DIFF_VIEW_STORAGE_KEY,
  fileDisplayPath,
  fileStatusLabel,
  fileStatusTone,
  isRenamedFile,
  parseViewMode,
  persistViewMode,
  readStoredViewMode,
  resolveViewMode,
  SPLIT_MIN_WIDTH,
  statBarWidths,
} from './git-diff-model.ts';

const read = (path) => readFileSync(new URL(path, import.meta.url), 'utf8');

function file(overrides = {}) {
  return {
    path: 'src/app.ts',
    old_path: null,
    new_path: null,
    status: 'modified',
    insertions: 3,
    deletions: 1,
    binary: false,
    too_large: false,
    language: 'typescript',
    hunks: [],
    ...overrides,
  };
}

function line(type, oldNumber, newNumber, content) {
  return {
    type,
    content,
    old_line_number: oldNumber,
    new_line_number: newNumber,
  };
}

function memoryStorage(initial = {}) {
  const values = { ...initial };
  return {
    values,
    getItem: (key) => (key in values ? values[key] : null),
    setItem: (key, value) => {
      values[key] = value;
    },
  };
}

test('view mode defaults to unified and only remembers a valid split choice', () => {
  assert.equal(parseViewMode(undefined), 'unified');
  assert.equal(parseViewMode(null), 'unified');
  assert.equal(parseViewMode('sideways'), 'unified');
  assert.equal(parseViewMode('split'), 'split');

  assert.equal(readStoredViewMode(memoryStorage()), 'unified');
  assert.equal(readStoredViewMode(memoryStorage({ [DIFF_VIEW_STORAGE_KEY]: 'split' })), 'split');
  assert.equal(
    readStoredViewMode({
      getItem: () => {
        throw new Error('blocked');
      },
    }),
    'unified',
  );
});

test('choosing a mode persists it for the next visit', () => {
  const storage = memoryStorage();
  persistViewMode('split', storage);
  assert.equal(storage.values[DIFF_VIEW_STORAGE_KEY], 'split');
  assert.equal(readStoredViewMode(storage), 'split');

  // A blocked storage backend must not throw.
  assert.doesNotThrow(() =>
    persistViewMode('unified', { getItem: () => null, setItem: () => {
      throw new Error('quota');
    } }),
  );
});

test('split view falls back to unified below 768px', () => {
  assert.equal(SPLIT_MIN_WIDTH, 768);
  assert.equal(resolveViewMode('split', 1024), 'split');
  assert.equal(resolveViewMode('split', 768), 'split');
  assert.equal(resolveViewMode('split', 767), 'unified');
  assert.equal(resolveViewMode('split', 375), 'unified');
  assert.equal(resolveViewMode('unified', 1440), 'unified');
});

test('split alignment pairs removed and added lines and keeps both line numbers', () => {
  const lines = [
    line('context', 10, 10, 'keep'),
    line('removed', 11, null, 'old a'),
    line('removed', 12, null, 'old b'),
    line('added', null, 11, 'new a'),
    line('context', 13, 12, 'tail'),
    line('added', null, 13, 'new only'),
  ];

  const rows = alignHunkForSplit(lines);
  assert.equal(rows.length, 5);

  assert.equal(rows[0].old.content, 'keep');
  assert.equal(rows[0].new.content, 'keep');

  assert.equal(rows[1].old.content, 'old a');
  assert.equal(rows[1].new.content, 'new a');
  assert.equal(rows[1].old.old_line_number, 11);
  assert.equal(rows[1].new.new_line_number, 11);

  assert.equal(rows[2].old.content, 'old b');
  assert.equal(rows[2].new, null);
  assert.equal(rows[2].old.old_line_number, 12);

  assert.equal(rows[3].old.content, 'tail');
  assert.equal(rows[3].new.content, 'tail');
  assert.equal(rows[3].old.old_line_number, 13);
  assert.equal(rows[3].new.new_line_number, 12);

  assert.equal(rows[4].old, null);
  assert.equal(rows[4].new.content, 'new only');
  assert.equal(rows[4].new.new_line_number, 13);
});

test('split alignment handles added-only and removed-only runs', () => {
  const addedOnly = alignHunkForSplit([line('added', null, 1, 'a'), line('added', null, 2, 'b')]);
  assert.equal(addedOnly.length, 2);
  assert.ok(addedOnly.every((row) => row.old === null));

  const removedOnly = alignHunkForSplit([line('removed', 4, null, 'gone')]);
  assert.equal(removedOnly.length, 1);
  assert.equal(removedOnly[0].new, null);
  assert.equal(removedOnly[0].old.old_line_number, 4);
});

test('renamed files display old and new paths, other files the current path', () => {
  const renamed = file({ status: 'renamed', old_path: 'src/old.ts', new_path: 'src/new.ts' });
  assert.equal(isRenamedFile(renamed), true);
  assert.equal(fileStatusLabel(renamed), 'Renamed');
  assert.equal(fileDisplayPath(renamed), 'src/new.ts');

  assert.equal(isRenamedFile(file({ status: 'renamed', old_path: 'x', new_path: 'x' })), false);
  assert.equal(fileDisplayPath(file({ path: null, old_path: 'src/only.ts', new_path: null })), 'src/only.ts');
});

test('status badges cover added, deleted, renamed and binary with theme tokens', () => {
  assert.equal(fileStatusLabel(file({ status: 'added' })), 'Added');
  assert.equal(fileStatusLabel(file({ status: 'deleted' })), 'Deleted');
  assert.equal(fileStatusLabel(file({ binary: true })), 'Binary');
  assert.equal(fileStatusLabel(file({ status: 'binary' })), 'Binary');

  assert.match(fileStatusTone(file({ status: 'added' })), /bg-success\/10/);
  assert.match(fileStatusTone(file({ status: 'deleted' })), /bg-error\/10/);
  assert.match(fileStatusTone(file({ status: 'renamed' })), /bg-warning\/15/);
  assert.match(fileStatusTone(file({ binary: true })), /bg-surface-3/);
});

test('stat bar percentages always total one hundred', () => {
  assert.deepEqual(statBarWidths(3, 1), { added: 75, removed: 25 });
  assert.deepEqual(statBarWidths(0, 0), { added: 0, removed: 0 });
  assert.deepEqual(statBarWidths(1, 2), { added: 33, removed: 67 });
  assert.deepEqual(statBarWidths(-1, -1), { added: 0, removed: 0 });
});

test('file language is derived from the extension without extra git reads', () => {
  assert.equal(diffLanguage(file({ language: 'typescript' })), 'typescript');
  assert.equal(diffLanguage(file({ language: null, new_path: 'src/main.py' })), 'python');
  assert.equal(diffLanguage(file({ language: null, new_path: 'Dockerfile' })), 'dockerfile');
  assert.equal(diffLanguage(file({ language: null, new_path: 'LICENSE' })), 'plaintext');
});

test('the viewer keeps the structured row renderer and does not parse raw diffs', () => {
  const source = read('../components/shared/git-diff-viewer.tsx');
  assert.match(source, /alignHunkForSplit/);
  assert.match(source, /data-diff-unified/);
  assert.match(source, /data-diff-split/);
  // Split view is two independent, horizontally scrollable panes so a long
  // line on one side can never push the other side's line numbers.
  assert.match(source, /w-1\/2 min-w-0 overflow-x-auto/);
  assert.doesNotMatch(source, /DiffEditor/);
  assert.doesNotMatch(source, /diff --git/);
  assert.doesNotMatch(source, /parseDiff/);
});

test('the toggle is persisted and defaults to unified', () => {
  const source = read('../components/shared/git-diff-viewer.tsx');
  assert.match(source, /serverViewModeSnapshot\(\): DiffViewMode \{\s*return 'unified';/);
  assert.match(source, /readStoredViewMode\(window\.localStorage\)/);
  assert.match(source, /persistViewMode\(mode, window\.localStorage\)/);
  assert.match(source, /resolveViewMode/);
});

test('file header shows rename arrow, status, stats, mini bar and copy path', () => {
  const source = read('../components/shared/git-diff-viewer.tsx');
  assert.match(source, /isRenamedFile\(selected\)/);
  assert.match(source, /ArrowRight/);
  assert.match(source, /fileStatusLabel\(selected\)/);
  assert.match(source, /fileStatusTone\(selected\)/);
  assert.match(source, /statBarWidths/);
  assert.match(source, /Copy path/);
  assert.match(source, /Copy file path/);
});

test('binary and too-large placeholders stay per file', () => {
  const source = read('../components/shared/git-diff-viewer.tsx');
  assert.match(source, /selected\.binary/);
  assert.match(source, /Binary file/);
  assert.match(source, /selected\.too_large/);
  assert.match(source, /File diff too large/);
  assert.match(source, /500 KB limit/);
});

test('diff viewer styling uses theme tokens only', () => {
  const sources = [
    read('../components/shared/git-diff-viewer.tsx'),
    read('./git-diff-model.ts'),
    read('./git-diff-colorize.ts'),
  ].join('\n');

  const forbidden = [
    { label: 'hex colour', pattern: /#[0-9a-fA-F]{3,8}\b/ },
    { label: 'rgb()', pattern: /\brgba?\(/ },
    { label: 'bg-white', pattern: /\bbg-white\b/ },
    { label: 'bg-black', pattern: /\bbg-black\b/ },
    { label: 'text-black', pattern: /\btext-black\b/ },
    { label: 'slate palette', pattern: /\bslate-[0-9]{2,3}\b/ },
    { label: 'gray palette', pattern: /\bgray-[0-9]{2,3}\b/ },
    { label: 'zinc palette', pattern: /\bzinc-[0-9]{2,3}\b/ },
    { label: 'neutral palette', pattern: /\bneutral-[0-9]{2,3}\b/ },
    { label: 'stone palette', pattern: /\bstone-[0-9]{2,3}\b/ },
  ];

  for (const rule of forbidden) {
    assert.doesNotMatch(sources, rule.pattern, `diff viewer must not contain ${rule.label}`);
  }

  assert.match(sources, /border-border/);
  assert.match(sources, /bg-surface-1/);
  assert.match(sources, /text-muted-foreground/);
});

test('syntax highlighting is Monaco colorize only, loaded lazily', () => {
  const colorizer = read('./git-diff-colorize.ts');
  const viewer = read('../components/shared/git-diff-viewer.tsx');

  assert.match(colorizer, /monaco\.editor\.colorize/);
  assert.match(colorizer, /import\('monaco-editor'\)/);
  assert.doesNotMatch(colorizer, /DiffEditor/);
  assert.doesNotMatch(viewer, /import\s+.*monaco-editor/);
});
