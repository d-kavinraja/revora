'use client';

import { Panel } from '@/components/shared/panel';
import { timeAgo, formatDateTime } from '@/components/shared/time-ago';
import { formatInteger } from '@/lib/analytics-format';
import type { FileFindingRankRow, RepositoryAnalyticsRow } from '@/lib/analytics-api';
import { DataTable } from './data-table';
import { SeverityBadge } from './severity-badge';

export function RepositoryBreakdownTable({
  rows,
  attributionNote,
}: {
  rows: RepositoryAnalyticsRow[];
  attributionNote: string;
}) {
  return (
    <Panel className="p-4 sm:p-5">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 className="text-sm font-semibold text-foreground">Repositories</h2>
        <span className="text-[11px] text-muted-foreground">{formatInteger(rows.length)} in this window</span>
      </div>
      <p className="mt-0.5 text-xs leading-relaxed text-muted-foreground">
        Sorted by findings, then reviews. Reviews are attributed to the repository the reviewer
        owned when the review ran.
      </p>

      <div className="mt-3">
        <DataTable
          rows={rows}
          rowKey={(row) => row.repository_id}
          caption="Repository breakdown for the selected window"
          minWidth={760}
          maxHeightClass="max-h-[400px] overflow-y-auto"
          empty="No repository activity in this window."
          columns={[
            {
              key: 'repository',
              label: 'Repository',
              render: (row) => (
                <span className="flex min-w-0 items-center gap-2">
                  <span className="max-w-[260px] truncate font-medium text-foreground/90">
                    {row.repository_full_name ?? 'Unknown repository'}
                  </span>
                  {row.removed && (
                    <span className="rounded border border-border px-1 py-0.5 text-[10px] uppercase tracking-wide text-muted-foreground">
                      removed
                    </span>
                  )}
                </span>
              ),
            },
            { key: 'reviews', label: 'Reviews', numeric: true, render: (row) => formatInteger(row.reviews) },
            {
              key: 'completed',
              label: 'Completed',
              numeric: true,
              render: (row) => formatInteger(row.reviews_completed),
            },
            { key: 'failed', label: 'Failed', numeric: true, render: (row) => formatInteger(row.reviews_failed) },
            { key: 'findings', label: 'Findings', numeric: true, render: (row) => formatInteger(row.findings) },
            { key: 'critical', label: 'Critical', numeric: true, render: (row) => formatInteger(row.critical) },
            { key: 'high', label: 'High', numeric: true, render: (row) => formatInteger(row.high) },
            {
              key: 'last',
              label: 'Last review',
              numeric: true,
              render: (row) => (
                <span title={formatDateTime(row.last_review_at) || undefined}>
                  {timeAgo(row.last_review_at) || '—'}
                </span>
              ),
            },
          ]}
        />
      </div>

      <p className="mt-2 text-[11px] leading-relaxed text-muted-foreground">{attributionNote}</p>
    </Panel>
  );
}

export function FileRankingTable({
  rows,
  note,
  truncated,
  limit,
}: {
  rows: FileFindingRankRow[];
  note: string;
  truncated: boolean;
  limit: number;
}) {
  return (
    <Panel className="p-4 sm:p-5">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 className="text-sm font-semibold text-foreground">Files found most often</h2>
        <span className="text-[11px] text-muted-foreground">distinct reviews with findings</span>
      </div>
      <p className="mt-0.5 text-xs leading-relaxed text-muted-foreground">
        Ranked by how many different reviews found something in the file, not by raw finding count
        or by how often the file was touched.
      </p>

      <div className="mt-3">
        <DataTable
          rows={rows}
          rowKey={(row) => row.path}
          caption="Files ranked by distinct reviews with findings"
          minWidth={620}
          maxHeightClass="max-h-[360px] overflow-y-auto"
          empty="No file-level findings in this window."
          columns={[
            {
              key: 'path',
              label: 'File',
              render: (row) => (
                <span className="block max-w-[360px] truncate font-mono text-xs text-foreground/90">
                  {row.path}
                </span>
              ),
            },
            {
              key: 'reviews',
              label: 'Reviews with findings',
              numeric: true,
              render: (row) => formatInteger(row.reviews_with_findings),
            },
            { key: 'findings', label: 'Findings', numeric: true, render: (row) => formatInteger(row.findings) },
            {
              key: 'severity',
              label: 'Max severity',
              numeric: true,
              render: (row) => (
                <span className="inline-flex justify-end">
                  <SeverityBadge severity={row.max_severity} />
                </span>
              ),
            },
          ]}
        />
      </div>

      <p className="mt-2 text-[11px] leading-relaxed text-muted-foreground">{note}</p>
      {truncated && (
        <p className="mt-1 text-[11px] text-muted-foreground">
          Showing the top {limit} files; additional files are not listed.
        </p>
      )}
    </Panel>
  );
}
