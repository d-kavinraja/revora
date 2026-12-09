/**
 * Pure view-model helpers for the Local Repository Reviews page.
 *
 * Kept out of the React component so the history/filter/pagination rules are
 * unit-tested directly. All inputs are the raw API payload; nothing here
 * invents reviews or counts.
 */

import type {
  LocalReviewHistoryItem,
  LocalReviewHistoryPagination,
  LocalReviewHistorySummary,
  ReviewStatus,
} from './api';

export type LocalReviewFilter =
  | 'all'
  | 'in_progress'
  | 'completed'
  | 'failed'
  | 'cancelled';

export const LOCAL_REVIEW_FILTERS: { value: LocalReviewFilter; label: string }[] = [
  { value: 'all', label: 'All' },
  { value: 'in_progress', label: 'In progress' },
  { value: 'completed', label: 'Completed' },
  { value: 'failed', label: 'Failed' },
  { value: 'cancelled', label: 'Cancelled' },
];

export const ACTIVE_LOCAL_REVIEW_STATUSES: ReviewStatus[] = [
  'queued',
  'pending',
  'running',
];

export function isActiveLocalReviewStatus(status: string | null | undefined): boolean {
  return ACTIVE_LOCAL_REVIEW_STATUSES.includes(status as ReviewStatus);
}

/** Statuses grouped exactly like the backend history endpoint filters. */
export function filterMatchesStatus(
  filter: LocalReviewFilter,
  status: string | null | undefined,
): boolean {
  if (filter === 'all') return true;
  if (filter === 'in_progress') return isActiveLocalReviewStatus(status);
  if (filter === 'completed') return status === 'completed';
  if (filter === 'failed') return status === 'failed' || status === 'timed_out';
  if (filter === 'cancelled') return status === 'cancelled' || status === 'stopped';
  return true;
}

/** Repository-wide count shown on a filter pill (from the API summary). */
export function filterCount(
  summary: LocalReviewHistorySummary | null | undefined,
  filter: LocalReviewFilter,
): number {
  if (!summary) return 0;
  if (filter === 'all') return summary.total_reviews;
  if (filter === 'in_progress') return summary.in_progress;
  if (filter === 'completed') return summary.completed;
  if (filter === 'failed') return summary.failed;
  return summary.cancelled;
}

export function formatDuration(ms: number | null | undefined): string | null {
  if (ms == null || !Number.isFinite(ms) || ms < 0) return null;
  if (ms < 1000) return `${Math.round(ms)}ms`;
  const totalSeconds = Math.round(ms / 1000);
  if (totalSeconds < 60) return `${totalSeconds}s`;
  const minutes = Math.floor(totalSeconds / 60);
  const seconds = totalSeconds % 60;
  if (minutes < 60) return `${minutes}m ${String(seconds).padStart(2, '0')}s`;
  const hours = Math.floor(minutes / 60);
  return `${hours}h ${String(minutes % 60).padStart(2, '0')}m`;
}

/** One-line finding summary; never claims findings that are not persisted. */
export function findingsLabel(
  findings: LocalReviewHistoryItem['findings'] | null | undefined,
): string {
  if (!findings || findings.total <= 0) return 'No findings';
  const parts: string[] = [];
  if (findings.critical > 0) parts.push(`${findings.critical} critical`);
  if (findings.high > 0) parts.push(`${findings.high} high`);
  const rest = findings.total - findings.critical - findings.high;
  if (rest > 0) parts.push(`${rest} other`);
  if (parts.length === 0) return `${findings.total} findings`;
  return `${findings.total} finding${findings.total === 1 ? '' : 's'} · ${parts.join(' · ')}`;
}

export function latestExecutionLabel(
  item: Pick<LocalReviewHistoryItem, 'execution_count' | 'latest_execution'>,
): string {
  const count = item.execution_count ?? 0;
  const number = item.latest_execution?.execution_number;
  if (count <= 0 || number == null) return 'No executions';
  if (count === 1) return '1 execution';
  return `${count} executions · latest #${number}`;
}

export function paginationRange(
  pagination: LocalReviewHistoryPagination | null | undefined,
  loaded: number,
): { start: number; end: number; total: number } {
  const total = pagination?.total ?? 0;
  if (loaded <= 0 || total <= 0) return { start: 0, end: 0, total };
  return { start: 1, end: Math.min(loaded, total), total };
}

export function canLoadMore(
  pagination: LocalReviewHistoryPagination | null | undefined,
): boolean {
  return Boolean(pagination?.has_more);
}

/**
 * Append a page without duplicating rows.
 *
 * The backend pages by offset over a live table, so a review created while the
 * developer pages can shift a row across the boundary. De-duplicating by id
 * keeps the list stable when that happens.
 */
export function appendReviewPage<T extends { id: string }>(
  existing: T[],
  incoming: T[],
): T[] {
  if (incoming.length === 0) return existing;
  const seen = new Set(existing.map((item) => item.id));
  const merged = [...existing];
  for (const item of incoming) {
    if (seen.has(item.id)) continue;
    seen.add(item.id);
    merged.push(item);
  }
  return merged;
}

export function hasActiveReviews(
  reviews: Pick<LocalReviewHistoryItem, 'status'>[] | null | undefined,
): boolean {
  return Boolean(reviews?.some((review) => isActiveLocalReviewStatus(review.status)));
}

/** Human branch comparison used in headers and history rows. */
export function branchComparison(
  head: string | null | undefined,
  base: string | null | undefined,
): string | null {
  if (!head && !base) return null;
  if (head && base) return `${head} → ${base}`;
  return head ?? base ?? null;
}
