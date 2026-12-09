'use client';

import { PageHeader } from '@/components/shared/page-header';
import { SkeletonCard, SkeletonList } from '@/components/shared/skeleton';
import { LocalTelemetryBadge } from '@/components/shared/local-telemetry-badge';
import { KpiTile } from '@/components/admin/metrics';
import { formatInteger } from '@/lib/analytics-format';
import type { LocalAnalyticsResponse } from '@/lib/api';

const COMPLETION_TONE = (rate: number) =>
  rate >= 80
    ? 'bg-emerald-600'
    : rate >= 50
      ? 'bg-amber-500'
      : 'bg-rose-500';

export function LocalAnalyticsView({ data }: { data: LocalAnalyticsResponse | undefined }) {
  const local = data?.provider_split.local ?? 0;
  const cloud = data?.provider_split.cloud ?? 0;
  const modelTotal = local + cloud;
  const localShare = modelTotal > 0 ? Math.round((local / modelTotal) * 100) : 0;

  return (
    <>
      <PageHeader
        title="Analytics"
        support="Runs recorded on this machine before Local Review replaced Local Analysis."
        actions={<LocalTelemetryBadge />}
      />

      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <KpiTile
          label="Runs"
          value={data ? formatInteger(data.totals.runs) : '—'}
          sub="Recorded local runs"
        />
        <KpiTile
          label="Repositories"
          value={data ? formatInteger(data.totals.repositories) : '—'}
          sub="Analysed at least once"
          tone="info"
        />
        <KpiTile
          label="Capabilities"
          value={data ? formatInteger(data.totals.capabilities) : '—'}
          sub="Across every run"
          tone="success"
        />
        <KpiTile
          label="Local model share"
          value={modelTotal > 0 ? `${localShare}%` : '—'}
          sub={modelTotal > 0 ? `${local} local · ${cloud} cloud` : 'No model calls yet'}
          tone="warning"
        />
      </div>

      <section className="mt-6 rounded-xl border border-border bg-surface-1 p-4">
        <h2 className="font-heading text-sm font-semibold tracking-wide text-foreground">
          Capability completion
        </h2>
        <p className="mt-1 text-xs text-muted-foreground">
          Share of runs in which each capability finished, including limited results.
        </p>
        {!data ? (
          <div className="mt-4">
            <SkeletonList count={4} />
          </div>
        ) : data.capabilities.length === 0 ? (
          <p className="mt-4 text-sm text-muted-foreground">
            No capability has run yet.
          </p>
        ) : (
          <ul className="mt-3 space-y-3">
            {data.capabilities.map((row) => (
              <li key={row.capability}>
                <div className="flex items-baseline justify-between gap-3">
                  <span className="min-w-0 truncate text-sm text-foreground">{row.label}</span>
                  <span className="shrink-0 font-mono text-[12px] tabular-nums text-muted-foreground">
                    {row.completion_rate}% · {row.runs} run{row.runs === 1 ? '' : 's'}
                  </span>
                </div>
                <div className="mt-1.5 h-1.5 overflow-hidden rounded-full bg-muted">
                  <div
                    className={`h-full rounded-full ${COMPLETION_TONE(row.completion_rate)}`}
                    style={{ width: `${Math.max(row.completion_rate, 2)}%` }}
                  />
                </div>
              </li>
            ))}
          </ul>
        )}
      </section>

      <div className="mt-6 grid gap-6 lg:grid-cols-2">
        <section className="rounded-xl border border-border bg-surface-1 p-4">
          <h2 className="font-heading text-sm font-semibold tracking-wide text-foreground">
            Average scan duration
          </h2>
          <p className="mt-1 text-xs text-muted-foreground">Per repository, all capabilities.</p>
          {!data ? (
            <div className="mt-4">
              <SkeletonList count={3} />
            </div>
          ) : data.repositories.length === 0 ? (
            <p className="mt-4 text-sm text-muted-foreground">No repository has a recorded run yet.</p>
          ) : (
            <ul className="mt-2 divide-y divide-border">
              {data.repositories.map((row) => (
                <li key={row.repository} className="flex items-baseline justify-between gap-3 py-2.5">
                  <span className="min-w-0 truncate text-sm text-foreground">{row.repository}</span>
                  <span className="shrink-0 font-mono text-[12px] tabular-nums text-muted-foreground">
                    {Math.round(row.avg_duration_ms)} ms · {row.runs} run
                    {row.runs === 1 ? '' : 's'}
                  </span>
                </li>
              ))}
            </ul>
          )}
        </section>

        <section className="rounded-xl border border-border bg-surface-1 p-4">
          <h2 className="font-heading text-sm font-semibold tracking-wide text-foreground">
            Most-used models
          </h2>
          <p className="mt-1 text-xs text-muted-foreground">
            Local vs cloud distribution comes from the provider each call used.
          </p>
          {!data ? (
            <div className="mt-4">
              <SkeletonCard />
            </div>
          ) : data.models.length === 0 ? (
            <p className="mt-4 text-sm text-muted-foreground">No model has been called yet.</p>
          ) : (
            <ul className="mt-2 divide-y divide-border">
              {data.models.map((row) => (
                <li key={row.model} className="flex items-baseline justify-between gap-3 py-2.5">
                  <span className="min-w-0 truncate font-mono text-[12.5px] text-foreground">
                    {row.model}
                  </span>
                  <span className="shrink-0 font-mono text-[12px] tabular-nums text-muted-foreground">
                    {row.calls} call{row.calls === 1 ? '' : 's'}
                  </span>
                </li>
              ))}
            </ul>
          )}
        </section>
      </div>

      <section className="mt-6 rounded-xl border border-border bg-surface-1 p-4">
        <h2 className="font-heading text-sm font-semibold tracking-wide text-foreground">
          Runs over time
        </h2>
        {!data ? (
          <div className="mt-4">
            <SkeletonList count={2} />
          </div>
        ) : data.trend.length === 0 ? (
          <p className="mt-4 text-sm text-muted-foreground">No runs in this window.</p>
        ) : (
          <div className="mt-3 -mx-4 overflow-x-auto px-4">
            <table className="w-full min-w-[420px] text-left text-sm">
              <thead>
                <tr className="border-b border-border text-[11px] uppercase tracking-wide text-muted-foreground">
                  <th className="py-2 pr-3 font-semibold">Day</th>
                  <th className="py-2 pr-3 text-right font-semibold">Runs</th>
                  <th className="py-2 pr-3 text-right font-semibold">Completed</th>
                  <th className="py-2 text-right font-semibold">Capabilities</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border">
                {data.trend.map((row) => (
                  <tr key={row.date}>
                    <td className="py-2 pr-3 font-mono text-[12px] text-muted-foreground">{row.date}</td>
                    <td className="py-2 pr-3 text-right font-mono text-[12px] tabular-nums text-foreground">
                      {row.runs}
                    </td>
                    <td className="py-2 pr-3 text-right font-mono text-[12px] tabular-nums text-muted-foreground">
                      {row.completed}
                    </td>
                    <td className="py-2 text-right font-mono text-[12px] tabular-nums text-muted-foreground">
                      {row.capabilities}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </>
  );
}
