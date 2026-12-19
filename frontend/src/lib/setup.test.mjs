import assert from 'node:assert/strict';
import test from 'node:test';

import {
  canSubmitSetup,
  hasFieldErrors,
  setupStateMessage,
  utf8ByteLength,
  validateSetupCredentials,
} from './setup.ts';

const VALID = {
  username: 'owner',
  password: 'correct-horse-battery-staple',
  confirmation: 'correct-horse-battery-staple',
};

test('accepts a valid administrator credential pair', () => {
  const errors = validateSetupCredentials(VALID);
  assert.deepEqual(errors, {});
  assert.equal(hasFieldErrors(errors), false);
});

test('rejects usernames the backend would reject', () => {
  for (const username of ['', 'ab', ' padded', 'bad name', '-leading', 'x'.repeat(65)]) {
    const errors = validateSetupCredentials({ ...VALID, username });
    assert.ok(errors.username, `expected a username error for ${JSON.stringify(username)}`);
  }
});

test('accepts digits, dots, dashes and underscores after the first character', () => {
  const errors = validateSetupCredentials({
    ...VALID,
    username: 'owner_1.revora-admin',
  });
  assert.equal(errors.username, undefined);
});

test('rejects short, padded and oversized passwords', () => {
  const short = validateSetupCredentials({ ...VALID, password: 'short', confirmation: 'short' });
  assert.match(short.password ?? '', /at least/);

  const padded = validateSetupCredentials({
    ...VALID,
    password: `${VALID.password} `,
    confirmation: `${VALID.password} `,
  });
  assert.match(padded.password ?? '', /space/);

  // 37 three-byte characters = 111 bytes: over bcrypt's 72-byte limit even
  // though the character count alone would pass.
  const wide = 'あ'.repeat(37);
  const oversized = validateSetupCredentials({ ...VALID, password: wide, confirmation: wide });
  assert.match(oversized.password ?? '', /72 bytes/);
});

test('requires a matching confirmation', () => {
  const missing = validateSetupCredentials({ ...VALID, confirmation: '' });
  assert.ok(missing.confirmation);

  const mismatch = validateSetupCredentials({ ...VALID, confirmation: 'something-else-entirely' });
  assert.match(mismatch.confirmation ?? '', /do not match/);
});

test('counts UTF-8 bytes, not code points', () => {
  assert.equal(utf8ByteLength('abc'), 3);
  assert.equal(utf8ByteLength('é'), 2);
  assert.equal(utf8ByteLength('あ'), 3);
  assert.equal(utf8ByteLength('😀'), 4);
  assert.equal(utf8ByteLength(''), 0);
});

test('only the required state may submit', () => {
  assert.equal(canSubmitSetup({ state: 'required', setup_required: true, detail: null }), true);
  assert.equal(canSubmitSetup({ state: 'complete', setup_required: false, detail: null }), false);
  assert.equal(canSubmitSetup({ state: 'locked', setup_required: false, detail: null }), false);
  assert.equal(canSubmitSetup({ state: 'unavailable', setup_required: false, detail: null }), false);
  assert.equal(canSubmitSetup(undefined), false);
});

test('every state has an operator-facing message', () => {
  for (const state of ['required', 'complete', 'locked', 'unavailable']) {
    assert.ok(setupStateMessage(state).length > 0);
  }
});
