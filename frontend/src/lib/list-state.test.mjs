import assert from 'node:assert/strict';
import test from 'node:test';

import {
  describeListState,
  isAuthenticationFailure,
  isSectionFailure,
  showsEmptyState,
} from './list-state.ts';

const ok = { isLoading: false, error: null, count: 3 };
const failed = { isLoading: false, error: new Error('Request failed with status code 500'), count: 0 };

test('a failed request is never reported as an empty result', () => {
  assert.equal(describeListState(failed).state, 'error');
  assert.equal(showsEmptyState(failed), false);
});

test('an empty response is never reported as a failure', () => {
  const empty = { isLoading: false, error: null, count: 0 };
  assert.equal(describeListState(empty).state, 'empty');
  assert.equal(showsEmptyState(empty), true);
  assert.equal(isSectionFailure(empty), false);
});

test('loading wins over empty', () => {
  assert.equal(describeListState({ isLoading: true, error: null, count: 0 }).state, 'loading');
});

test('a failed refresh keeps the rows already on screen', () => {
  const kept = describeListState({ ...failed, retainedCount: 12 });
  assert.equal(kept.state, 'ready');
  assert.equal(kept.stale, true);
});

test('a failed refresh with nothing retained is an error state', () => {
  const kept = describeListState({ ...failed, retainedCount: 0 });
  assert.equal(kept.state, 'error');
  assert.equal(kept.stale, false);
});

test('ready needs rows', () => {
  assert.equal(describeListState(ok).state, 'ready');
  assert.equal(describeListState({ ...ok, count: 0 }).state, 'empty');
});

test('a 401 is an authentication problem, not a broken section', () => {
  assert.equal(isAuthenticationFailure(401), true);
  assert.equal(isAuthenticationFailure(403), true);
  assert.equal(isAuthenticationFailure(500), false);
  assert.equal(isAuthenticationFailure(null), false);
  // The section failed, but the message must be "sign in again".
  assert.equal(isSectionFailure(failed, 401), false);
  assert.equal(isSectionFailure(failed, 500), true);
  assert.equal(isSectionFailure(failed), true);
});
