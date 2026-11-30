import assert from 'node:assert/strict';
import test from 'node:test';

import {
  reviewExecutionCount,
  reviewHistoryCountLabel,
  reviewLifecycleCount,
} from './review-history.ts';

const executions = (count) =>
  Array.from({ length: count }, (_, index) => ({
    id: `exec-${index + 1}`,
    execution_number: index + 1,
  }));

const payload = (count, lifecycleRows = 1) => ({
  current_review_id: 'review-1',
  current_status: 'completed',
  history: Array.from({ length: lifecycleRows }, (_, index) => ({ id: `review-${index}` })),
  executions: executions(count),
});

test('the collapsed header count is the number of executions of that review', () => {
  assert.equal(reviewExecutionCount(payload(24)), 24);
  assert.equal(reviewExecutionCount(payload(34)), 34);
  assert.equal(reviewExecutionCount(payload(0)), 0);
});

test('the count is not the number of review lifecycle rows for the pull request', () => {
  // One reused review row, many executions: the lifecycle list has a single
  // entry, so counting it would report "1" for a review with 34 executions.
  const history = payload(34, 1);
  assert.equal(reviewLifecycleCount(history), 1);
  assert.equal(reviewExecutionCount(history), 34);
});

test('the count survives a missing or malformed execution collection', () => {
  assert.equal(reviewExecutionCount(undefined), 0);
  assert.equal(reviewExecutionCount(null), 0);
  assert.equal(reviewExecutionCount({}), 0);
  assert.equal(reviewExecutionCount({ executions: null }), 0);
  assert.equal(reviewExecutionCount({ executions: undefined }), 0);
});

test('the count is never derived from unrelated metadata', () => {
  // Pagination/aggregate fields invented by some other response shape must
  // never leak into the count: only the executions of this review count.
  const history = {
    history: [{ id: 'review-1' }],
    executions: executions(10),
    total: 24,
    page: 1,
    page_size: 10,
    count: 999,
  };
  assert.equal(reviewExecutionCount(history), 10);
});

test('the count label uses Revora execution wording and pluralises correctly', () => {
  assert.equal(reviewHistoryCountLabel(24), '24 executions');
  assert.equal(reviewHistoryCountLabel(34), '34 executions');
  assert.equal(reviewHistoryCountLabel(0), '0 executions');
  assert.equal(reviewHistoryCountLabel(1), '1 execution');
  assert.equal(reviewHistoryCountLabel(-3), '0 executions');
});
