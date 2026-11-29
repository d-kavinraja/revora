'use client';

import { Panel } from '@/components/shared/panel';
import { formatInteger, formatPercent, shareOf } from '@/lib/analytics-format';
import type { SeverityCounts } from '@/lib/analytics-api';

const SEGMENTS: ReadonlyArray<{
  key: keyof SeverityCounts;
  label: string;
  fill: string;
  dot: string;
}> = [
  { key: 'critical', label: 'Critical', fill: 'bg-error', dot: 'bg-error' },
  { key: 'high', label: 'High', fill: 'bg-error/60', dot: 'bg-error/60' },
  { key: 'medium', label: 'Medium', fill: 'bg-warning', dot: 'bg-warning' },
  { key: 'low', label: 'Low', fill: 'bg-muted-foreground/50', dot: 'bg-muted-foreground/50' },
  { key: 'other', label: 'Other', fill: 'bg-muted-foreground/25', dot: 'bg-muted-foreground/25' },
];

export function SeverityMixPanel({ severity }: { severity: SeverityCounts }) {
  const total = SEGMENTS.reduce((sum, segment) => sum + severity[segment.key], 0);
  const labeled = SEGMENTS.filter((segment) => severity[segment.key] > 0);

  return (
    <Panel className="p-4 sm:p-5">
      <h2 className="text-sm font-semibold text-foreground">Severity mix</h2>
      <p className="mt-0.5 text-xs leading-relaxed text-muted-foreground">
        Findings in this window by normalized severity. Suggestions are excluded.
      </p>

      {total === 0 ? (
        <div className="mt-4 rounded-lg border border-dashed border-border bg-surface-2/40 px-4 py-8 text-center text-sm text-muted-foreground">
          No findings were recorded in this window.
        </div>
      ) : (
        <>
          <div
            className="mt-4 flex h-2.5 w-full overflow-hidden rounded-full bg-muted"
            role="img"
            aria-label={labeled
              .map((segment) => segment.label + ': ' + formatInteger(severity[segment.key]))
              .join(', ')}
          >
            {labeled.map((segment) => (
              <div
                key={segment.key}
                className={segment.fill}
                style={{ width: (severity[segment.key] / total) * 100 + '%' }}
              />
            ))}
          </div>

          <ul className="mt-4 space-y-2.5">
            {SEGMENTS.map((segment) => {
              const count = severity[segment.key];
              const share = shareOf(count, total);
              return (
                <li key={segment.key} className="flex items-center gap-2.5 text-sm">
                  <span className={'h-2 w-2 shrink-0 rounded-full ' + segment.dot} aria-hidden="true" />
                  <span className="flex-1 text-foreground/80">{segment.label}</span>
                  <span className="tabular-nums font-medium text-foreground">{formatInteger(count)}</span>
                  <span className="w-12 text-right text-xs tabular-nums text-muted-foreground">
                    {share === null ? '—' : formatPercent(share)}
                  </span>
                </li>
              );
            })}
          </ul>

          <p className="mt-4 text-[11px] leading-relaxed text-muted-foreground">
            The API normalizes severity: a missing value counts as medium, an unrecognized value as other.
          </p>
        </>
      )}
    </Panel>
  );
}
