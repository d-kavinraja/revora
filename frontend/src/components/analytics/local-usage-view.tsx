'use client';

import { Activity, Coins, Hash, Timer, Zap } from 'lucide-react';
import { KpiTile } from '@/components/admin/metrics';
import { PageHeader } from '@/components/shared/page-header';
import { SkeletonCard, SkeletonList } from '@/components/shared/skeleton';
import { LocalTelemetryBadge } from '@/components/shared/local-telemetry-badge';
import { formatInteger, formatLatency } from '@/lib/analytics-format';
import type { LocalUsageResponse } from '@/lib/api';

function MeterRow({
  label,
  calls,
  tokens,
  share,
  local,
}: {
  label: string;
  calls: number;
  tokens: number;
  share: number;
  local?: boolean;
}) {
  return (
    <li className="py-3">
      <div className="flex items-baseline justify-between gap-3">
        <span className="flex min-w-0 items-center gap-2 text-sm font-medium text-foreground">
          <span className="truncate font-mono text-[13px]">{label}</span>
          {local && (
            <span className="shrink-0 rounded-md border border-border bg-surface-2 px-1.5 py-0.5 text-[10px] font-semibold tracking-wide text-muted-foreground">
              LOCAL
            </span>
          )}
        </span>
        <span className="shrink-0 font-mono text-[13px] tabular-nums text-muted-foreground">
          {formatInteger(tokens)} tok · {calls} call{calls === 1 ? '' : 's'}
        </span>
      </div>
      <div className="mt-2 h-1.5 overflow-hidden rounded-full bg-muted">
        <div
          className="h-full rounded-full bg-brand-solid"
          style={{ width: `${Math.max(Math.round(share * 100), 2)}%` }}
        />
      </div>
    </li>
  );
}

export function LocalUsageView({ data }: { data: LocalUsageResponse | undefined }) {
  const totals = data?.totals;
  const providerMax = Math.max(1, ...(data?.by_provider.map((row) => row.total_tokens) ?? [1]));
  const modelMax = Math.max(1, ...(data?.by_model.map((row) => row.total_tokens) ?? [1]));

  return (
    <>
      <PageHeader
        title="Usage"
        support="Every model call made on this machine, counted here."
        actions={<LocalTelemetryBadge />}
      />

      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <KpiTile
          label="Runs"
          value={totals ? formatInteger(totals.runs) : '—'}
          sub={
            totals
              ? `${totals.completed_runs} completed`
              : 'No runs recorded yet'
          }
          icon={<Activity size={14} />}
        />
        <KpiTile
          label="Capability calls"
          value={totals ? formatInteger(totals.capability_calls) : '—'}
          sub="Model calls, not scans"
          icon={<Zap size={14} />}
          tone="success"
        />
        <KpiTile
          label="Tokens"
          value={totals ? formatInteger(totals.total_tokens) : '—'}
          sub={
            totals
              ? `${formatInteger(totals.input_tokens)} in · ${formatInteger(totals.output_tokens)} out`
              : 'Prompt + completion'
          }
          icon={<Coins size={14} />}
          tone="warning"
        />
        <KpiTile
          label="Average run"
          value={totals && totals.runs > 0 ? `${Math.round(totals.avg_run_ms)} ms` : '—'}
          sub="Across all capabilities"
          icon={<Timer size={14} />}
        />
      </div>

      <div className="mt-6 grid gap-6 lg:grid-cols-2">
        <section className="rounded-xl border border-border bg-surface-1 p-4">
          <h2 className="font-heading text-sm font-semibold tracking-wide text-foreground">
            By provider
          </h2>
          <p className="mt-1 text-xs text-muted-foreground">
            Local runtimes are marked so an offline setup is obvious at a glance.
          </p>
          {!data ? (
            <div className="mt-4">
              <SkeletonList count={3} />
            </div>
          ) : data.by_provider.length === 0 ? (
            <p className="mt-4 text-sm text-muted-foreground">
              No provider has been called yet. Run an AI capability on a connected repository.
            </p>
          ) : (
            <ul className="mt-2 divide-y divide-border">
              {data.by_provider.map((row) => (
                <MeterRow
                  key={row.provider}
                  label={row.provider}
                  calls={row.calls}
                  tokens={row.total_tokens}
                  share={row.total_tokens / providerMax}
                  local={row.local}
                />
              ))}
            </ul>
          )}
        </section>

        <section className="rounded-xl border border-border bg-surface-1 p-4">
          <h2 className="font-heading text-sm font-semibold tracking-wide text-foreground">
            By model
          </h2>
          <p className="mt-1 text-xs text-muted-foreground">
            Token volume per model actually used by the local runtime.
          </p>
          {!data ? (
            <div className="mt-4">
              <SkeletonList count={3} />
            </div>
          ) : data.by_model.length === 0 ? (
            <p className="mt-4 text-sm text-muted-foreground">No model calls recorded yet.</p>
          ) : (
            <ul className="mt-2 divide-y divide-border">
              {data.by_model.map((row) => (
                <MeterRow
                  key={`${row.provider}:${row.model}`}
                  label={row.model}
                  calls={row.calls}
                  tokens={row.total_tokens}
                  share={row.total_tokens / modelMax}
                />
              ))}
            </ul>
          )}
        </section>
      </div>

      <section className="mt-6 rounded-xl border border-border bg-surface-1 p-4">
        <h2 className="font-heading text-sm font-semibold tracking-wide text-foreground">
          Recent execution log
        </h2>
        <p className="mt-1 text-xs text-muted-foreground">
          Newest first. Each row is one capability that called a model.
        </p>
        {!data ? (
          <div className="mt-4">
            <SkeletonCard />
          </div>
        ) : data.recent.length === 0 ? (
          <p className="mt-4 text-sm text-muted-foreground">
            Nothing has run yet, so there is nothing to show.
          </p>
        ) : (
          <div className="mt-3 -mx-4 overflow-x-auto px-4">
            <table className="w-full min-w-[620px] text-left text-sm">
              <thead>
                <tr className="border-b border-border text-[11px] uppercase tracking-wide text-muted-foreground">
                  <th className="py-2 pr-3 font-semibold">When</th>
                  <th className="py-2 pr-3 font-semibold">Repository</th>
                  <th className="py-2 pr-3 font-semibold">Capability</th>
                  <th className="py-2 pr-3 font-semibold">Model</th>
                  <th className="py-2 pr-3 text-right font-semibold">Tokens</th>
                  <th className="py-2 pr-3 text-right font-semibold">Latency</th>
                  <th className="py-2 text-right font-semibold">Status</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border">
                {data.recent.map((event, index) => (
                  <tr key={event.id ?? `${event.timestamp}-${index}`} className="align-middle">
                    <td className="py-2 pr-3 font-mono text-[12px] text-muted-foreground">
                      {event.timestamp ? new Date(event.timestamp).toLocaleString() : '—'}
                    </td>
                    <td className="max-w-[180px] truncate py-2 pr-3 text-foreground">
                      {event.repository ?? '—'}
                    </td>
                    <td className="py-2 pr-3 font-mono text-[12px] text-muted-foreground">
                      {event.capability ?? '—'}
                    </td>
                    <td className="max-w-[160px] truncate py-2 pr-3 font-mono text-[12px] text-muted-foreground">
                      {event.model ?? '—'}
                    </td>
                    <td className="py-2 pr-3 text-right font-mono text-[12px] tabular-nums text-foreground">
                      <span className="inline-flex items-center gap-1">
                        <Hash size={11} aria-hidden="true" />
                        {formatInteger(event.total_tokens)}
                      </span>
                    </td>
                    <td className="py-2 pr-3 text-right font-mono text-[12px] tabular-nums text-muted-foreground">
                      {event.latency_ms == null ? '—' : formatLatency(event.latency_ms)}
                    </td>
                    <td className="py-2 text-right">
                      <span
                        className={`inline-flex rounded-md border px-1.5 py-0.5 text-[11px] font-medium ${
                          event.status === 'completed' || event.status === 'completed_limited'
                            ? 'border-emerald-600/30 bg-emerald-500/10 text-emerald-800 dark:text-emerald-300'
                            : 'border-rose-600/30 bg-rose-500/10 text-rose-800 dark:text-rose-300'
                        }`}
                      >
                        {event.status ?? 'unknown'}
                      </span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {data?.storage?.root && (
          <p className="mt-3 border-t border-border pt-3 font-mono text-[11px] text-muted-foreground">
            Stored locally at {data.storage.root}
          </p>
        )}
      </section>
    </>
  );
}
