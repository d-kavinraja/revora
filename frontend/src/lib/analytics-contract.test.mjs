/**
 * Phase 4 integration guards for the two analytics dashboards.
 *
 * The harness has no DOM renderer, so these assert against source: the split
 * between Usage and Analytics, the range/filter wiring that keeps a request
 * tied to the window it displays, pagination, feature gating, honest null
 * handling, and the legacy routes that must keep working.
 */
import assert from 'node:assert/strict';
import test from 'node:test';
import { readFileSync } from 'node:fs';
import { matchFeaturePage } from './feature-pages.ts';

const read = (relativePath) =>
  readFileSync(new URL(relativePath, import.meta.url), 'utf8');

const usagePage = read('../app/(dashboard)/usage/page.tsx');
const analyticsPage = read('../app/(dashboard)/analytics/page.tsx');
const analyticsApi = read('./analytics-api.ts');
const insightsPanel = read('../components/analytics/insights-panel.tsx');
const recurringPanel = read('../components/analytics/recurring-findings.tsx');
const usageSources = read('../components/analytics/usage-breakdown.tsx');
const verificationPanel = read('../components/analytics/verification-panel.tsx');
const rangeToolbar = read('../components/analytics/range-toolbar.tsx');
const sidebar = read('../components/layout/sidebar.tsx');
const legacyUsage = read('../app/(dashboard)/settings/usage/page.tsx');
const legacyAnalytics = read('../app/(dashboard)/settings/analytics/page.tsx');

test('Usage and Analytics remain two separate dashboards', () => {
  assert.doesNotMatch(usagePage, /RecurringFindingsPanel|SeverityMixPanel|RepositoryFilter/);
  assert.doesNotMatch(analyticsPage, /UsageSourcesPanel|UsageBreakdownPanels|UsageFilters/);
  assert.match(usagePage, /scope="usage"/);
  assert.match(analyticsPage, /scope="review"/);
});

test('both dashboards share one date-range controller and no stale placeholders', () => {
  for (const page of [usagePage, analyticsPage]) {
    assert.match(page, /useAnalyticsRange/);
    assert.match(page, /range.start, range.end/);
    assert.match(page, /RangeToolbar/);
    assert.doesNotMatch(page, /placeholderData|keepPreviousData/);
  }
  assert.doesNotMatch(analyticsApi, /placeholderData|keepPreviousData/);
});

test('usage filters reach the usage query and reset cleanly', () => {
  assert.match(usagePage, /provider: filters.provider/);
  assert.match(usagePage, /model: filters.model/);
  assert.match(usagePage, /surface: filters.surface/);
  assert.match(usagePage, /filters.provider,\s*filters.model,\s*filters.surface/);
  assert.match(usagePage, /onReset/);
});

test('the repository scope reaches reviews, recurring findings and its own key', () => {
  assert.match(analyticsPage, /repositoryId/);
  assert.match(analyticsPage, /fetchReviewAnalytics/);
  assert.match(analyticsPage, /limit: RECURRING_PAGE_SIZE/);
  assert.match(analyticsPage, /offset: recurringOffset/);
  assert.match(analyticsPage, /RepositoryFilter/);
});

test('a filter change cannot leave a later page offset in place', () => {
  assert.match(analyticsPage, /recurringScope/);
  assert.match(analyticsPage, /recurringState\.scope === recurringScope/);
});

test('feature gating is handled in the page and the 503 payload', () => {
  for (const page of [usagePage, analyticsPage]) {
    assert.match(page, /FeatureUnavailable/);
    assert.match(page, /isFeatureDisabled/);
    assert.match(page, /featureState/);
  }
});

test('recurring findings paginate and disclose exclusions', () => {
  assert.match(recurringPanel, /Pagination/);
  assert.match(recurringPanel, /pagination\.total/);
  assert.match(recurringPanel, /findings_without_fingerprint/);
  assert.match(recurringPanel, /pathless_findings/);
  assert.match(recurringPanel, /verified_findings_considered/);
});

test('insights are rendered from the API, never generated in the browser', () => {
  assert.match(insightsPanel, /insight\.detail/);
  assert.match(insightsPanel, /insight\.metric\.name/);
  assert.match(insightsPanel, /sample_size/);
  assert.match(insightsPanel, /suppressed/);
  assert.doesNotMatch(insightsPanel, /Math\.random/);
  assert.doesNotMatch(insightsPanel, /fetch\(|apiClient/);
});

test('unknown usage figures are never rendered as zero', () => {
  assert.match(usagePage, /avg_latency_ms === null/);
  assert.match(usagePage, /formatLatency\(totals\.avg_latency_ms\)/);
  assert.match(analyticsPage, /coverage === null/);
  assert.match(analyticsPage, /Not measured/);
  assert.match(verificationPanel, /avg_confidence === null/);
  assert.match(verificationPanel, /Not measured/);
});

test('usage attribution stays account-level and cost stays recorded', () => {
  assert.match(usageSources, /account-level/);
  assert.match(usageSources, /cost basis/);
  assert.match(usageSources, /recorded, not measured/);
  assert.match(usageSources, /user_account/);
});

test('the range toolbar allows a custom window up to 365 days', () => {
  assert.match(rangeToolbar, /MAX_RANGE_DAYS/);
  assert.match(rangeToolbar, /type="date"/);
  assert.match(rangeToolbar, /Maximum/);
  assert.match(rangeToolbar, /role="alert"/);
});

test('a disabled flag never overrides data the server will actually serve', () => {
  for (const page of [usagePage, analyticsPage]) {
    assert.match(page, /if \(featureBlocked\)/);
    assert.doesNotMatch(page, /if \(gated \|\| featureBlocked\)/);
    assert.match(page, /API answered this request/);
  }
});

test('the new routes resolve to their own feature gates', () => {
  assert.equal(matchFeaturePage('/usage')?.gateFeature, 'usage');
  assert.equal(matchFeaturePage('/analytics')?.gateFeature, 'analytics');
  assert.equal(matchFeaturePage('/usage/anything')?.gateFeature, 'usage');
  assert.equal(matchFeaturePage('/settings/usage')?.gateFeature, 'usage');
  assert.equal(matchFeaturePage('/dashboard'), null);
});

test('navigation points at the new dashboards and the legacy routes still exist', () => {
  const navBlock = sidebar.match(/const navLinks: NavLink\[\] = \[([\s\S]*?)\];/);
  assert.ok(navBlock, 'navLinks should be declared');
  assert.match(navBlock[1], /href: '\/usage'/);
  assert.match(navBlock[1], /href: '\/analytics'/);
  const bottomBlock = sidebar.match(/const bottomLinks: NavLink\[\] = \[([\s\S]*?)\];/);
  assert.ok(bottomBlock, 'bottomLinks should be declared');
  assert.doesNotMatch(bottomBlock[1], /settings\/usage|settings\/analytics/);

  assert.match(legacyUsage, /SettingsShell/);
  assert.match(legacyAnalytics, /SettingsShell/);
});
