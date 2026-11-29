'use client';

import { CalendarClock, GitBranch, MapPin } from 'lucide-react';
import { Pagination } from '@/components/shared/pagination';
import { Panel } from '@/components/shared/panel';
import { QueryError } from '@/components/admin/states';
import { formatDayLong, formatInteger, pluralCount } from '@/lib/analytics-format';
import type { RecurringFinding, RecurringFindingsPage } from '@/lib/analytics-api';
import { SeverityBadge } from './severity-badge';

export const RECURRING_PAGE_SIZE = 20;

function RecurringItem({ item }: { item: RecurringFinding }) {
  const latest = item.latest;
  const location = [latest.repository_full_name, latest.path].filter(Boolean).join(' · ');

  return (
    <li className="py-4">
      <div className="flex flex-wrap items-start justify-between gap-x-6 gap-y-1">
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <SeverityBadge severity={item.max_severity} />
            <span className="text-[11px] font-medium uppercase tracking-wide text-muted-foreground">
              {latest.category ?? 'Uncategorized'}
            </span>
            <span className="text-[11px] text-muted-foreground">
              {pluralCount(item.review_count, 'review')} · {pluralCount(item.repository_count, 'repository', 'repositories')}
            </span>
          </div>
          <p className="mt-1.5 text-sm font-medium leading-snug text-foreground">
            {latest.title ?? 'Untitled finding'}
          </p>
          {latest.description && (
            <p className="mt-1 line-clamp-2 text-xs leading-relaxed text-muted-foreground">
              {latest.description}
            </p>
          )}
          {location && (
            <p className="mt-1.5 flex min-w-0 items-center gap-1 font-mono text-[11px] text-muted-foreground">
              <MapPin size={11} className="shrink-0" aria-hidden="true" />
              <span className="truncate">{location}</span>
            </p>
          )}
        </div>
        <div className="shrink-0 text-right text-[11px] leading-relaxed text-muted-foreground">
          <p className="flex items-center justify-end gap-1">
            <CalendarClock size={11} aria-hidden="true" />
            Last seen {formatDayLong(item.last_seen)}
          </p>
          <p className="flex items-center justify-end gap-1">
            <GitBranch size={11} aria-hidden="true" />
            First seen {formatDayLong(item.first_seen)}
          </p>
        </div>
      </div>
    </li>
  );
}

export function RecurringFindingsPanel({
  page,
  isLoading,
  isFetching,
  error,
  onRetry,
  onOffsetChange,
}: {
  page: RecurringFindingsPage | undefined;
  isLoading: boolean;
  isFetching: boolean;
  error: unknown;
  onRetry: () => void;
  onOffsetChange: (offset: number) => void;
}) {
  const pagination = page?.pagination;

  return (
    <Panel className="p-4 sm:p-5">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 className="text-sm font-semibold text-foreground">Recurring findings</h2>
        <span className="text-[11px] text-muted-foreground">
          {pagination ? formatInteger(pagination.total) + ' fingerprint' + (pagination.total === 1 ? '' : 's') : '—'}
          {isFetching && !isLoading ? ' · updating' : ''}
        </span>
      </div>
      <p className="mt-0.5 text-xs leading-relaxed text-muted-foreground">
        The same verified issue, matched by fingerprint, found in two or more distinct reviews in
        this window. Suggestions are excluded.
      </p>

      {isLoading ? (
        <div className="mt-4 space-y-2" role="status" aria-label="Loading recurring findings">
          {[0, 1, 2].map((index) => (
            <div
              key={index}
              className="h-24 animate-pulse rounded-lg border border-border bg-surface-2/40"
            />
          ))}
        </div>
      ) : error ? (
        <div className="mt-4">
          <QueryError message="Could not load recurring findings." onRetry={onRetry} />
        </div>
      ) : !page || page.items.length === 0 ? (
        <div className="mt-4 rounded-lg border border-dashed border-border bg-surface-2/40 px-4 py-10 text-center">
          <p className="text-sm font-medium text-foreground">No recurring findings in this window</p>
          <p className="mx-auto mt-1 max-w-md text-xs leading-relaxed text-muted-foreground">
            Nothing matched across two or more verified reviews. A longer window or a different
            repository may surface repeats.
          </p>
        </div>
      ) : (
        <ul className="mt-2 divide-y divide-border">
          {page.items.map((item) => (
            <RecurringItem key={item.fingerprint} item={item} />
          ))}
        </ul>
      )}

      {page && page.pagination.total > 0 && (
        <div className="mt-4 border-t border-border pt-3">
          <Pagination
            total={page.pagination.total}
            limit={page.pagination.limit}
            offset={page.pagination.offset}
            onChange={onOffsetChange}
          />
        </div>
      )}

      {page && (
        <details className="mt-4 rounded-lg border border-border/70 bg-surface-2/30 px-3 py-2">
          <summary className="cursor-pointer list-none text-[11px] font-medium text-muted-foreground hover:text-foreground">
            What this list excludes
          </summary>
          <dl className="mt-2 grid grid-cols-1 gap-x-6 gap-y-1 text-[11px] sm:grid-cols-3">
            <div className="flex items-baseline justify-between gap-2">
              <dt className="text-muted-foreground">Without fingerprint</dt>
              <dd className="tabular-nums text-foreground">
                {formatInteger(page.excluded.findings_without_fingerprint)}
              </dd>
            </div>
            <div className="flex items-baseline justify-between gap-2">
              <dt className="text-muted-foreground">Pathless findings</dt>
              <dd className="tabular-nums text-foreground">
                {formatInteger(page.excluded.pathless_findings)}
              </dd>
            </div>
            <div className="flex items-baseline justify-between gap-2">
              <dt className="text-muted-foreground">Verified findings considered</dt>
              <dd className="tabular-nums text-foreground">
                {formatInteger(page.excluded.verified_findings_considered)}
              </dd>
            </div>
          </dl>
          <p className="mt-2 text-[11px] leading-relaxed text-muted-foreground">{page.excluded.note}</p>
        </details>
      )}
    </Panel>
  );
}
