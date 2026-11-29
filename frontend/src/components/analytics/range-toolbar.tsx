'use client';

import { type ReactNode } from 'react';
import { RefreshCw } from 'lucide-react';
import { SegmentedControl } from '@/components/admin/metrics';
import { Panel } from '@/components/shared/panel';
import { formatRangeLong } from '@/lib/analytics-format';
import { MAX_RANGE_DAYS } from '@/lib/analytics-range';
import type { AnalyticsRangeController } from '@/lib/use-analytics-range';

/**
 * One range control shared by both dashboards. Presets are explicit day
 * counts; a custom window is validated before it can replace the active one,
 * and the applied window is always spelled out so the page can never be read
 * as showing a different period than the API returned.
 */
export function RangeToolbar({
  controller,
  isFetching,
  onRefresh,
  children,
}: {
  controller: AnalyticsRangeController;
  isFetching?: boolean;
  onRefresh?: () => void;
  children?: ReactNode;
}) {
  const {
    range,
    activePreset,
    customOpen,
    from,
    to,
    error,
    days,
    presets,
    selectPreset,
    openCustom,
    closeCustom,
    setFrom,
    setTo,
    applyCustom,
  } = controller;

  const presetKey = presets.find((preset) => preset.days === activePreset)?.key;
  const value = presetKey ?? 'custom';
  const options = [
    ...presets.map((preset) => ({ key: preset.key, label: preset.label })),
    { key: 'custom', label: 'Custom' },
  ];

  return (
    <Panel className="p-3 sm:p-4">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-3">
        <SegmentedControl
          ariaLabel="Analytics date range"
          value={value}
          onChange={(key) => {
            if (key === 'custom') {
              openCustom();
              return;
            }
            const next = presets.find((preset) => preset.key === key);
            if (next) selectPreset(next.days);
          }}
          options={options}
        />

        <p className="text-xs text-muted-foreground">
          <span className="admin-figure font-medium text-foreground">
            {formatRangeLong(range.start, range.end)}
          </span>
          <span className="mx-1.5 text-border">/</span>
          {days} UTC days
        </p>

        {children}

        {onRefresh && (
          <button
            type="button"
            onClick={onRefresh}
            disabled={isFetching}
            className="ml-auto inline-flex h-9 cursor-pointer items-center gap-1.5 rounded-lg border border-border px-3 text-sm font-medium text-foreground/80 transition-colors hover:bg-surface-2 hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand disabled:cursor-not-allowed disabled:opacity-50"
          >
            <RefreshCw size={14} className={isFetching ? 'animate-spin' : undefined} aria-hidden="true" />
            {isFetching ? 'Updating' : 'Refresh'}
          </button>
        )}
      </div>

      {customOpen && (
        <form
          className="mt-3 flex flex-wrap items-end gap-x-3 gap-y-2 border-t border-border pt-3"
          onSubmit={(event) => {
            event.preventDefault();
            applyCustom();
          }}
        >
          <label className="flex flex-col gap-1">
            <span className="admin-label">Start date</span>
            <input
              type="date"
              value={from}
              max={to || undefined}
              onChange={(event) => setFrom(event.target.value)}
              aria-invalid={Boolean(error)}
              className="h-9 rounded-lg border border-border bg-surface-1 px-2.5 text-sm text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand"
            />
          </label>
          <label className="flex flex-col gap-1">
            <span className="admin-label">End date</span>
            <input
              type="date"
              value={to}
              min={from || undefined}
              onChange={(event) => setTo(event.target.value)}
              aria-invalid={Boolean(error)}
              className="h-9 rounded-lg border border-border bg-surface-1 px-2.5 text-sm text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand"
            />
          </label>
          <button
            type="submit"
            className="h-9 cursor-pointer rounded-lg bg-brand px-3 text-sm font-medium text-brand-foreground transition-opacity hover:opacity-90 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand focus-visible:ring-offset-2 focus-visible:ring-offset-background"
          >
            Apply range
          </button>
          <button
            type="button"
            onClick={closeCustom}
            className="h-9 cursor-pointer rounded-lg px-3 text-sm font-medium text-muted-foreground transition-colors hover:bg-surface-2 hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand"
          >
            Cancel
          </button>
          {error && (
            <p role="alert" aria-live="polite" className="pb-2 text-xs font-medium text-error">
              {error}
            </p>
          )}
          <p className="w-full text-[11px] text-muted-foreground">
            UTC calendar days, inclusive of both dates. Maximum {MAX_RANGE_DAYS} days.
          </p>
        </form>
      )}
    </Panel>
  );
}
