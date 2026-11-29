'use client';

import { Panel } from '@/components/shared/panel';
import { formatInteger, formatPercent, formatUsd, shareOf } from '@/lib/analytics-format';
import type {
  UsageAnalytics,
  UsageProviderRow,
  UsageSurfaceRow,
} from '@/lib/analytics-api';
import { DataTable } from './data-table';

const SURFACE_LABELS: Record<string, string> = {
  review: 'Review',
  chat: 'Chat',
  persistent_chat: 'Persistent chat',
  model_lab: 'Model lab',
  verification: 'Verification',
  unclassified: 'Unclassified',
};

export function humanizeSurface(surface: string): string {
  return SURFACE_LABELS[surface] ?? surface.replaceAll('_', ' ');
}

interface BreakdownRow {
  requests: number;
  input_tokens: number;
  output_tokens: number;
  cost_usd: number;
}

function BreakdownPanel<T extends BreakdownRow>({
  title,
  subtitle,
  rows,
  nameLabel,
  nameOf,
  totalRequests,
  rowKey,
  footnote,
}: {
  title: string;
  subtitle: string;
  rows: T[];
  nameLabel: string;
  nameOf: (row: T) => string;
  totalRequests: number;
  rowKey: (row: T) => string;
  footnote?: string;
}) {
  return (
    <Panel className="flex flex-col p-4 sm:p-5">
      <h2 className="text-sm font-semibold text-foreground">{title}</h2>
      <p className="mt-0.5 text-xs leading-relaxed text-muted-foreground">{subtitle}</p>
      <div className="mt-3 -mx-1 min-w-0 flex-1">
        <DataTable
          rows={rows}
          rowKey={rowKey}
          caption={title + ' in the selected window'}
          minWidth={620}
          maxHeightClass="max-h-[320px] overflow-y-auto"
          empty={'No activity in this window.'}
          columns={[
            {
              key: 'name',
              label: nameLabel,
              render: (row) => (
                <span className="block max-w-[220px] truncate text-foreground/90">{nameOf(row)}</span>
              ),
            },
            {
              key: 'requests',
              label: 'Requests',
              numeric: true,
              render: (row) => formatInteger(row.requests),
            },
            {
              key: 'share',
              label: 'Share',
              numeric: true,
              render: (row) => {
                const share = shareOf(row.requests, totalRequests);
                return share === null ? '—' : formatPercent(share);
              },
            },
            {
              key: 'input',
              label: 'Input tokens',
              numeric: true,
              render: (row) => formatInteger(row.input_tokens),
            },
            {
              key: 'output',
              label: 'Output tokens',
              numeric: true,
              render: (row) => formatInteger(row.output_tokens),
            },
            {
              key: 'cost',
              label: 'Recorded cost',
              numeric: true,
              render: (row) => formatUsd(row.cost_usd),
            },
          ]}
        />
      </div>
      {footnote && <p className="mt-2 text-[11px] leading-relaxed text-muted-foreground">{footnote}</p>}
    </Panel>
  );
}

function sumRequests(rows: ReadonlyArray<BreakdownRow>): number {
  return rows.reduce((sum, row) => sum + row.requests, 0);
}

export function UsageBreakdownPanels({
  providers,
  models,
  surfaces,
}: {
  providers: UsageProviderRow[];
  models: UsageAnalytics['models'];
  surfaces: UsageSurfaceRow[];
}) {
  const providerTotal = sumRequests(providers);
  const modelTotal = sumRequests(models.items);
  const surfaceTotal = sumRequests(surfaces);

  return (
    <div className="grid gap-4 xl:grid-cols-2">
      <BreakdownPanel
        title="Providers"
        subtitle="Requests by the provider that served them."
        rows={providers}
        nameLabel="Provider"
        nameOf={(row) => row.provider ?? 'Not recorded'}
        rowKey={(row) => row.provider ?? '(none)'}
        totalRequests={providerTotal}
      />
      <BreakdownPanel
        title="Models"
        subtitle="Requests by model, as recorded on each request."
        rows={models.items}
        nameLabel="Model"
        nameOf={(row) => row.model ?? 'Not recorded'}
        rowKey={(row) => row.model ?? '(none)'}
        totalRequests={modelTotal}
        footnote={
          models.truncated
            ? 'Showing the top ' + models.limit + ' models by requests; additional models are not listed.'
            : undefined
        }
      />
      <div className="xl:col-span-2">
        <BreakdownPanel
          title="Surfaces"
          subtitle="Where the request originated, as assigned by the server."
          rows={surfaces}
          nameLabel="Surface"
          nameOf={(row) => humanizeSurface(row.surface)}
          rowKey={(row) => row.surface}
          totalRequests={surfaceTotal}
          footnote="A request recorded before surface attribution existed, or by a path without one, is counted as unclassified."
        />
      </div>
    </div>
  );
}

const SOURCE_LABELS: Record<keyof UsageAnalytics['usage_sources'], string> = {
  provider: 'Provider reported',
  estimated: 'Estimated',
  missing: 'Missing',
  unknown: 'Unknown',
};

export function UsageSourcesPanel({ usage }: { usage: UsageAnalytics }) {
  const keys = Object.keys(SOURCE_LABELS) as Array<keyof UsageAnalytics['usage_sources']>;
  const total = usage.totals.requests;

  return (
    <Panel className="p-4 sm:p-5">
      <h2 className="text-sm font-semibold text-foreground">Where the numbers come from</h2>
      <p className="mt-0.5 text-xs leading-relaxed text-muted-foreground">
        Every request carries exactly one usage-source bucket. Cost is recorded, not measured.
      </p>

      <div className="mt-4 grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        {keys.map((key) => {
          const source = usage.usage_sources[key];
          const share = shareOf(source.requests, total);
          return (
            <div key={key} className="rounded-lg border border-border bg-surface-2/30 p-3">
              <p className="admin-label">{SOURCE_LABELS[key]}</p>
              <p className="admin-readout mt-1 text-lg font-semibold text-foreground">
                {formatInteger(source.requests)}
              </p>
              <p className="text-xs text-muted-foreground">
                requests{share === null ? '' : ' · ' + formatPercent(share)}
              </p>
              <div className="mt-2 h-1 overflow-hidden rounded-full bg-muted">
                <div
                  className={'h-full rounded-full ' + (key === 'provider' ? 'bg-success' : 'bg-warning')}
                  style={{ width: (share === null ? 0 : share * 100) + '%' }}
                />
              </div>
              <p className="mt-2 text-[11px] tabular-nums text-muted-foreground">
                {formatInteger(source.input_tokens)} in / {formatInteger(source.output_tokens)} out
              </p>
              <p className="text-[11px] tabular-nums text-muted-foreground">
                {formatUsd(source.cost_usd)} recorded
              </p>
            </div>
          );
        })}
      </div>

      <div className="mt-4 space-y-1.5 border-t border-border pt-3 text-[11px] leading-relaxed text-muted-foreground">
        <p>
          Missing requests recorded no token usage because no provider figure was available; they are
          counted as missing rather than estimated.
        </p>
        <p>{usage.attribution.note}</p>
        <p>
          Scope: {usage.attribution.scope === 'user_account' ? 'account-level' : usage.attribution.scope} ·
          cost basis: {usage.attribution.cost_basis}.
        </p>
      </div>
    </Panel>
  );
}
