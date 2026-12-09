import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import assert from 'node:assert/strict';

const read = (path) => readFileSync(new URL(path, import.meta.url), 'utf8');

test('a local review never renders a pull request number', () => {
  const item = read('../components/shared/review-item.tsx');
  // The identity block branches on the review source instead of formatting a
  // null PR number.
  assert.match(item, /isLocal/);
  assert.doesNotMatch(item, /PR #\{/);
  assert.match(item, /Local/);
});

test('the review detail page describes a local change set, not a PR', () => {
  const page = read('../app/(dashboard)/reviews/[id]/page.tsx');
  assert.match(page, /local_changes/);
  assert.match(page, /not published to GitHub/);
});

test('the dialog previews the change set before starting a review', () => {
  const dialog = read('../components/shared/local-review-dialog.tsx');
  assert.match(dialog, /previewLocalChanges\(/);
  assert.match(dialog, /startLocalReview\(/);
  assert.match(dialog, /router\.push\('\/reviews\/' \+ result\.review_id\)/);
});

test('the repository page opens the review dialog instead of an analysis run', () => {
  const page = read('../app/(dashboard)/local-repositories/[id]/page.tsx');
  assert.match(page, /data-review-changes/);
  assert.match(page, /<LocalReviewDialog/);
  assert.doesNotMatch(page, /data-open-analysis/);
});

test('the local repository list opens the repository Reviews page', () => {
  const list = read('../app/(dashboard)/local-repositories/page.tsx');
  assert.doesNotMatch(list, /Open Analysis/);
  assert.doesNotMatch(list, /analysis_status/);
  assert.match(list, /data-reviews/);
  assert.match(list, /router\.push\(`\/local-repositories\/\$\{repoId\}\/reviews`\)/);
  assert.doesNotMatch(list, /<LocalReviewDialog/);
});

test('the shared active-review badge labels queued, pending and running', () => {
  const badge = read('../components/shared/status-badge.tsx');
  assert.match(badge, /export function ActiveReviewBadge/);
  assert.match(badge, /Review \{label\}/);
});

test('local repository cards show the active-review badge like GitHub cards', () => {
  const list = read('../app/(dashboard)/local-repositories/page.tsx');
  assert.match(list, /<ActiveReviewBadge status=\{repo\.active_review_status\}/);
  const detail = read('../app/(dashboard)/local-repositories/[id]/page.tsx');
  assert.match(detail, /<ActiveReviewBadge status=\{repository\.active_review_status\}/);
});

test('local history rows glow while queued or running, like GitHub review cards', () => {
  const history = read('../app/(dashboard)/local-repositories/[id]/reviews/page.tsx');
  assert.match(history, /BorderGlow/);
  assert.match(history, /Waiting for an available worker/);
  assert.match(history, /review\.status === 'running'/);
  assert.match(history, /review\.status === 'queued'/);
});

test('starting a review from the repository page lands on its local history', () => {
  const page = read('../app/(dashboard)/local-repositories/[id]/page.tsx');
  assert.match(
    page,
    /onStarted=\{\(\) => router\.push\(`\/local-repositories\/\$\{repoId\}\/reviews`\)\}/,
  );
});

test('the review detail page returns local reviews to their repository history', () => {
  const detail = read('../app/(dashboard)/reviews/[id]/page.tsx');
  assert.match(detail, /\/local-repositories\/\$\{review\.repository\.id\}\/reviews/);
  assert.match(detail, /href=\{isLocalMode \? '\/local-repositories' : '\/reviews'\}/);
});

test('the API client exposes the local review endpoints', () => {
  const api = read('./api.ts');
  assert.match(api, /previewLocalChanges:/);
  assert.match(api, /startLocalReview:/);
  assert.match(api, /getLocalReviewChanges:/);
  assert.doesNotMatch(api, /startOrGetLocalAnalysis:/);
  assert.doesNotMatch(api, /listLocalAnalysisJobs:/);
});
