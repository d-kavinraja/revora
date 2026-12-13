import assert from 'node:assert/strict';
import { describe, it } from 'node:test';

import {
  hasRecoveryErrors,
  recoveryDestination,
  validateRecoveryForm,
} from './recovery.ts';

const VALID = {
  token: 'one-time-code-from-the-terminal',
  password: 'correct-horse-battery-staple',
  confirmation: 'correct-horse-battery-staple',
};

describe('recoveryDestination', () => {
  it('sends a missing administrator to first-run setup', () => {
    assert.equal(recoveryDestination('required'), '/setup');
    assert.equal(recoveryDestination('locked'), '/setup');
  });

  it('keeps the recovery page when an administrator exists', () => {
    assert.equal(recoveryDestination('complete'), null);
  });

  it('renders the unavailable state in place rather than guessing', () => {
    assert.equal(recoveryDestination('unavailable'), null);
  });
});

describe('validateRecoveryForm', () => {
  it('accepts a complete form', () => {
    assert.deepEqual(validateRecoveryForm(VALID), {});
    assert.equal(hasRecoveryErrors(validateRecoveryForm(VALID)), false);
  });

  it('requires the recovery code', () => {
    const errors = validateRecoveryForm({ ...VALID, token: '   ' });
    assert.match(errors.token ?? '', /recovery code/);
  });

  it('mirrors the setup password rules', () => {
    assert.match(
      validateRecoveryForm({ ...VALID, password: 'short', confirmation: 'short' })
        .password ?? '',
      /at least 12/,
    );
    assert.match(
      validateRecoveryForm({ ...VALID, confirmation: 'different-password' })
        .confirmation ?? '',
      /do not match/,
    );
  });

  it('rejects passwords over the bcrypt byte limit', () => {
    const long = 'é'.repeat(40); // 80 UTF-8 bytes, 40 characters
    const errors = validateRecoveryForm({
      token: VALID.token,
      password: long,
      confirmation: long,
    });
    assert.match(errors.password ?? '', /72 bytes/);
  });
});
