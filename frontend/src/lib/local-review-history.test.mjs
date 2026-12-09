import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import assert from 'node:assert/strict';

import {
  ACTIVE_LOCAL_REVIEW_STATUSES,
  LOCAL_REVIEW_FILTERS,
  appendReviewPage,
  branchComparison,
  canLoadMore,
  filterCount,
  filterMatchesStatus,
  findingsLabel,
  formatDuration,
  hasActiveReviews,
  isActiveLocalReviewStatus,
  latestExecutionLabel,
  paginationRange,
} from './local-review-history.ts';

const read = (path) => readFileSync(new URL(path, import.meta.url), 'utf8');

const summary = {
  total_reviews: 9,
  completed: 5,
  in_progress: 2,
  failed: 1,
  cancelled: 1,
  total_findings: 12,
  critical_findings: 2,
  high_findings: 4,
};

test('filter pills use the repository-wide summary counts', () => {
  assert.equal(filterCount(summary, 'all'), 9);
  assert.equal(filterCount(summary, 'in_progress'), 2);
  assert.equal(filterCount(summary, 'completed'), 5);
  assert.equal(filterCount(summary, 'failed'), 1);
  assert.equal(filterCount(summary, 'cancelled'), 1);
  assert.equal(filterCount(null, 'all'), 0);
  assert.deepEqual(
    LOCAL_REVIEW_FILTERS.map((option) => option.value),
    ['all', 'in_progress', 'completed', 'failed', 'cancelled'],
  );
});

test('status grouping matches the backend history filters', () => {
  assert.deepEqual(ACTIVE_LOCAL_REVIEW_STATUSES, ['queued', 'pending', 'running']);
  assert.equal(isActiveLocalReviewStatus('queued'), true);
  assert.equal(isActiveLocalReviewStatus('completed'), false);

  assert.equal(filterMatchesStatus('all', 'failed'), true);
  assert.equal(filterMatchesStatus('in_progress', 'running'), true);
  assert.equal(filterMatchesStatus('in_progress', 'completed'), false);
  assert.equal(filterMatchesStatus('failed', 'timed_out'), true);
  assert.equal(filterMatchesStatus('cancelled', 'stopped'), true);
  assert.equal(filterMatchesStatus('cancelled', 'failed'), false);
});

test('duration formatting stays honest about missing values', () => {
  assert.equal(formatDuration(null), null);
  assert.equal(formatDuration(undefined), null);
  assert.equal(formatDuration(-1), null);
  assert.equal(formatDuration(850), '850ms');
  assert.equal(formatDuration(30_000), '30s');
  assert.equal(formatDuration(65_000), '1m 05s');
  assert.equal(formatDuration(3_900_000), '1h 05m');
});

test('findings label never invents findings', () => {
  const empty = { total: 0, critical: 0, high: 0, medium: 0, low: 0 };
  assert.equal(findingsLabel(empty), 'No findings');
  assert.equal(findingsLabel(null), 'No findings');
  assert.equal(
    findingsLabel({ total: 1, critical: 0, high: 1, medium: 0, low: 0 }),
    '1 finding · 1 high',
  );
  assert.equal(
    findingsLabel({ total: 5, critical: 1, high: 2, medium: 2, low: 0 }),
    '5 findings · 1 critical · 2 high · 2 other',
  );
});

test('execution label counts persisted executions, not lifecycle rows', () => {
  assert.equal(
    latestExecutionLabel({ execution_count: 0, latest_execution: null }),
    'No executions',
  );
  assert.equal(
    latestExecutionLabel({
      execution_count: 1,
      latest_execution: { execution_number: 1 },
    }),
    '1 execution',
  );
  assert.equal(
    latestExecutionLabel({
      execution_count: 4,
      latest_execution: { execution_number: 4 },
    }),
    '4 executions · latest #4',
  );
});

test('appending pages de-duplicates by review id', () => {
  const first = [{ id: 'a' }, { id: 'b' }];
  const second = [{ id: 'b' }, { id: 'c' }];
  assert.deepEqual(appendReviewPage(first, second), [
    { id: 'a' },
    { id: 'b' },
    { id: 'c' },
  ]);
  assert.equal(appendReviewPage(first, []), first);
  assert.deepEqual(appendReviewPage([], second), second);
});

test('pagination range and load-more follow the API pagination block', () => {
  assert.equal(canLoadMore({ has_more: true }), true);
  assert.equal(canLoadMore({ has_more: false }), false);
  assert.equal(canLoadMore(null), false);
  assert.deepEqual(paginationRange({ total: 45 }, 20), {
    start: 1,
    end: 20,
    total: 45,
  });
  assert.deepEqual(paginationRange({ total: 12 }, 12), {
    start: 1,
    end: 12,
    total: 12,
  });
  assert.deepEqual(paginationRange({ total: 0 }, 0), {
    start: 0,
    end: 0,
    total: 0,
  });
});

test('live polling only runs while a review is queued or running', () => {
  assert.equal(hasActiveReviews([{ status: 'completed' }]), false);
  assert.equal(hasActiveReviews([{ status: 'completed' }, { status: 'queued' }]), true);
  assert.equal(hasActiveReviews([]), false);
  assert.equal(hasActiveReviews(null), false);
  assert.equal(branchComparison('feature', 'main'), 'feature → main');
  assert.equal(branchComparison(null, null), null);
});

test('the dedicated Reviews page reuses the persisted review APIs', () => {
  const page = read(
    '../app/(dashboard)/local-repositories/[id]/reviews/page.tsx',
  );
  assert.match(page, /api\.getLocalReviews\(/);
  assert.match(page, /<LocalReviewDialog/);
  assert.match(page, /onStarted=\{handleStarted\}/);
  assert.match(page, /data-new-review/);
  assert.match(page, /href=\{`\/reviews\/\$\{review\.id\}`\}/);
  // Loading, empty and error states all exist.
  assert.match(page, /SkeletonList/);
  assert.match(page, /EmptyState/);
  assert.match(page, /ErrorBanner/);
  // The page never starts a review itself or mutates git.
  assert.doesNotMatch(page, /startLocalReview/);
  assert.doesNotMatch(page, /git (push|commit|merge|rebase|checkout|reset)/i);
});

test('the dialog keeps navigating by default and lets the page stay put', () => {
  const dialog = read('../components/shared/local-review-dialog.tsx');
  assert.match(dialog, /onStarted\?:/);
  assert.match(dialog, /router\.push\('\/reviews\/' \+ result\.review_id\)/);
  assert.match(dialog, /if \(onStarted\)/);
});

test('the API client exposes the repository history endpoint', () => {
  const api = read('./api.ts');
  assert.match(api, /getLocalReviews:/);
  assert.match(api, /\/repositories\/local\/\$\{repositoryId\}\/reviews/);
  assert.match(api, /export interface LocalReviewHistoryItem/);
  assert.match(api, /export interface LocalReviewHistorySummary/);
});
