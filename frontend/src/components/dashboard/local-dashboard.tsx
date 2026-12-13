'use client';

import Link from 'next/link';
import { useMemo } from 'react';
import { useQuery } from '@tanstack/react-query';
import {
  Activity,
  ArrowUpRight,
  Box,
  Coins,
  FileCode2,
  FolderGit2,
  HardDrive,
} from 'lucide-react';

import { api } from '@/lib/api';
import { useAuthStore } from '@/store/useAuthStore';
import { KpiTile } from '@/components/admin/metrics';
import { LocalTelemetryBadge } from '@/components/shared/local-telemetry-badge';
import { VisibilityBadge } from '@/components/shared/visibility-badge';
import { ActiveReviewBadge } from '@/components/shared/status-badge';
import { EmptyState } from '@/components/shared/empty-state';
import { ErrorBanner } from '@/components/shared/error-banner';
import { ErrorState } from '@/components/shared/error-state';
import { SkeletonCard, SkeletonList } from '@/components/shared/skeleton';
import { formatInteger } from '@/lib/analytics-format';
import { describeListState } from '@/lib/list-state';
import { extractApiError } from '@/lib/api-error';

/**
 * Dashboard for the zero-sign-in local workspace.
 *
 * The GitHub dashboard counts connected repositories, PRs and reviews through
 * the cloud platform API, which a local-only session is refused. This variant
 * reads the same local sources the Local Repositories and Usage pages use, so
 * Dashboard can be a first-class local route instead of a guarded dead end.
 */
export function LocalDashboard() {
  const { user } = useAuthStore();

  const {
    data: repositoriesData,
    isLoading: repositoriesLoading,
    error: repositoriesError,
    refetch: refetchRepositories,
  } = useQuery({
    queryKey: ['local-repositories'],
    queryFn: api.getLocalRepositories,
    refetchInterval: 15_000,
  });
  const repositories = useMemo(() => repositoriesData ?? [], [repositoriesData]);

  const {
    data: usage,
    isLoading: usageLoading,
    error: usageError,
    refetch: refetchUsage,
  } = useQuery({
    queryKey: ['workspace', 'local', 'usage'],
    queryFn: () => api.getLocalUsage(),
    staleTime: 15_000,
    retry: 1,
  });

  const repositoriesFailure = repositoriesError
    ? extractApiError(repositoriesError, 'The local repositories request failed.')
    : null;
  const repositoriesMessage = repositoriesFailure?.message ?? 'The request failed.';
  const usageFailure = usageError
    ? extractApiError(usageError, 'The usage request failed.')
    : null;
  const usageMessage = usageFailure?.message ?? 'The request failed.';
  const repositoriesListState = describeListState({
    isLoading: repositoriesLoading,
    error: repositoriesError,
    count: repositories.length,
  });

  const filesIndexed = repositories.reduce(
    (sum, repo) => sum + (repo.file_count ?? 0),
    0,
  );
  const reviewsEnabled = repositories.filter((repo) => repo.reviews_enabled).length;
  const activeReviews = repositories.filter(
    (repo) =>
      repo.active_review_status === 'queued' ||
      repo.active_review_status === 'pending' ||
      repo.active_review_status === 'running',
  ).length;

  return (
    <div className="mx-auto w-full max-w-[1200px] p-4 md:p-6 lg:p-8">
      {/* Header */}
      <div className="mb-8 flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="font-heading text-2xl font-bold tracking-tight text-foreground md:text-3xl">
            Welcome back, {user?.name?.split(' ')[0] ?? 'developer'}
          </h1>
          <p className="mt-1 text-muted-foreground">
            Your local workspace on this machine, at a glance.
          </p>
        </div>
        <LocalTelemetryBadge />
      </div>

      {/* Separate failures stay separate: a failed usage request used to blank
          the repository list under the same banner. */}
      {usageError && (
        <ErrorBanner
          message={`Model run statistics could not be loaded. Repository data below is unaffected. ${usageMessage}`}
          action={
            <button
              type="button"
              onClick={() => void refetchUsage()}
              className="cursor-pointer rounded-lg border border-error/30 px-3 py-1.5 text-xs font-medium text-error transition-colors hover:bg-error/10"
            >
              Retry
            </button>
          }
        />
      )}
      {repositoriesError && repositories.length > 0 && (
        <ErrorBanner
          message={`Could not refresh local repositories. Showing the last loaded list. ${repositoriesMessage}`}
          action={
            <button
              type="button"
              onClick={() => void refetchRepositories()}
              className="cursor-pointer rounded-lg border border-error/30 px-3 py-1.5 text-xs font-medium text-error transition-colors hover:bg-error/10"
            >
              Retry
            </button>
          }
        />
      )}

      {/* KPI tiles */}
      {repositoriesLoading || usageLoading ? (
        <SkeletonCard count={4} />
      ) : (
        <div className="mb-8 grid grid-cols-2 gap-3 lg:grid-cols-4">
          <KpiTile
            label="Local repositories"
            value={formatInteger(repositories.length)}
            sub={`${reviewsEnabled} with reviews enabled`}
            icon={<FolderGit2 size={14} />}
          />
          <KpiTile
            label="Files indexed"
            value={formatInteger(filesIndexed)}
            sub="Across every checkout"
            icon={<FileCode2 size={14} />}
            tone="info"
          />
          <KpiTile
            label="Model runs"
            value={usage ? formatInteger(usage.totals.runs) : '—'}
            sub={
              usage
                ? `${formatInteger(usage.totals.completed_runs)} completed`
                : 'No runs recorded yet'
            }
            icon={<Activity size={14} />}
            tone="success"
          />
          <KpiTile
            label="Tokens"
            value={usage ? formatInteger(usage.totals.total_tokens) : '—'}
            sub={
              usage
                ? `${formatInteger(usage.totals.input_tokens)} in · ${formatInteger(usage.totals.output_tokens)} out`
                : 'Prompt + completion'
            }
            icon={<Coins size={14} />}
            tone="warning"
          />
        </div>
      )}

      {/* Local repositories */}
      <section aria-labelledby="local-dashboard-repos">
          <div className="mb-4 flex items-center justify-between gap-3">
            <div className="flex items-center gap-2">
              <h2 id="local-dashboard-repos" className="text-lg font-bold text-foreground">
                Local repositories
              </h2>
              {activeReviews > 0 && (
                <span className="flex items-center gap-1.5 text-xs text-info">
                  <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-info" />
                  {activeReviews} active
                </span>
              )}
            </div>
            <Link
              href="/local-repositories"
              className="inline-flex items-center gap-1 text-sm text-brand transition-colors hover:text-brand-hover"
            >
              View all
              <ArrowUpRight size={14} aria-hidden="true" />
            </Link>
          </div>

          {repositoriesListState.state === 'loading' ? (
            <SkeletonList count={3} />
          ) : repositoriesListState.state === 'error' ? (
            <ErrorState
              title="Failed to load local repositories"
              message={repositoriesMessage}
              onRetry={() => void refetchRepositories()}
            />
          ) : repositoriesListState.state === 'empty' ? (
            <EmptyState
              icon={<HardDrive size={28} />}
              title="No local repositories connected yet"
              description="Connect a checkout on this host to index it and start reviewing."
              action={
                <Link
                  href="/local-repositories"
                  className="inline-flex items-center gap-1.5 rounded-lg bg-brand-solid px-3 py-2 text-sm font-medium text-brand-foreground transition-colors hover:bg-brand-solid-hover"
                >
                  <FolderGit2 size={14} aria-hidden="true" />
                  Connect a repository
                </Link>
              }
            />
          ) : (
            <ul className="divide-y divide-border overflow-hidden rounded-xl border border-border bg-surface-1">
              {repositories.map((repo) => (
                <li key={repo.id}>
                  <div className="flex flex-wrap items-center gap-x-3 gap-y-2 px-4 py-3 transition-colors hover:bg-surface-2/60">
                    <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg border border-border bg-surface-2 text-muted-foreground">
                      <Box size={16} aria-hidden="true" />
                    </span>
                    <div className="min-w-0 flex-1">
                      <div className="flex flex-wrap items-baseline gap-x-1.5">
                        <span className="truncate font-heading text-sm font-bold text-foreground">
                          {repo.name}
                        </span>
                        <VisibilityBadge
                          repo={{ visibility: repo.visibility, is_private: repo.is_private }}
                        />
                        {repo.active_review_status && (
                          <ActiveReviewBadge status={repo.active_review_status} />
                        )}
                      </div>
                      <p className="mt-0.5 truncate text-xs text-muted-foreground">
                        {repo.root_label ??
                          repo.local_root_label ??
                          'Local checkout'}
                        {typeof repo.file_count === 'number'
                          ? ` · ${repo.file_count.toLocaleString()} file${repo.file_count === 1 ? '' : 's'}`
                          : ''}
                      </p>
                    </div>
                    <div className="flex shrink-0 items-center gap-1.5">
                      <Link
                        href={`/local-repositories/${repo.id}/reviews`}
                        className="rounded-lg border border-border px-2.5 py-1.5 text-xs font-medium text-foreground transition-colors hover:border-brand/40 hover:bg-surface-2"
                      >
                        Reviews
                      </Link>
                      <Link
                        href={`/local-repositories/${repo.id}`}
                        className="rounded-lg border border-transparent px-2.5 py-1.5 text-xs font-medium text-muted-foreground transition-colors hover:bg-surface-2 hover:text-foreground"
                      >
                        Details
                      </Link>
                    </div>
                  </div>
                </li>
              ))}
            </ul>
          )}
        </section>
    </div>
  );
}
