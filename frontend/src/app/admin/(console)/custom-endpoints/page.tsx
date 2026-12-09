'use client';

import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Cpu, KeyRound, PlugZap } from 'lucide-react';
import {
  adminApi,
  type AdminCustomEndpointItem,
  type AdminCustomEndpointListParams,
} from '@/lib/api';
import { AdminPage } from '@/components/admin/page-shell';
import { DataTable, type DataTableColumn } from '@/components/shared/data-table';
import { EmptyState } from '@/components/shared/empty-state';
import { Pagination } from '@/components/shared/pagination';
import { Pill } from '@/components/shared/pill';
import { TextFilter } from '@/components/shared/text-filter';
import { formatDateTime } from '@/components/shared/time-ago';
import { FilterBar } from '@/components/admin/controls';
import { AdminLoading, QueryError } from '@/components/admin/states';

function healthTone(status: string | null): 'success' | 'warning' | 'error' | 'muted' {
  if (status === 'healthy') return 'success';
  if (status === 'degraded') return 'warning';
  if (status === 'unhealthy') return 'error';
  return 'muted';
}

export default function AdminCustomEndpointsPage() {
  const [q, setQ] = useState('');
  const [offset, setOffset] = useState(0);
  const limit = 50;
  const params: AdminCustomEndpointListParams = {
    q: q || undefined,
    limit,
    offset,
  };

  const { data, isPending, isError, refetch } = useQuery({
    queryKey: ['admin', 'custom-endpoints', q, offset],
    queryFn: () => adminApi.customEndpoints(params),
    retry: 1,
  });

  const items = data?.items ?? [];

  const columns: DataTableColumn<AdminCustomEndpointItem>[] = [
    {
      key: 'endpoint',
      header: 'Endpoint',
      render: (item) => (
        <div className="min-w-0">
          <p className="truncate font-medium text-foreground">{item.label}</p>
          <p className="mt-0.5 font-mono text-xs text-muted-foreground">{item.base_url_origin ?? 'Origin not recorded'}</p>
          <p className="mt-0.5 text-xs text-muted-foreground">{item.provider}</p>
        </div>
      ),
    },
    {
      key: 'owner',
      header: 'Owner',
      render: (item) => (
        <div className="min-w-0">
          <p className="max-w-[240px] truncate text-foreground/80" title={item.user_email}>{item.user_email}</p>
          <p className="mt-0.5 font-mono text-[11px] text-muted-foreground">{item.user_id.slice(0, 8)}…</p>
        </div>
      ),
    },
    {
      key: 'models',
      header: 'Model hints',
      render: (item) =>
        item.model_hints.length === 0 ? (
          <span className="text-xs text-muted-foreground">Not recorded</span>
        ) : (
          <div className="flex max-w-[260px] flex-wrap gap-1">
            {item.model_hints.slice(0, 4).map((hint) => (
              <span key={hint} className="max-w-full truncate rounded border border-border bg-surface-2 px-1.5 py-0.5 font-mono text-[11px] text-foreground/80" title={hint}>
                {hint}
              </span>
            ))}
            {item.model_hints.length > 4 && (
              <span className="text-xs text-muted-foreground">+{item.model_hints.length - 4}</span>
            )}
          </div>
        ),
    },
    {
      key: 'state',
      header: 'State',
      render: (item) => (
        <div className="flex flex-wrap gap-1.5">
          <Pill tone={item.is_enabled ? 'success' : 'muted'} dot>{item.is_enabled ? 'Enabled' : 'Disabled'}</Pill>
          <Pill tone={item.is_valid ? 'success' : 'error'} dot>{item.is_valid ? 'Valid' : 'Invalid'}</Pill>
        </div>
      ),
    },
    {
      key: 'health',
      header: 'Health',
      render: (item) => (
        <div className="min-w-0">
          <Pill tone={healthTone(item.last_health_status)} dot>
            {item.last_health_status
              ? item.last_health_status.charAt(0).toUpperCase() + item.last_health_status.slice(1)
              : 'Not checked'}
          </Pill>
          {item.last_health_at && <p className="mt-1 text-xs text-muted-foreground">{formatDateTime(item.last_health_at)}</p>}
        </div>
      ),
    },
    {
      key: 'used',
      header: 'Last used',
      className: 'whitespace-nowrap',
      render: (item) => (
        <span className="admin-figure text-xs text-muted-foreground">
          {item.last_used_at ? formatDateTime(item.last_used_at) : 'Never'}
        </span>
      ),
    },
    {
      key: 'created',
      header: 'Created',
      className: 'whitespace-nowrap',
      render: (item) => <span className="admin-figure text-xs text-muted-foreground">{formatDateTime(item.created_at)}</span>,
    },
  ];

  return (
    <AdminPage
      eyebrow="System"
      title="Custom endpoints"
      description="User-owned OpenAI-compatible endpoints. Read-only metadata: API keys are never returned, and only the endpoint origin is shown."
    >
      {isError && !isPending && <QueryError message="Could not load custom endpoints." onRetry={() => refetch()} />}
      {isPending && !isError && <AdminLoading label="Loading custom endpoints…" />}
      {data && (
        <>
          <FilterBar label="Custom endpoint filters">
            <TextFilter
              value={q}
              onChange={(value) => {
                setQ(value);
                setOffset(0);
              }}
              placeholder="Search label, provider or owner email…"
              ariaLabel="Search custom endpoints"
              className="w-full sm:w-80"
            />
            <span className="inline-flex items-center gap-1.5 text-xs text-muted-foreground">
              <PlugZap size={13} aria-hidden="true" />
              {data.total.toLocaleString()} endpoint{data.total === 1 ? '' : 's'}
            </span>
          </FilterBar>

          <DataTable
            columns={columns}
            rows={items}
            keyOf={(item) => item.id}
            empty={
              <EmptyState
                icon={<Cpu size={22} />}
                title={q ? 'No matching endpoints' : 'No custom endpoints'}
                description={
                  q
                    ? 'Try a different search or clear the filter.'
                    : 'Owners can register OpenAI-compatible endpoints when the deployment enables the capability.'
                }
              />
            }
            ariaLabel="Custom OpenAI-compatible endpoints"
          />

          <Pagination total={data.total} limit={data.limit} offset={data.offset} onChange={setOffset} />

          <div className="flex items-start gap-2 rounded-lg border border-border bg-surface-1 p-4 text-xs leading-relaxed text-muted-foreground">
            <KeyRound size={15} className="mt-0.5 shrink-0" aria-hidden="true" />
            <span>
              Credential material, full endpoint URLs, user prompts and repository contents stay private to the owner.
              This page is aggregate operational visibility only.
            </span>
          </div>
        </>
      )}
    </AdminPage>
  );
}
