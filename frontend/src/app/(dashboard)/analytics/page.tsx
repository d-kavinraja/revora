'use client';

import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import {
  Activity,
  AlertTriangle,
  Bug,
  CheckCircle2,
  GitPullRequest,
  ShieldCheck,
} from 'lucide-react';
import { KpiTile, StatGroup } from '@/components/admin/metrics';
import { PageHeader } from '@/components/shared/page-header';
import { FeatureUnavailable } from '@/components/shared/feature-unavailable';
import { SkeletonCard, SkeletonList } from '@/components/shared/skeleton';
import { api } from '@/lib/api';
import { useLocalMode } from '@/lib/use-local-mode';
import { LocalAnalyticsView } from '@/components/analytics/local-analytics-view';
import { featureState, usePlatformFeatures } from '@/lib/use-platform-features';
import { useAnalyticsRange } from '@/lib/use-analytics-range';
import { useClientMounted } from '@/lib/use-client-mounted';
import {
  fetchAnalyticsInsights,
  fetchRecurringFindings,
  fetchReviewAnalytics,
} from '@/lib/analytics-api';
import {
  formatDayLong,
  formatInteger,
  formatPercent,
  shareOf,
} from '@/lib/analytics-format';
import { shouldRetryAnalytics } from '@/lib/analytics-errors';
import { apiErrorMessage } from '@/lib/api-transport';
import { AnalyticsErrorState, isFeatureDisabled } from '@/components/analytics/analytics-states';
import { CategoryPanel } from '@/components/analytics/category-panel';
import { InsightsPanel } from '@/components/analytics/insights-panel';
import { RangeToolbar } from '@/components/analytics/range-toolbar';
import { RecurringFindingsPanel, RECURRING_PAGE_SIZE } from '@/components/analytics/recurring-findings';
import { RepositoryFilter } from '@/components/analytics/repository-filter';
import {
  FileRankingTable,
  RepositoryBreakdownTable,
} from '@/components/analytics/repository-files-panels';
import { FindingsTrendChart, ReviewVolumeChart } from '@/components/analytics/review-charts';
import { SeverityMixPanel } from '@/components/analytics/severity-panel';
import { VerificationPanel } from '@/components/analytics/verification-panel';

export default function AnalyticsPage() {
  return useLocalMode() ? <LocalAnalyticsPage /> : <CloudAnalyticsPage />;
}

/** Local Workspace mode: trends from the analyses that ran on this machine. */
function LocalAnalyticsPage() {
  const { data, isPending } = useQuery({
    queryKey: ['workspace', 'local', 'analytics'],
    queryFn: () => api.getLocalAnalytics(),
    staleTime: 15_000,
    retry: 1,
  });
  if (isPending) {
    return (
      <div className="space-y-4">
        <SkeletonCard count={4} />
        <SkeletonList count={4} />
      </div>
    );
  }
  return <LocalAnalyticsView data={data} />;
}

function CloudAnalyticsPage() {
  const controller = useAnalyticsRange();
  const { range } = controller;
  const [repositoryId, setRepositoryId] = useState<string | null>(null);
  const [recurringState, setRecurringState] = useState<{ scope: string; offset: number }>({
    scope: '',
    offset: 0,
  });

  const { data: features } = usePlatformFeatures();
  const { status, message } = featureState(features, 'analytics');
  // Fetch regardless of the cosmetic flag: the server 503 is the real gate,
  // and admins bypass it, so a disabled flag must not hide data the API serves.
  const enabled = useClientMounted();

  const recurringScope = range.start + '|' + range.end + '|' + (repositoryId ?? '');
  const recurringOffset = recurringState.scope === recurringScope ? recurringState.offset : 0;

  const repositoriesQuery = useQuery({
    queryKey: ['analytics', 'repository-options'],
    queryFn: () => api.getRepositories(true),
    enabled,
    staleTime: 5 * 60_000,
    retry: false,
  });

  const reviewQuery = useQuery({
    queryKey: ['analytics', 'reviews', range.start, range.end, repositoryId],
    queryFn: ({ signal }) =>
      fetchReviewAnalytics(
        { start: range.start, end: range.end, repositoryId },
        signal,
      ),
    enabled,
    staleTime: 30_000,
    retry: shouldRetryAnalytics,
  });

  const recurringQuery = useQuery({
    queryKey: [
      'analytics',
      'recurring',
      range.start,
      range.end,
      repositoryId,
      recurringOffset,
    ],
    queryFn: ({ signal }) =>
      fetchRecurringFindings(
        {
          start: range.start,
          end: range.end,
          repositoryId,
          limit: RECURRING_PAGE_SIZE,
          offset: recurringOffset,
        },
        signal,
      ),
    enabled: enabled && Boolean(reviewQuery.data),
    staleTime: 30_000,
    retry: shouldRetryAnalytics,
  });

  const insightsQuery = useQuery({
    queryKey: ['analytics', 'insights', range.start, range.end],
    queryFn: ({ signal }) =>
      fetchAnalyticsInsights({ start: range.start, end: range.end }, signal),
    enabled: enabled && Boolean(reviewQuery.data),
    staleTime: 60_000,
    retry: shouldRetryAnalytics,
  });

  const gated = status !== 'enabled';
  const featureBlocked = isFeatureDisabled(reviewQuery.error);

  if (featureBlocked) {
    return (
      <div className="w-full max-w-[1200px] mx-auto p-4 md:p-6 lg:p-8">
        <PageHeader
          title="Analytics"
          support="What AI review is finding across your repositories: severity, verification, files and recurring problems."
        />
        <FeatureUnavailable
          variant="page"
          status={gated ? status : 'disabled'}
          message={apiErrorMessage(reviewQuery.error) || message}
          title="Analytics is unavailable"
        />
      </div>
    );
  }

  const data = reviewQuery.data;
  const totals = data?.totals;
  const verification = data?.verification;

  const setRecurringOffset = (offset: number) => {
    setRecurringState({ scope: recurringScope, offset });
  };

  const refresh = () => {
    void reviewQuery.refetch();
    void recurringQuery.refetch();
    if (insightsQuery.data) void insightsQuery.refetch();
  };

  const repositories = repositoriesQuery.data ?? [];

  return (
    <div className="w-full max-w-[1200px] mx-auto p-4 md:p-6 lg:p-8 space-y-6">
      <PageHeader
        title="Analytics"
        support="What code review is finding across your repositories: findings and their severity, verification outcomes, affected files, recurring problems and deterministic observations."
      />

      {gated && (
        <div
          role="status"
          className="rounded-xl border border-warning/30 bg-warning/10 p-3 text-xs leading-relaxed text-foreground"
        >
          Analytics is currently disabled for most users, but the API answered this request for
          your account. The figures below are live; other users may not have access.
        </div>
      )}

      <RangeToolbar
        controller={controller}
        isFetching={
          reviewQuery.isFetching ||
          recurringQuery.isFetching ||
          insightsQuery.isFetching
        }
        onRefresh={refresh}
      >
        <RepositoryFilter
          value={repositoryId}
          repositories={repositories}
          isLoading={repositoriesQuery.isPending && enabled}
          onChange={(next) => {
            setRepositoryId(next);
            setRecurringState({ scope: '', offset: 0 });
          }}
        />
      </RangeToolbar>

      {reviewQuery.isPending ? (
        <div className="space-y-6">
          <SkeletonCard count={4} />
          <SkeletonCard count={4} />
          <SkeletonList count={2} height="h-72" />
        </div>
      ) : reviewQuery.isError ? (
        <AnalyticsErrorState
          error={reviewQuery.error}
          onRetry={() => {
            void reviewQuery.refetch();
          }}
        />
      ) : data && totals && verification ? (
        <>
          <StatGroup
            label="Review activity"
            description={
              totals.last_review_at
                ? 'Most recent review: ' + formatDayLong(totals.last_review_at)
                : 'No reviews in this window'
            }
            columns={4}
          >
            <KpiTile
              label="Reviews"
              value={formatInteger(totals.reviews)}
              sub="Dated by completion, else creation"
              icon={<Activity size={16} />}
              tone="brand"
            />
            <KpiTile
              label="Completed"
              value={formatInteger(totals.reviews_completed)}
              sub={
                shareOf(totals.reviews_completed, totals.reviews) === null
                  ? 'No reviews in this window'
                  : formatPercent(shareOf(totals.reviews_completed, totals.reviews)) +
                    ' of reviews'
              }
              icon={<CheckCircle2 size={16} />}
              tone="success"
            />
            <KpiTile
              label="Failed"
              value={formatInteger(totals.reviews_failed)}
              sub={
                shareOf(totals.reviews_failed, totals.reviews) === null
                  ? 'No reviews in this window'
                  : formatPercent(shareOf(totals.reviews_failed, totals.reviews)) + ' of reviews'
              }
              icon={<AlertTriangle size={16} />}
              tone="error"
            />
            <KpiTile
              label="Pull requests"
              value={formatInteger(totals.pull_requests)}
              sub="Distinct pull requests with reviews"
              icon={<GitPullRequest size={16} />}
              tone="info"
            />
          </StatGroup>

          <StatGroup
            label="Findings and verification"
            description="Findings are deduplicated per review on fingerprint; suggestions are excluded."
            columns={4}
          >
            <KpiTile
              label="Findings"
              value={formatInteger(totals.findings)}
              sub={formatInteger(totals.suggestions) + ' suggestions excluded'}
              icon={<Bug size={16} />}
              tone="error"
            />
            <KpiTile
              label="Reviews with findings"
              value={formatInteger(totals.reviews_with_findings)}
              sub={
                shareOf(totals.reviews_with_findings, totals.reviews) === null
                  ? 'No reviews in this window'
                  : formatPercent(shareOf(totals.reviews_with_findings, totals.reviews)) +
                    ' of reviews'
              }
              icon={<Bug size={16} />}
              tone="warning"
            />
            <KpiTile
              label="Verification coverage"
              value={formatPercent(verification.coverage)}
              sub={
                verification.coverage === null
                  ? 'Not measured in this window'
                  : formatInteger(verification.reviews_measured) +
                    ' of ' +
                    formatInteger(verification.reviews_in_range) +
                    ' reviews measured'
              }
              unavailable={verification.coverage === null}
              icon={<ShieldCheck size={16} />}
            />
            <KpiTile
              label="Verified findings"
              value={formatInteger(verification.verified_findings)}
              sub={
                'of ' +
                formatInteger(verification.total_findings) +
                ' findings on measured reviews'
              }
              icon={<CheckCircle2 size={16} />}
              tone="success"
            />
          </StatGroup>

          <div className="grid gap-4 xl:grid-cols-2">
            <ReviewVolumeChart daily={data.daily} />
            <FindingsTrendChart daily={data.daily} />
          </div>

          <div className="grid gap-4 xl:grid-cols-2">
            <SeverityMixPanel severity={data.severity} />
            <CategoryPanel categories={data.categories} />
          </div>

          <RepositoryBreakdownTable
            rows={data.repositories}
            attributionNote={data.attribution.note}
          />

          <div className="grid gap-4 xl:grid-cols-3">
            <div className="xl:col-span-1">
              <VerificationPanel verification={verification} />
            </div>
            <div className="xl:col-span-2">
              <FileRankingTable
                rows={data.files.items}
                note={data.files.note}
                truncated={data.files.truncated}
                limit={data.files.limit}
              />
            </div>
          </div>

          <RecurringFindingsPanel
            page={recurringQuery.data}
            isLoading={recurringQuery.isPending && enabled}
            isFetching={recurringQuery.isFetching}
            error={recurringQuery.error}
            onRetry={() => {
              void recurringQuery.refetch();
            }}
            onOffsetChange={setRecurringOffset}
          />

          <InsightsPanel
            scope="review"
            data={insightsQuery.data}
            isLoading={enabled && insightsQuery.isPending && Boolean(data)}
            error={insightsQuery.error}
            onRetry={() => {
              void insightsQuery.refetch();
            }}
            scopeNote={
              repositoryId
                ? 'Observations cover all repositories in this window; the repository filter is not applied to them.'
                : undefined
            }
          />

          <p className="text-[11px] leading-relaxed text-muted-foreground">
            All figures cover the selected UTC window and update as a unit. A day with no reviews or
            findings is a recorded zero, not a gap.
          </p>
        </>
      ) : null}
    </div>
  );
}
