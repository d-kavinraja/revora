import { test } from 'node:test';
import assert from 'node:assert/strict';

import {
  EMPTY_DRAFT,
  buildChanges,
  countChanges,
  describeProblems,
  filterVariables,
  formatBytes,
  groupVariables,
  hasDraftEdit,
  overrideExplanation,
  parseRepoRoots,
  problemsByKey,
  repoRootIssue,
  restartLines,
  serializeRepoRoots,
  sourceCounts,
  sourceLabel,
  stateLabel,
  validateDraftValue,
} from './env-config.ts';

function variable(overrides = {}) {
  return {
    key: 'API_BASE_URL',
    label: 'API base URL',
    description: 'Where the UI sends API calls.',
    group: 'Network',
    kind: 'str',
    in_template: true,
    required: false,
    secret: false,
    server_only: false,
    locked: false,
    locked_reason: null,
    deprecated: false,
    advanced: false,
    choices: [],
    minimum: null,
    maximum: null,
    default: null,
    present: true,
    configured: true,
    value: 'http://localhost:8000',
    masked: null,
    editable: true,
    source: 'environment file',
    process_override: false,
    override_managed: false,
    using_default: false,
    restart_scope: 'frontend',
    requires_rebuild: false,
    requires_manual_restart: false,
    ...overrides,
  };
}

const FILTER = { query: '', group: 'all', state: 'all', showAdvanced: true };

test('an untouched draft produces no changes', () => {
  assert.deepEqual(buildChanges([variable()], EMPTY_DRAFT), {});
  assert.equal(countChanges(buildChanges([variable()], EMPTY_DRAFT)), 0);
});

test('a changed non-secret value is sent once', () => {
  const changes = buildChanges([variable()], {
    values: { API_BASE_URL: 'https://revora.example' },
    cleared: {},
  });
  assert.deepEqual(changes, { API_BASE_URL: 'https://revora.example' });
});

test('retyping the same value is not a change', () => {
  const changes = buildChanges([variable()], {
    values: { API_BASE_URL: 'http://localhost:8000' },
    cleared: {},
  });
  assert.deepEqual(changes, {});
});

test('a blank secret field keeps the stored secret', () => {
  const secret = variable({
    key: 'GITHUB_WEBHOOK_SECRET',
    secret: true,
    value: null,
    masked: '••••••••',
  });
  assert.deepEqual(buildChanges([secret], EMPTY_DRAFT), {});
  assert.deepEqual(
    buildChanges([secret], { values: { GITHUB_WEBHOOK_SECRET: '' }, cleared: {} }),
    {},
  );
});

test('typing a new secret replaces it, clearing sends null', () => {
  const secret = variable({
    key: 'GITHUB_WEBHOOK_SECRET',
    secret: true,
    value: null,
    masked: '••••••••',
  });
  assert.deepEqual(
    buildChanges([secret], {
      values: { GITHUB_WEBHOOK_SECRET: 'new-secret' },
      cleared: {},
    }),
    { GITHUB_WEBHOOK_SECRET: 'new-secret' },
  );
  assert.deepEqual(
    buildChanges([secret], { values: {}, cleared: { GITHUB_WEBHOOK_SECRET: true } }),
    { GITHUB_WEBHOOK_SECRET: null },
  );
});

test('clearing an already-empty variable is not a change', () => {
  const empty = variable({ key: 'OPTIONAL_URL', configured: false, value: '' });
  assert.deepEqual(
    buildChanges([empty], { values: {}, cleared: { OPTIONAL_URL: true } }),
    {},
  );
});

test('locked variables are never editable', () => {
  const locked = variable({
    key: 'SECRET_KEY',
    locked: true,
    editable: false,
    value: null,
  });
  assert.deepEqual(
    buildChanges([locked], { values: { SECRET_KEY: 'hacked' }, cleared: {} }),
    {},
  );
});

test('secrets are masked by the server, never by the draft helper', () => {
  const secret = variable({ key: 'K', secret: true, value: null, masked: '••••••••' });
  assert.equal(secret.value, null);
  assert.equal(secret.masked, '••••••••');
  assert.equal(hasDraftEdit(secret, EMPTY_DRAFT), false);
});

test('filtering searches key, label, description and group', () => {
  const variables = [
    variable(),
    variable({
      key: 'REDIS_URL',
      label: 'Redis URL',
      description: 'Optional cache.',
      group: 'Storage',
    }),
  ];
  assert.equal(
    filterVariables(variables, { ...FILTER, query: 'redis' }, EMPTY_DRAFT).length,
    1,
  );
  assert.equal(
    filterVariables(variables, { ...FILTER, query: 'network' }, EMPTY_DRAFT).length,
    1,
  );
  assert.equal(
    filterVariables(variables, { ...FILTER, state: 'empty' }, EMPTY_DRAFT).length,
    0,
  );
});

test('advanced variables stay hidden until requested', () => {
  const advanced = variable({ key: 'TUNING', advanced: true });
  assert.equal(
    filterVariables([advanced], { ...FILTER, showAdvanced: false }, EMPTY_DRAFT).length,
    0,
  );
  assert.equal(
    filterVariables([advanced], { ...FILTER, showAdvanced: true }, EMPTY_DRAFT).length,
    1,
  );
});

test('changed filter follows the draft', () => {
  const variables = [variable()];
  const draft = { values: { API_BASE_URL: 'https://x' }, cleared: {} };
  assert.equal(
    filterVariables(variables, { ...FILTER, state: 'changed' }, draft).length,
    1,
  );
  assert.equal(
    filterVariables(variables, { ...FILTER, state: 'changed' }, EMPTY_DRAFT).length,
    0,
  );
});

test('grouping keeps declaration order', () => {
  const groups = groupVariables([
    variable({ key: 'A', group: 'One' }),
    variable({ key: 'B', group: 'Two' }),
    variable({ key: 'C', group: 'One' }),
  ]);
  assert.deepEqual(
    groups.map((entry) => [entry.group, entry.items.map((item) => item.key)]),
    [
      ['One', ['A', 'C']],
      ['Two', ['B']],
    ],
  );
});

test('state labels describe unsaved intent', () => {
  assert.equal(stateLabel(variable(), EMPTY_DRAFT), 'Configured');
  assert.equal(
    stateLabel(variable(), { values: { API_BASE_URL: 'x' }, cleared: {} }),
    'Edited',
  );
  assert.equal(
    stateLabel(variable(), { values: {}, cleared: { API_BASE_URL: true } }),
    'Will be cleared',
  );
  assert.equal(
    stateLabel(variable({ configured: false, value: '' }), EMPTY_DRAFT),
    'Empty',
  );
});

test('client validation matches the documented rules', () => {
  assert.equal(validateDraftValue(variable({ kind: 'int', minimum: 1, maximum: 3 }), '4'), 'Maximum is 3.');
  assert.equal(validateDraftValue(variable({ kind: 'int' }), '1.5'), 'Enter a whole number.');
  assert.equal(validateDraftValue(variable({ kind: 'boolean' }), 'yes'), 'Use true or false.');
  assert.equal(
    validateDraftValue(variable({ choices: ['local', 'cloud'] }), 'remote'),
    'Choose one of: local, cloud.',
  );
  assert.equal(validateDraftValue(variable(), 'line\nbreak'), 'Values cannot contain line breaks.');
  assert.equal(validateDraftValue(variable(), ''), null);
});

test('restart lines explain rebuilds and manual restarts', () => {
  assert.deepEqual(restartLines(null), []);
  const lines = restartLines({
    target: 'frontend',
    needs_backend_restart: false,
    needs_frontend_restart: true,
    needs_frontend_rebuild: true,
    manual: true,
    summary: '',
  });
  assert.equal(lines.length, 3);
  assert.match(lines[1], /NEXT_PUBLIC_/);
});

test('file sizes are human readable', () => {
  assert.equal(formatBytes(512), '512 B');
  assert.equal(formatBytes(2048), '2.0 KB');
  assert.equal(formatBytes(3 * 1024 * 1024), '3.0 MB');
});

test('source labels distinguish file, process override and default', () => {
  assert.equal(
    sourceLabel(variable(), 'backend/.env'),
    'Environment file (backend/.env)',
  );
  assert.equal(
    sourceLabel(
      variable({ process_override: true, source: 'process environment', value: '9' }),
      'backend/.env',
    ),
    'Process environment (overrides the file)',
  );
  assert.equal(
    sourceLabel(variable({ using_default: true, source: 'default', configured: false, default: 'development', value: null })),
    'Application default (development)',
  );
  assert.equal(sourceCounts([
    variable(),
    variable({ key: 'B', process_override: true, source: 'process environment' }),
    variable({ key: 'C', using_default: true, source: 'default' }),
  ]).processOverride, 1);
  assert.equal(sourceCounts([
    variable(),
    variable({ key: 'B', process_override: true, source: 'process environment' }),
    variable({ key: 'C', using_default: true, source: 'default' }),
  ]).usingDefault, 1);
});

test('process-overridden variables are shown as overrides and never edited', () => {
  const overridden = variable({
    key: 'DATABASE_POOL_SIZE',
    process_override: true,
    source: 'process environment',
    editable: false,
    value: '9',
  });
  assert.equal(stateLabel(overridden, EMPTY_DRAFT), 'Process override');
  assert.deepEqual(
    buildChanges([overridden], { values: { DATABASE_POOL_SIZE: '3' }, cleared: {} }),
    {},
  );
  assert.match(overrideExplanation(overridden), /has no effect/);
});

test('managed-launcher overrides stay editable and explain the restart', () => {
  const managed = variable({
    key: 'DATABASE_POOL_SIZE',
    process_override: true,
    override_managed: true,
    source: 'process environment',
    editable: true,
    value: '9',
  });
  assert.match(sourceLabel(managed, 'backend/.env'), /managed launcher/);
  assert.match(overrideExplanation(managed), /becomes effective/);
  assert.deepEqual(
    buildChanges([managed], { values: { DATABASE_POOL_SIZE: '7' }, cleared: {} }),
    { DATABASE_POOL_SIZE: '7' },
  );
});

test('problemsByKey keys backend field errors by variable', () => {
  const keyed = problemsByKey([
    { key: 'APP_ENV', message: 'production requires a GITHUB_WEBHOOK_SECRET' },
    { key: 'DATABASE_URL', message: 'must be a postgresql:// or sqlite URL' },
  ]);
  assert.equal(keyed.APP_ENV, 'production requires a GITHUB_WEBHOOK_SECRET');
  assert.equal(keyed.DATABASE_URL, 'must be a postgresql:// or sqlite URL');
  assert.deepEqual(problemsByKey([]), {});
  // First message for a key wins (the backend reports one message per key).
  const deduped = problemsByKey([
    { key: 'APP_ENV', message: 'first' },
    { key: 'APP_ENV', message: 'second' },
  ]);
  assert.equal(deduped.APP_ENV, 'first');
});

test('describeProblems summarizes field errors for the toast', () => {
  assert.equal(describeProblems([]), '');
  const short = describeProblems([
    { key: 'APP_ENV', message: 'must be development or production' },
  ]);
  assert.match(short, /APP_ENV: must be development or production/);

  const many = describeProblems([
    { key: 'A', message: 'a' },
    { key: 'B', message: 'b' },
    { key: 'C', message: 'c' },
    { key: 'D', message: 'd' },
    { key: 'E', message: 'e' },
  ]);
  assert.match(many, /A: a/);
  assert.match(many, /C: c/);
  assert.match(many, /and 2 more/);
  // Never truncated below three, never longer than three entries.
  assert.ok(!many.includes('D: d'));
});

test('repo roots parse and serialize in the stored comma format', () => {
  assert.deepEqual(parseRepoRoots('~/src,D:\\work'), ['~/src', 'D:\\work']);
  assert.deepEqual(parseRepoRoots('~/src\n~/other'), ['~/src', '~/other']);
  assert.deepEqual(parseRepoRoots(''), []);
  assert.deepEqual(parseRepoRoots(' , ,'), []);
  assert.equal(serializeRepoRoots(['~/src', ' D:\\work ']), '~/src,D:\\work');
  assert.equal(serializeRepoRoots(['~/src', '', '  ']), '~/src');
  assert.equal(serializeRepoRoots([]), '');
  // Round-trip preserves the operator's entries.
  const stored = '~/Projects,%USERPROFILE%\\code,/srv/repos';
  assert.equal(serializeRepoRoots(parseRepoRoots(stored)), stored);
});

test('repo root rows flag duplicates and relative paths only', () => {
  const entries = ['~/Projects', '~/projects/', 'relative/path', '/srv/repos', '$HOME/code', '%USERPROFILE%\\code'];
  assert.match(repoRootIssue('~/projects/', entries, 1), /Duplicate/);
  assert.match(repoRootIssue('relative/path', entries, 2), /absolute/);
  assert.equal(repoRootIssue('/srv/repos', entries, 3), null);
  assert.equal(repoRootIssue('$HOME/code', entries, 4), null);
  assert.equal(repoRootIssue('%USERPROFILE%\\code', entries, 5), null);
  assert.equal(repoRootIssue('~', ['~'], 0), null);
  assert.equal(repoRootIssue('', [''], 0), null);
});
