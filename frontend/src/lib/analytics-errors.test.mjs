import assert from 'node:assert/strict';
import test from 'node:test';

import {
  apiErrorCode,
  apiErrorStatus,
  classifyApiFailure,
  failureMessage,
  shouldRetryAnalytics,
} from './analytics-errors.ts';

const httpError = (status, code) => ({
  response: { status, data: code ? { code, message: 'from the server' } : undefined },
});

test('HTTP statuses map to distinct, honest failure kinds', () => {
  assert.equal(classifyApiFailure(httpError(401)), 'unauthorized');
  assert.equal(classifyApiFailure(httpError(403)), 'forbidden');
  assert.equal(classifyApiFailure(httpError(404)), 'not_found');
  assert.equal(classifyApiFailure(httpError(400)), 'invalid');
  assert.equal(classifyApiFailure(httpError(422)), 'invalid');
  assert.equal(classifyApiFailure(httpError(500)), 'server');
  assert.equal(classifyApiFailure(httpError(504)), 'server');
  assert.equal(classifyApiFailure(httpError(409)), 'client');
});

test('a feature gate is reported as a feature state, not a bug', () => {
  const error = httpError(503, 'feature_disabled');
  assert.equal(apiErrorCode(error), 'feature_disabled');
  assert.equal(classifyApiFailure(error), 'feature_disabled');
  assert.equal(classifyApiFailure(httpError(503)), 'unavailable');
});

test('non-HTTP failures are unknown rather than guessed', () => {
  assert.equal(apiErrorStatus(new Error('network down')), null);
  assert.equal(apiErrorStatus(null), null);
  assert.equal(apiErrorStatus({ response: { status: '500' } }), null);
  assert.equal(classifyApiFailure(new Error('network down')), 'unknown');
  assert.equal(apiErrorCode({ response: { data: { code: 42 } } }), null);
});

test('4xx responses are not retried and 5xx gets exactly one retry', () => {
  assert.equal(shouldRetryAnalytics(0, httpError(422)), false);
  assert.equal(shouldRetryAnalytics(0, httpError(403)), false);
  assert.equal(shouldRetryAnalytics(0, httpError(503)), true);
  assert.equal(shouldRetryAnalytics(1, httpError(500)), false);
  assert.equal(shouldRetryAnalytics(0, new Error('network down')), true);
});

test('every failure kind has user-facing copy', () => {
  for (const kind of [
    'unauthorized',
    'forbidden',
    'not_found',
    'invalid',
    'feature_disabled',
    'unavailable',
    'server',
    'client',
    'unknown',
  ]) {
    const message = failureMessage(kind);
    assert.equal(typeof message, 'string');
    assert.ok(message.length > 10, kind + ' needs an explanatory message');
  }
});
