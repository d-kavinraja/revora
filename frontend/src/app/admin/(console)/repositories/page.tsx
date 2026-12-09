'use client';

import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { FolderGit2 } from 'lucide-react';
import {
  adminApi,
  type AdminRepositoryItem,
} from '@/lib/api';
import { DataTable, type DataTableColumn } from '@/components/shared/data-table';
import { Pagination } from '@/components/shared/pagination';
import { EmptyState } from '@/components/shared/empty-state';
import { Pill, toneForStatus } from '@/components/shared/pill';
import {
  repositoryVisibility,
  visibilityLabel,
} from '@/lib/repository-visibility';
import { TextFilter } from '@/components/shared/text-filter';
import { ProviderBadge } from '@/components/ui/provider-brand';
import { formatDateTime } from '@/components/shared/time-ago';
import { AdminPage } from '@/components/admin/page-shell';
import { AdminButton, FilterBar, SelectFilter } from '@/components/admin/controls';
import { QueryError } from '@/components/admin/states';

const PAGE_SIZE = 25;

type MappingFilter = '' | 'ok' | 'stale' | 'missing';
type SourceFilter = '' | 'github' | 'local_fs';

function formatBytes(value: number | null): string | null {
  if (value === null) return null;
  if (value < 1024) return `${value} B`;
  if (value < 1024 * 1024) return `${(value / 1024).toFixed(1)} KB`;
  if (value < 1024 * 1024 * 1024) return `${(value / (1024 * 1024)).toFixed(1)} MB`;
  return `${(value / (1024 * 1024 * 1024)).toFixed(2)} GB`;
}

function humanize(value: string): string {
  return value
    .split('_')
    .filter(Boolean)
    .map((part) => part.charAt(0).toUpperCase() + part.slice(1))
    .join(' ');
}

function MappingCell({ repo }: { repo: AdminRepositoryItem }) {
  return (
    <div className="flex min-w-0 max-w-[280px] items-center gap-2">
      {repo.mapping_provider ? (
        <div className="min-w-0">
          <ProviderBadge
            slug={repo.mapping_provider}
            size="sm"
            muted
            className="max-w-40"
          />
          {repo.mapping_model && (
            <p className="mt-0.5 truncate text-xs text-muted-foreground">
              {repo.mapping_model}
            </p>
          )}
        </div>
      ) : (
        <span className="text-muted-foreground">Not configured</span>
      )}
      <Pill tone={toneForStatus(repo.mapping_health)} dot>
        {humanize(repo.mapping_health)}
      </Pill>
    </div>
  );
}

function RepoIdentity({ repo }: { repo: AdminRepositoryItem }) {
  return (
    <div className="min-w-0">
      <p className="max-w-[260px] truncate font-medium text-foreground" title={repo.full_name}>
        {repo.full_name}
      </p>
      <p className="flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground">
        <Pill tone={repo.source_kind === 'local_fs' ? 'info' : 'muted'}>
          {repo.source_kind === 'local_fs' ? 'Local' : 'GitHub'}
        </Pill>
        {[
          visibilityLabel(repositoryVisibility(repo)),
          repo.is_archived ? 'Archived' : null,
          repo.removed_at ? 'Removed' : null,
        ]
          .filter(Boolean)
          .join(', ')}
      </p>
      {repo.source_kind === 'local_fs' && (
        <p className="mt-1 truncate text-xs text-muted-foreground" title={repo.local_root_label ?? undefined}>
          {[
            repo.local_root_label ? `Root: ${repo.local_root_label}` : 'Root not recorded',
            repo.file_count !== null ? `${repo.file_count.toLocaleString()} files` : null,
            formatBytes(repo.total_bytes),
            repo.is_git ? 'git' : 'non-git',
          ]
            .filter(Boolean)
            .join(' · ')}
        </p>
      )}
    </div>
  );
}

export default function AdminRepositoriesPage() {
  const [user, setUser] = useState('');
  const [provider, setProvider] = useState('');
  const [mapping, setMapping] = useState<MappingFilter>('');
  const [source, setSource] = useState<SourceFilter>('');
  const [offset, setOffset] = useState(0);

  const { data, isPending, isError, refetch } = useQuery({
    queryKey: ['admin', 'repositories', { user, provider, mapping, source, offset }],
    queryFn: () =>
      adminApi.repositories({
        user: user || undefined,
        provider: provider || undefined,
        mapping: mapping || undefined,
        source: source || undefined,
        limit: PAGE_SIZE,
        offset,
      }),
    retry: 1,
  });

  const columns: DataTableColumn<AdminRepositoryItem>[] = [
    {
      key: 'repo',
      header: 'Repository',
      render: (repo) => <RepoIdentity repo={repo} />,
    },
    {
      key: 'owner',
      header: 'Owner',
      render: (repo) => (
        <div className="min-w-0">
          <p className="max-w-[220px] truncate text-foreground/80" title={repo.owner_email}>
            {repo.owner_email}
          </p>
          {repo.owner_github_username && (
            <p className="text-xs text-muted-foreground">
              @{repo.owner_github_username}
            </p>
          )}
        </div>
      ),
    },
    {
      key: 'installation',
      header: 'Installation',
      className: 'whitespace-nowrap',
      render: (repo) => (
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-foreground/80">
            {repo.installation_account_login ?? '—'}
          </span>
          {repo.installation_suspended_at && (
            <Pill tone="error" dot>
              Suspended
            </Pill>
          )}
          {repo.installation_permissions_ok === false && (
            <Pill tone="warning" dot>
              Perms issue
            </Pill>
          )}
        </div>
      ),
    },
    {
      key: 'mapping',
      header: 'Mapping',
      render: (repo) => <MappingCell repo={repo} />,
    },
    {
      key: 'reviews',
      header: 'Reviews',
      className: 'text-right',
      render: (repo) => (
        <div className="text-right">
          <p className="admin-figure text-foreground">{repo.review_count}</p>
          <p className="admin-figure whitespace-nowrap text-xs text-muted-foreground">
            {repo.last_review_at ? formatDateTime(repo.last_review_at) : '—'}
          </p>
        </div>
      ),
    },
    {
      key: 'failures',
      header: 'Failures 7d',
      className: 'text-right',
      render: (repo) => (
        <span
          className={`admin-figure ${
            repo.recent_failures_7d > 0 ? 'text-error' : 'text-muted-foreground'
          }`}
        >
          {repo.recent_failures_7d}
        </span>
      ),
    },
    {
      key: 'synced',
      header: 'Last synced',
      className: 'whitespace-nowrap',
      render: (repo) => (
        <span className="admin-figure whitespace-nowrap text-muted-foreground">
          {repo.last_synced_at ? formatDateTime(repo.last_synced_at) : '—'}
        </span>
      ),
    },
  ];

  return (
    <AdminPage
      eyebrow="Manage"
      title="Repositories"
      description={
        data
          ? `${data.total.toLocaleString()} repositor${
              data.total === 1 ? 'y' : 'ies'
            }`
          : 'Connected repositories, owners, and provider mappings.'
      }
    >
      <FilterBar label="Repository filters">
        <TextFilter
          value={user}
          onChange={(value) => {
            setUser(value);
            setOffset(0);
          }}
          placeholder="Owner email or GitHub…"
          ariaLabel="Filter by owner"
          className="w-full sm:w-60"
        />
        <TextFilter
          value={provider}
          onChange={(value) => {
            setProvider(value);
            setOffset(0);
          }}
          placeholder="Provider…"
          ariaLabel="Filter by provider"
          className="w-full sm:w-44"
        />
        <SelectFilter
          value={mapping}
          onChange={(event) => {
            setMapping(event.target.value as MappingFilter);
            setOffset(0);
          }}
          aria-label="Filter by mapping health"
          className="w-full sm:w-44"
        >
          <option value="">All mappings</option>
          <option value="ok">Healthy (ok)</option>
          <option value="stale">Stale</option>
          <option value="missing">Missing</option>
        </SelectFilter>
        <SelectFilter
          value={source}
          onChange={(event) => {
            setSource(event.target.value as SourceFilter);
            setOffset(0);
          }}
          aria-label="Filter by repository source"
          className="w-full sm:w-40"
        >
          <option value="">All sources</option>
          <option value="github">GitHub</option>
          <option value="local_fs">Local filesystem</option>
        </SelectFilter>
      </FilterBar>

      {isError && !isPending && (
        <QueryError
          message="Could not load repositories."
          onRetry={() => refetch()}
        />
      )}

      <DataTable
        columns={columns}
        rows={data?.items ?? []}
        keyOf={(repo) => repo.id}
        isLoading={isPending}
        empty={
          <EmptyState
            icon={<FolderGit2 size={22} />}
            title="No repositories found"
            description={
              user || provider || mapping || source
                ? 'No repositories match the current filters.'
                : 'No repositories have been connected yet.'
            }
            action={
              user || provider || mapping || source ? (
                <AdminButton
                  size="sm"
                  onClick={() => {
                    setUser('');
                    setProvider('');
                    setMapping('');
                    setSource('');
                    setOffset(0);
                  }}
                >
                  Clear filters
                </AdminButton>
              ) : undefined
            }
          />
        }
        renderMobileCard={(repo) => (
          <div className="rounded-xl border border-border bg-surface-1 p-4">
            <div className="flex items-start justify-between gap-3">
              <RepoIdentity repo={repo} />
              <Pill tone={toneForStatus(repo.mapping_health)} dot>
                {humanize(repo.mapping_health)}
              </Pill>
            </div>
            <p className="mt-2 text-xs text-muted-foreground">
              {repo.owner_email}
              {repo.owner_github_username ? ` (@${repo.owner_github_username})` : ''}
            </p>
            <div className="mt-1 flex min-w-0 flex-wrap items-center gap-2">
              {repo.mapping_provider ? (
                <ProviderBadge
                  slug={repo.mapping_provider}
                  size="sm"
                  muted
                  className="max-w-40"
                />
              ) : (
                <span className="text-xs text-muted-foreground">
                  No mapping configured
                </span>
              )}
              {repo.mapping_model && (
                <span className="text-xs text-muted-foreground">
                  {repo.mapping_model}
                </span>
              )}
            </div>
            <p className="admin-figure mt-1 text-xs text-muted-foreground">
              {repo.review_count} reviews ·{' '}
              <span className={repo.recent_failures_7d > 0 ? 'text-error' : ''}>
                {repo.recent_failures_7d} failures (7d)
              </span>
              {repo.installation_suspended_at ? ', installation suspended' : ''}
            </p>
          </div>
        )}
        ariaLabel="Repositories"
      />

      {data && (
        <Pagination
          total={data.total}
          limit={data.limit}
          offset={data.offset}
          onChange={setOffset}
        />
      )}
    </AdminPage>
  );
}
