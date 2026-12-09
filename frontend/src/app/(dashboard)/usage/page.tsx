'use client';

import { useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { api } from '@/lib/api';
import { useLocalMode } from '@/lib/use-local-mode';
import { LocalUsageView } from '@/components/analytics/local-usage-view';
import { Activity, AlertTriangle, ArrowLeftRight, Coins, Hash, Timer, Zap } from 'lucide-react';
import { KpiTile, StatGroup } from '@/components/admin/metrics';
import { PageHeader } from '@/components/shared/page-header';
import { FeatureUnavailable } from '@/components/shared/feature-unavailable';
import { SkeletonCard, SkeletonList } from '@/components/shared/skeleton';
import { featureState, usePlatformFeatures } from '@/lib/use-platform-features';
import { useAnalyticsRange } from '@/lib/use-analytics-range';
import { useClientMounted } from '@/lib/use-client-mounted';
import { fetchAnalyticsInsights, fetchUsageAnalytics } from '@/lib/analytics-api';
import {
  formatInteger,
  formatLatency,
  formatPercent,
  formatUsd,
  shareOf,
} from '@/lib/analytics-format';
import { shouldRetryAnalytics } from '@/lib/analytics-errors';
import { apiErrorMessage } from '@/lib/api-transport';
import { AnalyticsErrorState, isFeatureDisabled } from '@/components/analytics/analytics-states';
import { InsightsPanel } from '@/components/analytics/insights-panel';
import { RangeToolbar } from '@/components/analytics/range-toolbar';
import {
  UsageFilters,
  type UsageFilterOptions,
  type UsageFilterSelection,
} from '@/components/analytics/usage-filters';
import { RequestsTrendChart, TokensAndCostChart } from '@/components/analytics/usage-charts';
import { UsageBreakdownPanels, UsageSourcesPanel } from '@/components/analytics/usage-breakdown';

function mergeOptions(
  previous: string[],
  incoming: Array<string | null>,
  selected: string | null,
): string[] {
  const next = new Set(previous);
  incoming.forEach((value) => {
    if (value) next.add(value);
  });
  if (selected) next.add(selected);
  const sorted = Array.from(next).sort((a, b) => a.localeCompare(b));
  const unchanged =
    sorted.length === previous.length && sorted.every((value, index) => value === previous[index]);
  return unchanged ? previous : sorted;
}

export default function UsagePage() {
  return useLocalMode() ? <LocalUsagePage /> : <UsageAnalyticsPage />;
}

/** Local Workspace mode: telemetry computed from this machine's real runs. */
function LocalUsagePage() {
  const { data, isPending } = useQuery({
    queryKey: ['workspace', 'local', 'usage'],
    queryFn: () => api.getLocalUsage(),
    staleTime: 15_000,
    retry: 1,
  });
  if (isPending) {
    return (
      <div className="space-y-4">
        <SkeletonCard />
        <SkeletonList count={4} />
      </div>
    );
  }
  return <LocalUsageView data={data} />;
}

function UsageAnalyticsPage() {
  const controller = useAnalyticsRange();
  const { range } = controller;
  const [filters, setFilters] = useState<UsageFilterSelection>({
    provider: null,
    model: null,
    surface: null,
  });

  const { data: features } = usePlatformFeatures();
  const { status, message } = featureState(features, 'usage');
  // Fetch regardless of the cosmetic flag: the server 503 is the real gate,
  // and admins bypass it, so a disabled flag must not hide data the API serves.
  const enabled = useClientMounted();

  const usageQuery = useQuery({
    queryKey: [
      'analytics',
      'usage',
      range.start,
      range.end,
      filters.provider,
      filters.model,
      filters.surface,
    ],
    queryFn: ({ signal }) =>
      fetchUsageAnalytics(
        {
          start: range.start,
          end: range.end,
          provider: filters.provider,
          model: filters.model,
          surface: filters.surface,
        },
        signal,
      ),
    enabled,
    staleTime: 30_000,
    retry: shouldRetryAnalytics,
  });

  const insightsQuery = useQuery({
    queryKey: ['analytics', 'insights', range.start, range.end],
    queryFn: ({ signal }) =>
      fetchAnalyticsInsights({ start: range.start, end: range.end }, signal),
    enabled: enabled && Boolean(usageQuery.data),
    staleTime: 60_000,
    retry: shouldRetryAnalytics,
  });

  const data = usageQuery.data;
  const totals = data?.totals;

  const options = useMemo<UsageFilterOptions>(() => {
    return {
      providers: mergeOptions([], data?.providers.map((row) => row.provider) ?? [], filters.provider),
      models: mergeOptions([], data?.models.items.map((row) => row.model) ?? [], filters.model),
      surfaces: mergeOptions([], data?.surfaces.map((row) => row.surface) ?? [], filters.surface),
    };
  }, [data, filters.provider, filters.model, filters.surface]);

  const gated = status !== 'enabled';
  const featureBlocked = isFeatureDisabled(usageQuery.error);

  if (featureBlocked) {
    return (
      <div className="w-full max-w-[1200px] mx-auto p-4 md:p-6 lg:p-8">
        <PageHeader
          title="Usage"
          support="Account-level AI activity: volume, providers, models, tokens and recorded cost."
        />
        <FeatureUnavailable
          variant="page"
          status={gated ? status : 'disabled'}
          message={apiErrorMessage(usageQuery.error) || message}
          title="Usage is unavailable"
        />
      </div>
    );
  }

  const hasFilters = Boolean(filters.provider || filters.model || filters.surface);
  const successShare = totals ? shareOf(totals.success, totals.requests) : null;

  const refresh = () => {
    void usageQuery.refetch();
    if (insightsQuery.data) void insightsQuery.refetch();
  };

  return (
    <div className="w-full max-w-[1200px] mx-auto p-4 md:p-6 lg:p-8 space-y-6">
      <PageHeader
        title="Usage"
        support="How much AI work the account performed, on which providers and models, and how trustworthy the recorded figures are. Usage is account-level and is not attributed to repositories."
      />

      {gated && (
        <div
          role="status"
          className="rounded-xl border border-warning/30 bg-warning/10 p-3 text-xs leading-relaxed text-foreground"
        >
          Usage is currently disabled for most users, but the API answered this request for your
          account. The figures below are live; other users may not have access.
        </div>
      )}

      <RangeToolbar
        controller={controller}
        isFetching={usageQuery.isFetching || insightsQuery.isFetching}
        onRefresh={refresh}
      />

      <UsageFilters
        selection={filters}
        options={options}
        onChange={setFilters}
        onReset={() => setFilters({ provider: null, model: null, surface: null })}
      />

      {usageQuery.isPending ? (
        <div className="space-y-6">
          <SkeletonCard count={4} />
          <SkeletonCard count={4} />
          <SkeletonList count={2} height="h-72" />
        </div>
      ) : usageQuery.isError ? (
        <AnalyticsErrorState
          error={usageQuery.error}
          onRetry={() => {
            void usageQuery.refetch();
          }}
        />
      ) : data && totals ? (
        <>
          <StatGroup
            label="Volume and reliability"
            description="One row per recorded AI request in the selected window."
            columns={4}
          >
            <KpiTile
              label="Requests"
              value={formatInteger(totals.requests)}
              sub="Recorded AI requests in this window"
              icon={<Zap size={16} />}
              tone="brand"
            />
            <KpiTile
              label="Succeeded"
              value={formatInteger(totals.success)}
              sub={
                successShare === null
                  ? 'No requests in this window'
                  : formatPercent(successShare) + ' of requests'
              }
              icon={<Activity size={16} />}
              tone="success"
            />
            <KpiTile
              label="Failed"
              value={formatInteger(totals.errors)}
              sub={
                totals.error_rate === null
                  ? 'Failure rate not measured'
                  : formatPercent(totals.error_rate) + ' failure rate'
              }
              icon={<AlertTriangle size={16} />}
              tone="error"
            />
            <KpiTile
              label="Other statuses"
              value={formatInteger(totals.other_statuses)}
              sub="Neither success nor failure"
              icon={<ArrowLeftRight size={16} />}
              tone="warning"
            />
          </StatGroup>

          <StatGroup
            label="Tokens and cost"
            description="Recorded values, not estimates; cost basis is recorded."
            columns={4}
          >
            <KpiTile
              label="Total tokens"
              value={formatInteger(totals.total_tokens)}
              sub={
                formatInteger(totals.input_tokens) +
                ' in / ' +
                formatInteger(totals.output_tokens) +
                ' out'
              }
              icon={<Hash size={16} />}
              tone="info"
            />
            <KpiTile
              label="Recorded cost"
              value={formatUsd(totals.cost_usd)}
              sub="USD, account-level, as recorded"
              icon={<Coins size={16} />}
              tone="success"
            />
            <KpiTile
              label="Average latency"
              value={formatLatency(totals.avg_latency_ms)}
              sub={
                totals.avg_latency_ms === null
                  ? 'Not measured in this window'
                  : 'Mean across recorded requests'
              }
              unavailable={totals.avg_latency_ms === null}
              icon={<Timer size={16} />}
            />
            <KpiTile
              label="Fallback requests"
              value={formatInteger(totals.fallback_requests)}
              sub="Requests where a fallback was used"
              icon={<ArrowLeftRight size={16} />}
              tone="warning"
            />
          </StatGroup>

          <div className="grid gap-4 xl:grid-cols-2">
            <RequestsTrendChart daily={data.daily} />
            <TokensAndCostChart daily={data.daily} />
          </div>

          <UsageSourcesPanel usage={data} />

          <UsageBreakdownPanels
            providers={data.providers}
            models={data.models}
            surfaces={data.surfaces}
          />

          <InsightsPanel
            scope="usage"
            data={insightsQuery.data}
            isLoading={enabled && insightsQuery.isPending && Boolean(data)}
            error={insightsQuery.error}
            onRetry={() => {
              void insightsQuery.refetch();
            }}
            scopeNote={
              hasFilters
                ? 'Observations cover the whole account for this window; the filters above are not applied to them.'
                : undefined
            }
          />

          <p className="text-[11px] leading-relaxed text-muted-foreground">
            All figures cover the selected UTC window and update as a unit. The daily series fills
            every calendar day in the window; a day with no activity is a recorded zero, not a gap.
          </p>
        </>
      ) : null}
    </div>
  );
}
