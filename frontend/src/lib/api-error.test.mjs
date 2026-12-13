import assert from 'node:assert/strict';
import test from 'node:test';

import { apiErrorMessage, extractApiError, lifecycleFailureLog } from './api-error.ts';

const backendDetail =
  'GitHub App installation is configuration_error; cannot rerun a review until it is accessible again.';

test('backend detail string is surfaced verbatim with status and code', () => {
  const error = {
    message: 'Request failed with status code 400',
    response: { status: 400, data: { detail: backendDetail } },
  };
  const info = extractApiError(error);
  assert.equal(info.message, backendDetail);
  assert.equal(info.status, 400);
  assert.equal(info.code, null);
});

test('structured {code, message} bodies are used when detail is absent', () => {
  const info = extractApiError({
    response: { status: 503, data: { code: 'feature_disabled', message: 'Reviews are paused.' } },
  });
  assert.equal(info.message, 'Reviews are paused.');
  assert.equal(info.status, 503);
  assert.equal(info.code, 'feature_disabled');
});

test('object detail with a nested message is unwrapped', () => {
  const info = extractApiError({ response: { status: 422, data: { detail: { message: 'Validation failed.' } } } });
  assert.equal(info.message, 'Validation failed.');
});

test('plain Error and string failures fall back to their message', () => {
  assert.equal(apiErrorMessage(new Error('network down')), 'network down');
  assert.equal(apiErrorMessage('boom from a string throw'), 'boom from a string throw');
});

test('unknown failures still produce a non-empty message (never {})', () => {
  for (const value of [null, undefined, 42, {}, { response: {} }]) {
    const info = extractApiError(value, 'Rerun failed. Try again.');
    assert.equal(info.message, 'Rerun failed. Try again.');
    assert.equal(info.status, null);
  }
});

test('lifecycle log projection carries action/message/status, not the raw error', () => {
  const error = {
    // Mirrors axios: message/config are non-enumerable in spirit — the raw
    // object must not be what gets logged.
    response: { status: 400, data: { detail: backendDetail } },
    config: { headers: { Authorization: 'Bearer must-never-be-logged' } },
  };
  const log = lifecycleFailureLog('rerun', error);
  assert.deepEqual(log, { action: 'rerun', message: backendDetail, status: 400, code: null });
  assert.ok(!JSON.stringify(log).includes('must-never-be-logged'));
  assert.ok(!JSON.stringify(log).includes('{}') || log.message.length > 0);
});
