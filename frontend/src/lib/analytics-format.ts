/**
 * Display formatting for the analytics dashboards.
 *
 * `null` means the backend could not compute the metric (no requests, no
 * measured reviews). It renders as an em dash and never as a confirmed zero,
 * matching the existing `metricDisplay` rule used on /dashboard.
 */

const INTEGER = new Intl.NumberFormat('en-US', { maximumFractionDigits: 0 });
const COMPACT = new Intl.NumberFormat('en-US', {
  notation: 'compact',
  maximumFractionDigits: 1,
});

export function formatInteger(value: number | null | undefined): string {
  return typeof value === 'number' && Number.isFinite(value)
    ? INTEGER.format(value)
    : '—';
}

export function formatCompact(value: number | null | undefined): string {
  return typeof value === 'number' && Number.isFinite(value)
    ? COMPACT.format(value)
    : '—';
}

/**
 * Recorded cost is small by nature; up to four decimals keep a non-zero
 * amount from rounding to $0.00.
 */
export function formatUsd(value: number | null | undefined): string {
  if (typeof value !== 'number' || !Number.isFinite(value)) return '—';
  const digits = value === 0 ? 2 : Math.abs(value) < 0.01 ? 4 : Math.abs(value) < 1 ? 3 : 2;
  return `$${value.toLocaleString('en-US', {
    minimumFractionDigits: 2,
    maximumFractionDigits: digits,
  })}`;
}

/** Ratio in 0..1 to a percentage string. Null stays unknown. */
export function formatPercent(
  ratio: number | null | undefined,
  digits = 1,
): string {
  if (typeof ratio !== 'number' || !Number.isFinite(ratio)) return '—';
  return `${(ratio * 100).toFixed(digits)}%`;
}

export function formatLatency(ms: number | null | undefined): string {
  if (typeof ms !== 'number' || !Number.isFinite(ms)) return '—';
  if (ms >= 1000) return `${(ms / 1000).toFixed(2)} s`;
  return `${Math.round(ms)} ms`;
}

const DAY_SHORT = new Intl.DateTimeFormat('en-US', {
  month: 'short',
  day: 'numeric',
  timeZone: 'UTC',
});
const DAY_LONG = new Intl.DateTimeFormat('en-US', {
  month: 'short',
  day: 'numeric',
  year: 'numeric',
  timeZone: 'UTC',
});

function utcDate(iso: string | null | undefined): Date | null {
  if (!iso) return null;
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? null : date;
}

/** `YYYY-MM-DD` (or any ISO instant) to a short UTC day label. */
export function formatDay(iso: string | null | undefined): string {
  const date = utcDate(iso);
  return date ? DAY_SHORT.format(date) : '—';
}

export function formatDayLong(iso: string | null | undefined): string {
  const date = utcDate(iso);
  return date ? DAY_LONG.format(date) : '—';
}

export function formatRangeLong(startIso: string, endIso: string): string {
  const start = utcDate(startIso);
  const end = utcDate(endIso);
  if (!start || !end) return 'Selected window';
  if (start.toISOString().slice(0, 10) === end.toISOString().slice(0, 10)) {
    return DAY_LONG.format(start);
  }
  return `${DAY_LONG.format(start)} – ${DAY_LONG.format(end)}`;
}

export function formatRangeShort(startIso: string, endIso: string): string {
  const start = utcDate(startIso);
  const end = utcDate(endIso);
  if (!start || !end) return 'Selected window';
  return `${DAY_SHORT.format(start)} – ${DAY_SHORT.format(end)}`;
}

export function pluralCount(count: number, singular: string, plural?: string): string {
  const safe = Number.isFinite(count) ? count : 0;
  return `${formatInteger(safe)} ${safe === 1 ? singular : (plural ?? `${singular}s`)}`;
}

/** Share of a total, or null when no denominator exists. */
export function shareOf(part: number, total: number): number | null {
  if (!Number.isFinite(part) || !Number.isFinite(total) || total <= 0) return null;
  return part / total;
}

/**
 * Insight metric values are typed by the API (`ratio`, `count`, `usd`, `ms`).
 * Formatting follows those declared units; the insight wording itself is
 * always rendered verbatim and never regenerated here.
 */
export function formatMetricValue(value: unknown, unit: string): string {
  if (unit === 'ratio' && typeof value === 'number') return formatPercent(value);
  if (unit === 'usd' && typeof value === 'number') return formatUsd(value);
  if (unit === 'ms' && typeof value === 'number') return formatLatency(value);
  if (typeof value === 'number') return formatInteger(value);
  if (typeof value === 'string') return value;
  if (value === null || value === undefined) return '—';
  return JSON.stringify(value);
}