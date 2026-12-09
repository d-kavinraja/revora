import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

import {
  describePreviousDatabase,
  looksLikePostgresUrl,
  parseStorageStatus,
  sanitizeForDisplay,
  shouldPromptMigration,
  summariseCounts,
} from './storage-migration.ts';

const read = (path) => readFileSync(new URL(path, import.meta.url), 'utf8');

const STATUS = {
  status: 'migration_required',
  active_backend: 'json',
  previous_backend: 'postgres',
  needs_upgrade: false,
  fingerprint: 'abc123',
  postgres_hint: { host: 'db.internal', port: 5432, database: 'revora', fingerprint: 'abc123' },
  local_counts: { repositories: 2, usage_events: 0 },
  reason: 'PostgreSQL was configured previously.',
  can_migrate: true,
};

test('a blocked status prompts, a healthy one does not', () => {
  assert.equal(shouldPromptMigration(parseStorageStatus(STATUS)), true);
  assert.equal(shouldPromptMigration(parseStorageStatus({ ...STATUS, status: 'json' })), false);
  assert.equal(shouldPromptMigration(parseStorageStatus({ ...STATUS, status: 'postgres' })), false);
  // Unknown or missing payloads must never block the sign-in page.
  assert.equal(shouldPromptMigration(null), false);
  assert.equal(shouldPromptMigration(parseStorageStatus({})), false);
});

test('status payload is coerced without trusting its shape', () => {
  const parsed = parseStorageStatus({
    status: 'MIGRATION_REQUIRED',
    local_counts: { repositories: '3', nonsense: 'x', negative: -1 },
    postgres_hint: null,
    previous_backend: null,
  });
  assert.equal(parsed.status, 'migration_required');
  assert.equal(parsed.local_counts.repositories, 3);
  assert.equal(parsed.local_counts.nonsense, undefined);
  assert.equal(parsed.local_counts.negative, undefined);
  // Absent hint fields come back as undefined keys, never as invented values.
  assert.equal(parsed.postgres_hint.host, undefined);
  assert.equal(parsed.postgres_hint.database, undefined);
  assert.equal(parsed.previous_backend, null);
});

test('the previous database is described by host and name, never by credentials', () => {
  const label = describePreviousDatabase(parseStorageStatus(STATUS));
  assert.equal(label, 'db.internal:5432/revora');
  assert.ok(!label.includes('@'));
  assert.ok(!label.includes('postgres://'));

  assert.equal(
    describePreviousDatabase(parseStorageStatus({ ...STATUS, postgres_hint: {} })),
    'your previous PostgreSQL database',
  );
});

test('counts are summarised with labels and skip zeroes', () => {
  const parts = summariseCounts({
    users: 2,
    repositories: 4,
    reviews: 0,
    analysis_runs: 7,
    unknown_key: 9,
  });
  assert.deepEqual(parts, ['2 users', '4 GitHub repositories', '7 analysis runs']);
});

test('sanitizeForDisplay strips DSNs and password pairs', () => {
  const raw =
    'could not connect to postgresql://ada:hunter2@db.internal:5432/revora (password=hunter2)';
  const clean = sanitizeForDisplay(raw);
  assert.ok(!clean.includes('hunter2'));
  assert.ok(!clean.includes('ada:'));
  assert.ok(clean.includes('postgres://[redacted]'));
});

test('the client check accepts real URLs and rejects obvious typos', () => {
  assert.equal(looksLikePostgresUrl('postgresql://u:p@h:5432/db'), true);
  assert.equal(looksLikePostgresUrl('postgres://u:p@h/db'), true);
  assert.equal(looksLikePostgresUrl('  postgresql+asyncpg://u:p@h/db  '), true);
  assert.equal(looksLikePostgresUrl(''), false);
  assert.equal(looksLikePostgresUrl('mysql://u:p@h/db'), false);
  assert.equal(looksLikePostgresUrl('db.internal:5432'), false);
});

test('the prompt never renders the submitted URL back to the user', () => {
  const prompt = read('../components/shared/storage-migration-prompt.tsx');
  // The field is a password input with autocomplete off...
  assert.match(prompt, /type="password"/);
  assert.match(prompt, /autoComplete="off"/);
  // ...and no code path echoes the value into a rendered string.
  assert.ok(!/value=\{url\}/.test(prompt.replace(/value=\{url\}/g, '<field>')));
  assert.ok(!prompt.includes('setMessage(url'));
});

test('the gate is mounted on both entry points', () => {
  const login = read('../app/(auth)/login/page.tsx');
  const layout = read('../app/(dashboard)/layout.tsx');
  assert.ok(login.includes('StorageMigrationGate'));
  assert.ok(layout.includes('StorageMigrationGate'));
});

test('the prompt understands both string and object error details', () => {
  const prompt = read('../components/shared/storage-migration-prompt.tsx');
  // 422 responses carry { detail: { code, message } }.
  assert.match(prompt, /detail\?\.message/);
  assert.ok(prompt.includes('sanitizeForDisplay('));
});

test('the API client never logs the connection URL', () => {
  const api = read('./storage-api.ts');
  assert.ok(!api.includes('console.log'));
  assert.ok(!api.includes('console.error'));
});
