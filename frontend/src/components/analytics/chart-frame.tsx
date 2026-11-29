'use client';

import { type ReactNode } from 'react';
import { Info } from 'lucide-react';
import { Panel } from '@/components/shared/panel';

export function ChartFrame({
  title,
  subtitle,
  actions,
  children,
  footnote,
  className,
}: {
  title: string;
  subtitle?: ReactNode;
  actions?: ReactNode;
  children: ReactNode;
  footnote?: ReactNode;
  className?: string;
}) {
  return (
    <Panel className={className}>
      <div className="flex h-full flex-col gap-3 p-4 sm:p-5">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="min-w-0">
            <h2 className="text-sm font-semibold text-foreground">{title}</h2>
            {subtitle && (
              <p className="mt-0.5 text-xs leading-relaxed text-muted-foreground">{subtitle}</p>
            )}
          </div>
          {actions && <div className="shrink-0">{actions}</div>}
        </div>
        <div className="min-w-0 flex-1">{children}</div>
        {footnote && (
          <p className="text-[11px] leading-relaxed text-muted-foreground">{footnote}</p>
        )}
      </div>
    </Panel>
  );
}

export function ChartLegend({
  items,
}: {
  items: ReadonlyArray<{ label: string; color: string; dashed?: boolean }>;
}) {
  return (
    <ul className="flex flex-wrap items-center gap-x-4 gap-y-1.5">
      {items.map((item) => (
        <li key={item.label} className="flex items-center gap-1.5 text-[11px] text-muted-foreground">
          <span
            aria-hidden="true"
            className="h-2 w-2 rounded-full"
            style={{
              backgroundColor: item.dashed ? 'transparent' : item.color,
              border: item.dashed ? `1.5px dashed ${item.color}` : undefined,
            }}
          />
          {item.label}
        </li>
      ))}
    </ul>
  );
}

export function ChartEmpty({ message }: { message: string }) {
  return (
    <div className="flex h-[240px] items-center justify-center rounded-lg border border-dashed border-border bg-surface-2/40 px-6 text-center">
      <p className="max-w-sm text-sm text-muted-foreground">{message}</p>
    </div>
  );
}

export function ChartTooltipCard({
  label,
  rows,
}: {
  label: ReactNode;
  rows: ReadonlyArray<{ label: string; value: string; color?: string }>;
}) {
  return (
    <div className="min-w-[160px] rounded-lg border border-border bg-surface-1 px-3 py-2 shadow-xl">
      <p className="mb-1.5 text-[11px] font-medium text-muted-foreground">{label}</p>
      <ul className="space-y-1">
        {rows.map((row) => (
          <li key={row.label} className="flex items-center justify-between gap-4 text-xs">
            <span className="flex items-center gap-1.5 text-muted-foreground">
              {row.color && (
                <span
                  aria-hidden="true"
                  className="h-1.5 w-1.5 rounded-full"
                  style={{ backgroundColor: row.color }}
                />
              )}
              {row.label}
            </span>
            <span className="font-medium tabular-nums text-foreground">{row.value}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}

/** Accessible, exact-value alternative to reading pixels in a chart. */
export function ChartDataTable({
  summary,
  children,
}: {
  summary: string;
  children: ReactNode;
}) {
  return (
    <details className="mt-3 rounded-lg border border-border/70 bg-surface-2/30 px-3 py-2">
      <summary className="flex cursor-pointer list-none items-center gap-1.5 text-[11px] font-medium text-muted-foreground hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand">
        <Info size={12} aria-hidden="true" />
        {summary}
      </summary>
      <div className="mt-2 max-h-56 overflow-auto">{children}</div>
    </details>
  );
}