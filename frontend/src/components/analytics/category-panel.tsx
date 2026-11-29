'use client';

import { Panel } from '@/components/shared/panel';
import { formatInteger, formatPercent, pluralCount, shareOf } from '@/lib/analytics-format';
import type { FindingCategoryRow } from '@/lib/analytics-api';

export function CategoryPanel({ categories }: { categories: FindingCategoryRow[] }) {
  const rows = [...categories].sort(
    (a, b) => b.findings - a.findings || b.suggestions - a.suggestions || a.category.localeCompare(b.category),
  );
  const findings = rows.reduce((sum, row) => sum + row.findings, 0);
  const suggestions = rows.reduce((sum, row) => sum + row.suggestions, 0);
  const max = Math.max(...rows.map((row) => row.findings), 1);

  return (
    <Panel className="p-4 sm:p-5">
      <h2 className="text-sm font-semibold text-foreground">Finding categories</h2>
      <p className="mt-0.5 text-xs leading-relaxed text-muted-foreground">
        Findings per category. Suggestions are improvements and are tracked separately.
      </p>

      {findings === 0 ? (
        <div className="mt-4 rounded-lg border border-dashed border-border bg-surface-2/40 px-4 py-8 text-center text-sm text-muted-foreground">
          No findings were recorded in this window.
        </div>
      ) : (
        <ul className="mt-4 space-y-3">
          {rows.map((row) => {
            const share = shareOf(row.findings, findings);
            return (
              <li key={row.category}>
                <div className="flex items-baseline justify-between gap-3 text-sm">
                  <span className="truncate font-medium text-foreground/90">{row.category}</span>
                  <span className="shrink-0 tabular-nums text-foreground">
                    {formatInteger(row.findings)}
                    <span className="ml-1.5 text-xs text-muted-foreground">
                      {share === null ? '' : formatPercent(share)}
                    </span>
                  </span>
                </div>
                <div className="mt-1 h-1.5 overflow-hidden rounded-full bg-muted">
                  <div
                    className="h-full rounded-full bg-brand"
                    style={{ width: (row.findings / max) * 100 + '%' }}
                  />
                </div>
                {row.suggestions > 0 && (
                  <p className="mt-1 text-[11px] text-muted-foreground">
                    {pluralCount(row.suggestions, 'suggestion')} in this category
                  </p>
                )}
              </li>
            );
          })}
        </ul>
      )}

      <p className="mt-4 text-[11px] leading-relaxed text-muted-foreground">
        {pluralCount(suggestions, 'suggestion')} excluded from findings, severity and recurrence.
      </p>
    </Panel>
  );
}
