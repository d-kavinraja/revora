'use client';

import { Panel } from '@/components/shared/panel';
import { QueryError } from '@/components/admin/states';
import { formatInteger, formatMetricValue } from '@/lib/analytics-format';
import type { AnalyticsInsight, AnalyticsInsightsResponse, SuppressedInsight } from '@/lib/analytics-api';
import { SeverityBadge } from './severity-badge';

export type InsightScope = 'usage' | 'review';

function formatSuppressedValue(value: unknown): string {
  if (value === null || value === undefined) return '—';
  if (typeof value === 'number') {
    return Number.isInteger(value) ? formatInteger(value) : String(value);
  }
  if (typeof value === 'string' || typeof value === 'boolean') return String(value);
  return JSON.stringify(value);
}

function EvidenceList({ evidence }: { evidence: Record<string, unknown> }) {
  const entries = Object.entries(evidence);
  if (entries.length === 0) return null;
  return (
    <details className="mt-2">
      <summary className="cursor-pointer list-none text-[11px] font-medium text-muted-foreground hover:text-foreground">
        Evidence
      </summary>
      <dl className="mt-1.5 grid grid-cols-1 gap-x-4 gap-y-1 text-[11px] sm:grid-cols-2">
        {entries.map(([key, value]) => (
          <div key={key} className="flex items-baseline justify-between gap-2">
            <dt className="font-mono text-muted-foreground">{key}</dt>
            <dd className="font-mono tabular-nums text-foreground">{formatSuppressedValue(value)}</dd>
          </div>
        ))}
      </dl>
    </details>
  );
}

function InsightCard({ insight }: { insight: AnalyticsInsight }) {
  return (
    <li className="rounded-lg border border-border bg-surface-2/20 p-3.5">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <SeverityBadge severity={insight.severity} />
          <code className="font-mono text-[11px] text-muted-foreground">{insight.id}</code>
        </div>
      </div>
      <p className="mt-1.5 text-sm font-medium leading-snug text-foreground">{insight.title}</p>
      <p className="mt-1 text-xs leading-relaxed text-muted-foreground">{insight.detail}</p>

      <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 rounded-md bg-surface-2/50 px-2 py-1.5 text-[11px]">
        <code className="font-mono text-muted-foreground">{insight.metric.name}</code>
        <span className="font-semibold tabular-nums text-foreground">
          {formatMetricValue(insight.metric.value, insight.metric.unit)}
        </span>
        <span className="text-muted-foreground">
          sample size n = {formatInteger(insight.metric.sample_size)}
        </span>
      </div>

      {insight.evidence && <EvidenceList evidence={insight.evidence} />}
    </li>
  );
}

function SuppressedList({ items }: { items: SuppressedInsight[] }) {
  if (items.length === 0) return null;
  return (
    <details className="mt-4 rounded-lg border border-border/70 bg-surface-2/30 px-3 py-2">
      <summary className="cursor-pointer list-none text-[11px] font-medium text-muted-foreground hover:text-foreground">
        Suppressed observations ({items.length}) and why
      </summary>
      <ul className="mt-2 space-y-2">
        {items.map((item) => (
          <li key={item.id} className="text-[11px] leading-relaxed">
            <div className="flex flex-wrap items-baseline gap-x-2">
              <code className="font-mono text-foreground/80">{item.id}</code>
              <span className="rounded border border-border px-1 py-0.5 font-mono text-[10px] text-muted-foreground">
                {item.reason}
              </span>
            </div>
            <p className="mt-0.5 text-muted-foreground">
              Actual {formatSuppressedValue(item.actual)} · required {formatSuppressedValue(item.required)}
            </p>
          </li>
        ))}
      </ul>
      <p className="mt-2 text-[11px] leading-relaxed text-muted-foreground">
        Suppression is a sample-size rule, not a finding that nothing is happening.
      </p>
    </details>
  );
}

/**
 * Observations are rendered exactly as the analytics service returns them:
 * the dashboard does not generate prose, re-rank, or drop a low-sample
 * observation on its own. Only the scope (usage vs review) is selected.
 */
export function InsightsPanel({
  scope,
  data,
  isLoading,
  error,
  onRetry,
  scopeNote,
}: {
  scope: InsightScope;
  data: AnalyticsInsightsResponse | undefined;
  isLoading: boolean;
  error: unknown;
  onRetry: () => void;
  scopeNote?: string;
}) {
  const prefix = scope + '.';
  const insights = data?.insights.filter((insight) => insight.id.startsWith(prefix)) ?? [];
  const suppressed = data?.suppressed.filter((item) => item.id.startsWith(prefix)) ?? [];

  return (
    <Panel className="p-4 sm:p-5">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 className="text-sm font-semibold text-foreground">
          {scope === 'usage' ? 'Usage observations' : 'Review observations'}
        </h2>
        <span className="text-[11px] text-muted-foreground">
          {data ? formatInteger(insights.length) + ' active' : '—'}
        </span>
      </div>
      <p className="mt-0.5 text-xs leading-relaxed text-muted-foreground">
        Rule-based statements generated by the analytics service with minimum sample sizes, shown
        verbatim. This page does not generate or reinterpret them.
      </p>
      {scopeNote && (
        <p className="mt-1 text-[11px] leading-relaxed text-warning">{scopeNote}</p>
      )}

      {isLoading ? (
        <div className="mt-4 space-y-2" role="status" aria-label="Loading observations">
          {[0, 1].map((index) => (
            <div key={index} className="h-20 animate-pulse rounded-lg border border-border bg-surface-2/40" />
          ))}
        </div>
      ) : error ? (
        <div className="mt-4">
          <QueryError message="Could not load observations." onRetry={onRetry} />
        </div>
      ) : (
        <>
          {insights.length === 0 ? (
            <div className="mt-4 rounded-lg border border-dashed border-border bg-surface-2/40 px-4 py-8 text-center text-sm text-muted-foreground">
              No observation met its minimum sample size in this window.
            </div>
          ) : (
            <ul className="mt-4 space-y-2.5">
              {insights.map((insight) => (
                <InsightCard key={insight.id} insight={insight} />
              ))}
            </ul>
          )}

          <SuppressedList items={suppressed} />

          {data && (
            <div className="mt-4 space-y-1 border-t border-border pt-3 text-[11px] leading-relaxed text-muted-foreground">
              <p>
                Window sample: {formatInteger(data.coverage.requests)} requests ·{' '}
                {formatInteger(data.coverage.reviews)} reviews · {formatInteger(data.coverage.findings)}{' '}
                findings · {formatInteger(data.coverage.recurring_findings)} recurring findings.
              </p>
              <p>{data.note}</p>
            </div>
          )}
        </>
      )}
    </Panel>
  );
}
