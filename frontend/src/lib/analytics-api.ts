/**
 * Client for the Phase 3 read-side analytics endpoints.
 *
 * Uses the shared authenticated `apiClient` (same-origin `/api/v1` proxy in
 * the default deployment, HttpOnly cookie + in-memory bearer handling, the
 * project-wide 401 interceptor). Response types mirror the backend payloads
 * exactly; nothing here re-aggregates or renames a server figure.
 */

import { apiClient } from './api';
import {
  ANALYTICS_PATHS,
  analyticsParams,
  type AnalyticsQueryInput,
} from './analytics-range';

export interface AnalyticsRangeMeta {
  start: string;
  end: string;
  days: number;
  max_days: number;
  default_applied: boolean;
}

export interface UsageSourceTotals {
  requests: number;
  input_tokens: number;
  output_tokens: number;
  cost_usd: number;
}

export interface UsageTotals {
  requests: number;
  success: number;
  errors: number;
  other_statuses: number;
  input_tokens: number;
  output_tokens: number;
  total_tokens: number;
  cost_usd: number;
  avg_latency_ms: number | null;
  fallback_requests: number;
  error_rate: number | null;
}

export interface UsageProviderRow extends UsageSourceTotals {
  provider: string | null;
}

export interface UsageModelRow extends UsageSourceTotals {
  model: string | null;
}

export interface UsageSurfaceRow extends UsageSourceTotals {
  surface: string;
}

export interface UsageDailyPoint {
  date: string;
  requests: number;
  input_tokens: number;
  output_tokens: number;
  cost_usd: number;
  success: number;
  errors: number;
}

export interface UsageAnalytics {
  range: AnalyticsRangeMeta;
  filters: {
    provider: string | null;
    model: string | null;
    surface: string | null;
  };
  totals: UsageTotals;
  usage_sources: {
    provider: UsageSourceTotals;
    estimated: UsageSourceTotals;
    missing: UsageSourceTotals;
    unknown: UsageSourceTotals;
  };
  providers: UsageProviderRow[];
  models: {
    items: UsageModelRow[];
    limit: number;
    truncated: boolean;
  };
  surfaces: UsageSurfaceRow[];
  attribution: {
    scope: string;
    cost_basis: string;
    note: string;
  };
  daily: UsageDailyPoint[];
}

export interface ReviewTotals {
  reviews: number;
  reviews_completed: number;
  reviews_failed: number;
  reviews_other_status: number;
  pull_requests: number;
  repositories: number;
  findings: number;
  suggestions: number;
  reviews_with_findings: number;
  last_review_at: string | null;
}

export interface SeverityCounts {
  critical: number;
  high: number;
  medium: number;
  low: number;
  other: number;
}

export interface FindingCategoryRow {
  category: string;
  findings: number;
  suggestions: number;
}

export interface ReviewDailyPoint {
  date: string;
  reviews: number;
  reviews_completed: number;
  reviews_failed: number;
  findings: number;
  suggestions: number;
  critical: number;
}

export interface RepositoryAnalyticsRow {
  repository_id: string;
  repository_full_name: string | null;
  removed: boolean;
  reviews: number;
  reviews_completed: number;
  reviews_failed: number;
  findings: number;
  suggestions: number;
  critical: number;
  high: number;
  medium: number;
  low: number;
  other_severity: number;
  last_review_at: string | null;
  attribution: string;
}

export interface FileFindingRankRow {
  path: string;
  reviews_with_findings: number;
  findings: number;
  max_severity: string | null;
}

export interface VerificationSummary {
  reviews_measured: number;
  reviews_in_range: number;
  coverage: number | null;
  verified_findings: number;
  total_findings: number;
  rejected_findings: number;
  hallucinations_detected: number;
  false_positives_filtered: number;
  avg_confidence: number | null;
  attribution: string;
}

export interface ReviewAnalytics {
  range: AnalyticsRangeMeta;
  filters: { repository_id: string | null };
  totals: ReviewTotals;
  severity: SeverityCounts;
  categories: FindingCategoryRow[];
  daily: ReviewDailyPoint[];
  repositories: RepositoryAnalyticsRow[];
  files: {
    items: FileFindingRankRow[];
    limit: number;
    truncated: boolean;
    ranking: string;
    note: string;
  };
  verification: VerificationSummary;
  attribution: {
    repositories: string;
    note: string;
  };
}

export interface RecurringFindingLatest {
  review_id: string;
  repository_id: string;
  repository_full_name: string | null;
  date: string | null;
  path: string | null;
  category: string | null;
  severity: string | null;
  title: string | null;
  description: string | null;
}

export interface RecurringFinding {
  fingerprint: string;
  review_count: number;
  repository_count: number;
  first_seen: string | null;
  last_seen: string | null;
  max_severity: string | null;
  latest: RecurringFindingLatest;
}

export interface RecurringFindingsPage {
  range: AnalyticsRangeMeta;
  filters: { repository_id: string | null };
  pagination: {
    limit: number;
    offset: number;
    returned: number;
    total: number;
    has_more: boolean;
  };
  items: RecurringFinding[];
  excluded: {
    findings_without_fingerprint: number;
    pathless_findings: number;
    verified_findings_considered: number;
    note: string;
  };
}

export interface AnalyticsInsight {
  id: string;
  severity: string;
  title: string;
  detail: string;
  metric: {
    name: string;
    value: unknown;
    unit: string;
    sample_size: number;
  };
  evidence?: Record<string, unknown>;
}

export interface SuppressedInsight {
  id: string;
  reason: string;
  actual: unknown;
  required: unknown;
}

export interface AnalyticsInsightsResponse {
  range: AnalyticsRangeMeta;
  insights: AnalyticsInsight[];
  suppressed: SuppressedInsight[];
  coverage: {
    requests: number;
    reviews: number;
    findings: number;
    recurring_findings: number;
  };
  note: string;
}

export function fetchUsageAnalytics(
  input: AnalyticsQueryInput,
  signal?: AbortSignal,
): Promise<UsageAnalytics> {
  return apiClient
    .get<UsageAnalytics>(ANALYTICS_PATHS.usage, {
      params: analyticsParams(input),
      signal,
    })
    .then((response) => response.data);
}

export function fetchReviewAnalytics(
  input: AnalyticsQueryInput,
  signal?: AbortSignal,
): Promise<ReviewAnalytics> {
  return apiClient
    .get<ReviewAnalytics>(ANALYTICS_PATHS.reviews, {
      params: analyticsParams(input),
      signal,
    })
    .then((response) => response.data);
}

export function fetchRecurringFindings(
  input: AnalyticsQueryInput,
  signal?: AbortSignal,
): Promise<RecurringFindingsPage> {
  return apiClient
    .get<RecurringFindingsPage>(ANALYTICS_PATHS.recurring, {
      params: analyticsParams(input),
      signal,
    })
    .then((response) => response.data);
}

export function fetchAnalyticsInsights(
  input: AnalyticsQueryInput,
  signal?: AbortSignal,
): Promise<AnalyticsInsightsResponse> {
  return apiClient
    .get<AnalyticsInsightsResponse>(ANALYTICS_PATHS.insights, {
      params: analyticsParams(input),
      signal,
    })
    .then((response) => response.data);
}