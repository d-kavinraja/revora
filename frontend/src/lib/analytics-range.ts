/**
 * Pure range and query helpers for the Phase 3 read-side analytics APIs.
 *
 * Kept free of React, axios and browser globals so the date-range rules can be
 * exercised by the existing `node --test` suite. The backend treats a naive
 * timestamp as UTC, so every value produced here is an explicit UTC instant:
 * the dashboard can never quietly shift a range by the viewer's time zone.
 */

export const MAX_RANGE_DAYS = 365;
export const DEFAULT_RANGE_DAYS = 30;

export type RangePresetKey = '7d' | '30d' | '90d' | '365d';

export const RANGE_PRESETS: ReadonlyArray<{
  key: RangePresetKey;
  days: number;
  label: string;
}> = [
  { key: '7d', days: 7, label: '7 days' },
  { key: '30d', days: 30, label: '30 days' },
  { key: '90d', days: 90, label: '90 days' },
  { key: '365d', days: 365, label: '365 days' },
];

/** Paths are relative to the apiClient base (`/api/v1` in proxy mode). */
export const ANALYTICS_PATHS = {
  usage: '/analytics/usage',
  reviews: '/analytics/reviews',
  recurring: '/analytics/findings/recurring',
  insights: '/analytics/insights',
} as const;

export interface ResolvedRange {
  start: string;
  end: string;
}

export interface RangeValidation {
  range: ResolvedRange | null;
  error: string | null;
}

export interface AnalyticsQueryInput extends Partial<ResolvedRange> {
  provider?: string | null;
  model?: string | null;
  surface?: string | null;
  repositoryId?: string | null;
  limit?: number;
  offset?: number;
}

const DAY_MS = 86_400_000;
const DATE_ONLY = /^(\d{4})-(\d{2})-(\d{2})$/;

function utcStartOfDay(value: Date): Date {
  return new Date(
    Date.UTC(value.getUTCFullYear(), value.getUTCMonth(), value.getUTCDate()),
  );
}

/**
 * The window the API applies when no range is supplied: today plus the
 * preceding N-1 UTC calendar days, so `days` daily buckets are returned.
 * Sending it explicitly keeps the chart title and the payload in agreement.
 */
export function resolvePresetRange(days: number, now: Date = new Date()): ResolvedRange {
  const requested = Number.isFinite(days) ? Math.trunc(days) : DEFAULT_RANGE_DAYS;
  const clamped = Math.min(Math.max(requested || DEFAULT_RANGE_DAYS, 1), MAX_RANGE_DAYS);
  const start = new Date(
    utcStartOfDay(now).getTime() - (clamped - 1) * DAY_MS,
  );
  return { start: start.toISOString(), end: now.toISOString() };
}

export function defaultRange(now: Date = new Date()): ResolvedRange {
  return resolvePresetRange(DEFAULT_RANGE_DAYS, now);
}

/** Strict `YYYY-MM-DD` parsing, including real-calendar validation. */
export function parseDateOnly(value: string): Date | null {
  const match = DATE_ONLY.exec(value.trim());
  if (!match) return null;
  const year = Number(match[1]);
  const month = Number(match[2]);
  const day = Number(match[3]);
  const date = new Date(Date.UTC(year, month - 1, day));
  if (
    date.getUTCFullYear() !== year ||
    date.getUTCMonth() !== month - 1 ||
    date.getUTCDate() !== day
  ) {
    return null;
  }
  return date;
}

/** Inclusive UTC calendar days touched by a window. */
export function inclusiveUtcDays(startIso: string, endIso: string): number | null {
  const start = new Date(startIso);
  const end = new Date(endIso);
  if (Number.isNaN(start.getTime()) || Number.isNaN(end.getTime())) return null;
  return Math.floor((utcStartOfDay(end).getTime() - utcStartOfDay(start).getTime()) / DAY_MS) + 1;
}

/**
 * A custom date-only range becomes the full UTC day at both ends, so the
 * final day is included instead of silently cut at midnight.
 */
export function resolveCustomRange(fromDate: string, toDate: string): RangeValidation {
  if (!fromDate || !toDate) {
    return { range: null, error: 'Choose both a start date and an end date.' };
  }
  const from = parseDateOnly(fromDate);
  const to = parseDateOnly(toDate);
  if (!from || !to) {
    return { range: null, error: 'Enter both dates as YYYY-MM-DD.' };
  }
  if (from.getTime() > to.getTime()) {
    return { range: null, error: 'The start date must be on or before the end date.' };
  }
  const days = Math.floor((to.getTime() - from.getTime()) / DAY_MS) + 1;
  if (days > MAX_RANGE_DAYS) {
    return {
      range: null,
      error: `Choose a window of ${MAX_RANGE_DAYS} days or fewer (this one is ${days}).`,
    };
  }
  return {
    range: {
      start: from.toISOString(),
      end: new Date(to.getTime() + DAY_MS - 1).toISOString(),
    },
    error: null,
  };
}

/** `YYYY-MM-DD` value for an <input type="date"> from any ISO instant. */
export function toDateInputValue(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return '';
  return date.toISOString().slice(0, 10);
}

/**
 * Only parameters the caller actually set are sent. Empty strings are
 * dropped rather than forwarded as a filter on an empty provider name.
 */
export function analyticsParams(input: AnalyticsQueryInput): Record<string, string | number> {
  const params: Record<string, string | number> = {};
  if (input.start) params.start = input.start;
  if (input.end) params.end = input.end;
  const provider = input.provider?.trim();
  if (provider) params.provider = provider;
  const model = input.model?.trim();
  if (model) params.model = model;
  const surface = input.surface?.trim();
  if (surface) params.surface = surface;
  const repositoryId = input.repositoryId?.trim();
  if (repositoryId) params.repository_id = repositoryId;
  if (typeof input.limit === 'number') params.limit = input.limit;
  if (typeof input.offset === 'number') params.offset = input.offset;
  return params;
}

export function buildAnalyticsQuery(input: AnalyticsQueryInput): string {
  const params = analyticsParams(input);
  return Object.entries(params)
    .map(([key, value]) => `${encodeURIComponent(key)}=${encodeURIComponent(String(value))}`)
    .join('&');
}

/** Stable identity for a window, used in React Query keys. */
export function rangeKey(range: ResolvedRange): string {
  return `${range.start}/${range.end}`;
}