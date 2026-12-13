'use client';

import { use, useMemo, useState } from 'react';
import Link from 'next/link';
import {
  useInfiniteQuery,
  useQuery,
  useQueryClient,
} from '@tanstack/react-query';
import {
  ArrowLeft,
  ChevronRight,
  GitBranch,
  GitCommitHorizontal,
  History,
  Play,
  RefreshCw,
} from 'lucide-react';
import { api, type LocalReviewHistory, type LocalReviewHistoryItem } from '@/lib/api';
import { PageHeader } from '@/components/shared/page-header';
import { EmptyState } from '@/components/shared/empty-state';
import { ErrorBanner } from '@/components/shared/error-banner';
import { SkeletonList } from '@/components/shared/skeleton';
import { extractApiError } from '@/lib/api-error';
import { Pill } from '@/components/shared/pill';
import { StatusBadge } from '@/components/shared/status-badge';
import BorderGlow from '@/components/ui/BorderGlow';
import { motion } from 'framer-motion';
import { LocalReviewDialog } from '@/components/shared/local-review-dialog';
import { formatDateTimeWithRelative } from '@/components/shared/time-ago';
import { control } from '@/lib/control-styles';
import { reviewsStreamUrl, useReviewStream } from '@/lib/events';
import {
  LOCAL_REVIEW_FILTERS,
  appendReviewPage,
  branchComparison,
  canLoadMore,
  filterCount,
  findingsLabel,
  formatDuration,
  hasActiveReviews,
  latestExecutionLabel,
  paginationRange,
  type LocalReviewFilter,
} from '@/lib/local-review-history';

const PAGE_SIZE = 20;

function SummaryMetric({
  label,
  value,
  tone,
  title,
}: {
  label: string;
  value: number | string;
  tone?: 'error' | 'warning' | 'success' | 'brand';
  title?: string;
}) {
  const valueTone =
    tone === 'error'
      ? 'text-error'
      : tone === 'warning'
        ? 'text-warning'
        : tone === 'success'
          ? 'text-success'
          : tone === 'brand'
            ? 'text-brand'
            : 'text-foreground';
  return (
    <div
      title={title}
      className="rounded-xl border border-border bg-surface-1 px-4 py-3"
    >
      <p className="text-[11px] font-medium uppercase tracking-wide text-muted-foreground">
        {label}
      </p>
      <p className={`mt-1 text-xl font-heading font-bold tabular-nums ${valueTone}`}>
        {value}
      </p>
    </div>
  );
}

function HistoryRow({ review }: { review: LocalReviewHistoryItem }) {
  const branches = branchComparison(review.current_branch, review.target_branch);
  const duration = formatDuration(
    review.latest_execution?.duration_ms ?? review.duration_ms,
  );
  const execution = review.latest_execution;
  const files = review.changed_files;
  // Same in-flight treatment as the GitHub reviews list (ReviewItem): an
  // animated glow while running, an amber glow + shimmer while queued.
  const isWaiting = review.status === 'queued' || review.status === 'pending';
  const isRunning = review.status === 'running';
  const isActive = isWaiting || isRunning;

  const card = (
    <Link
      href={`/reviews/${review.id}`}
      data-local-review-id={review.id}
      className={`group block rounded-xl p-4 transition-colors hover:border-brand/40 hover:bg-surface-2/40 ${
        isActive ? 'relative overflow-hidden' : 'border border-border bg-surface-1'
      }`}
    >
      {isWaiting && (
        <div
          className="absolute top-0 left-0 right-0 h-[2px] bg-warning/10 overflow-hidden rounded-t-xl"
          aria-hidden="true"
        >
          <motion.div
            className="h-full w-1/3 bg-gradient-to-r from-transparent via-amber-400 to-transparent"
            animate={{ x: ['-100%', '400%'] }}
            transition={{ duration: 2.8, repeat: Infinity, ease: 'linear' }}
          />
        </div>
      )}
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <span className="min-w-0 truncate text-sm font-semibold text-foreground">
              {review.title}
            </span>
            <StatusBadge status={review.status} />
            <Pill tone="muted">Local</Pill>
            {review.execution_count > 1 && (
              <Pill tone="muted" title="The review row is reused across reruns">
                {latestExecutionLabel(review)}
              </Pill>
            )}
            {review.truncated && (
              <Pill tone="warning" title="The change set was truncated before review">
                partial diff
              </Pill>
            )}
          </div>

          <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted-foreground">
            {branches && (
              <span className="inline-flex items-center gap-1">
                <GitBranch size={12} aria-hidden="true" />
                {branches}
              </span>
            )}
            {files != null && (
              <span>
                {files} file{files === 1 ? '' : 's'} changed
              </span>
            )}
            {review.additions != null && review.deletions != null && (
              <span className="font-mono">
                <span className="text-success">+{review.additions}</span>{' '}
                <span className="text-error">-{review.deletions}</span>
              </span>
            )}
            {!isActive && (
              <span
                className={
                  review.findings.critical > 0 || review.findings.high > 0
                    ? 'font-medium text-warning'
                    : undefined
                }
              >
                {findingsLabel(review.findings)}
              </span>
            )}
            {duration && <span>{duration}</span>}
            {execution?.provider && execution?.model && (
              <span className="truncate">
                {execution.provider} / {execution.model}
              </span>
            )}
            {review.created_at && (
              <span>{formatDateTimeWithRelative(review.created_at)}</span>
            )}
          </div>

          {isWaiting && (
            <div className="flex items-center gap-1.5 mt-2 text-[11px] text-warning/80">
              <span className="w-1.5 h-1.5 rounded-full bg-warning animate-pulse flex-shrink-0" />
              <span>Waiting for an available worker&hellip;</span>
            </div>
          )}

          {review.status === 'failed' && execution?.error_message && (
            <p className="mt-2 break-all rounded-lg border border-error/20 bg-error/5 p-2 font-mono text-[11px] text-error/90">
              {execution.error_message}
            </p>
          )}
        </div>
        <ChevronRight
          size={16}
          aria-hidden="true"
          className="mt-1 shrink-0 text-border transition-colors group-hover:text-brand"
        />
      </div>
    </Link>
  );

  if (isRunning) {
    return (
      <BorderGlow
        animated
        borderRadius={12}
        className="w-full rounded-xl"
        backgroundColor="var(--color-surface-1)"
        glowColor="192 100 64"
      >
        {card}
      </BorderGlow>
    );
  }

  if (isWaiting) {
    return (
      <div className="relative w-full rounded-xl opacity-[0.93] ring-1 ring-warning/25 shadow-[0_0_28px_-8px_rgba(234,179,8,0.35)] hover:shadow-[0_0_36px_-6px_rgba(234,179,8,0.5)] transition-all duration-300">
        <BorderGlow
          animated={false}
          borderRadius={12}
          className="w-full rounded-xl"
          backgroundColor="var(--color-surface-1)"
          glowColor="38 92 50"
          colors={['#f59e0b', '#fbbf24', '#fcd34d']}
        >
          {card}
        </BorderGlow>
      </div>
    );
  }

  return card;
}

export default function LocalRepositoryReviewsPage({
  params,
}: {
  params: Promise<{ id: string }>;
}) {
  const { id: repoId } = use(params);
  const queryClient = useQueryClient();
  const [filter, setFilter] = useState<LocalReviewFilter>('all');
  const [reviewOpen, setReviewOpen] = useState(false);

  const repositoriesQuery = useQuery({
    queryKey: ['local-repositories'],
    queryFn: () => api.getLocalRepositories(),
    staleTime: 30_000,
  });
  const repository = repositoriesQuery.data?.find((repo) => repo.id === repoId);

  const historyQuery = useInfiniteQuery({
    queryKey: ['local-reviews', repoId, filter],
    queryFn: ({ pageParam }) =>
      api.getLocalReviews(repoId, {
        status: filter,
        limit: PAGE_SIZE,
        offset: pageParam,
      }),
    initialPageParam: 0,
    getNextPageParam: (lastPage: LocalReviewHistory) =>
      lastPage.pagination.has_more
        ? lastPage.pagination.offset + lastPage.reviews.length
        : undefined,
    // Poll only while something is queued/running; SSE is the primary signal.
    refetchInterval: (query) => {
      const pages = query.state.data?.pages ?? [];
      const items = pages.flatMap((page) => page.reviews);
      return hasActiveReviews(items) ? 5000 : false;
    },
  });

  // Real-time: refresh as soon as this repository's review changes state.
  useReviewStream(reviewsStreamUrl(), (event) => {
    if (event.type !== 'review.updated' && event.type !== 'pr.state') return;
    void queryClient.invalidateQueries({ queryKey: ['local-reviews', repoId] });
  });

  const gitQuery = useQuery({
    queryKey: ['local-repo-git', repoId],
    queryFn: () => api.getLocalRepoGit(repoId),
    staleTime: 15_000,
    retry: false,
  });

  // Branches are only needed to open the dialog; don't cost a git call on load.
  const branchesQuery = useQuery({
    queryKey: ['local-repo-branches', repoId],
    queryFn: () => api.getLocalRepositoryBranches(repoId),
    enabled: reviewOpen,
    retry: false,
  });

  const history = historyQuery.data;
  const summary = history?.pages[0]?.summary;
  const firstPage = history?.pages[0];
  const reviews = useMemo(
    () =>
      (history?.pages ?? []).reduce<LocalReviewHistoryItem[]>(
        (items, page) => appendReviewPage(items, page.reviews),
        [],
      ),
    [history],
  );
  const pagination = history?.pages[history.pages.length - 1]?.pagination;
  const range = paginationRange(pagination, reviews.length);
  const showOverview = !historyQuery.isError || reviews.length > 0;
  const activeCount = hasActiveReviews(reviews);
  const branchName =
    gitQuery.data?.branch ?? branchesQuery.data?.current_branch ?? null;
  const repositoryBlock = firstPage?.repository;
  const displayName =
    repository?.name ?? repositoryBlock?.name ?? 'Local repository';
  const description =
    repository?.description ??
    repositoryBlock?.description ??
    'Review history for this local checkout. Nothing is pushed to GitHub.';

  const handleStarted = () => {
    setReviewOpen(false);
    // A queued review belongs in the unfiltered feed regardless of the
    // filter the developer was browsing.
    setFilter('all');
    void queryClient.invalidateQueries({ queryKey: ['local-reviews', repoId] });
  };

  const newReviewButton = (
    <button
      type="button"
      data-new-review
      onClick={() => setReviewOpen(true)}
      className={control('primary', 'md')}
    >
      <Play size={14} />
      New review
    </button>
  );

  if (!repositoriesQuery.isPending && !repository && historyQuery.isError) {
    return (
      <div className="mx-auto w-full max-w-[1200px] space-y-6 p-4 md:p-6 lg:p-8">
        <PageHeader
          title="Local repository reviews"
          support="This checkout is not part of the current account."
        />
        <EmptyState
          icon={<History size={20} />}
          title="Repository not found"
          description="This local repository does not exist for the signed-in account."
          action={
            <Link href="/local-repositories" className={control('primary', 'sm')}>
              <ArrowLeft size={14} />
              Back to local repositories
            </Link>
          }
        />
      </div>
    );
  }

  return (
    <div className="mx-auto w-full max-w-[1200px] space-y-6 p-4 md:p-6 lg:p-8">
      <header className="admin-hero admin-tick p-5 sm:p-6">
        <nav
          aria-label="Breadcrumb"
          className="mb-4 flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground"
        >
          <Link
            href="/local-repositories"
            className="inline-flex items-center gap-1 rounded transition-colors hover:text-foreground"
          >
            <ArrowLeft size={12} aria-hidden="true" />
            Local repositories
          </Link>
          <span aria-hidden="true">/</span>
          <Link
            href={`/local-repositories/${repoId}`}
            className="truncate rounded transition-colors hover:text-foreground"
          >
            {displayName}
          </Link>
          <span aria-hidden="true">/</span>
          <span className="text-foreground/80">Reviews</span>
        </nav>

        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="min-w-0">
            <h1 className="flex flex-wrap items-center gap-2 text-2xl font-heading font-bold tracking-tight text-foreground md:text-3xl">
              Reviews
              <span className="text-base font-medium text-muted-foreground">
                {displayName}
              </span>
            </h1>
            <p className="mt-1 max-w-[72ch] text-sm text-muted-foreground md:text-base">
              {description}
            </p>
            <div className="mt-3 flex flex-wrap items-center gap-1.5">
              {branchName && (
                <Pill tone="brand">
                  <GitBranch size={11} aria-hidden="true" />
                  {branchName}
                </Pill>
              )}
              <Pill
                tone={
                  repositoryBlock?.reviews_enabled === false ? 'warning' : 'success'
                }
                dot
              >
                {repositoryBlock?.reviews_enabled === false
                  ? 'Reviews paused'
                  : 'Reviews enabled'}
              </Pill>
              {gitQuery.data?.status && (
                <Pill tone={gitQuery.data.status === 'dirty' ? 'warning' : 'muted'}>
                  working tree {gitQuery.data.status}
                </Pill>
              )}
              <Pill tone="muted">read-only</Pill>
            </div>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={() => void historyQuery.refetch()}
              disabled={historyQuery.isFetching}
              className={control('ghost', 'sm')}
              title="Reload review history"
            >
              <RefreshCw size={13} className={historyQuery.isFetching ? 'animate-spin' : undefined} />
              Refresh
            </button>
            {newReviewButton}
          </div>
        </div>
      </header>

      {historyQuery.isError ? (
        <ErrorBanner
          message={`Failed to load this repository's review history. ${extractApiError(
            historyQuery.error,
            'The request failed.',
          ).message}`}
          action={
            <button
              type="button"
              onClick={() => void historyQuery.refetch()}
              className={control('outline', 'sm')}
            >
              Retry
            </button>
          }
        />
      ) : null}

      {showOverview && (
        <>
          <section aria-label="Review summary" className="grid grid-cols-2 gap-3 sm:grid-cols-3 xl:grid-cols-6">
        <SummaryMetric label="Total reviews" value={summary?.total_reviews ?? 0} />
        <SummaryMetric
          label="Completed"
          value={summary?.completed ?? 0}
          tone="success"
        />
        <SummaryMetric
          label="In progress"
          value={summary?.in_progress ?? 0}
          tone="warning"
          title="Queued, pending or running"
        />
        <SummaryMetric
          label="Failed"
          value={summary?.failed ?? 0}
          tone="error"
        />
        <SummaryMetric
          label="Findings"
          value={summary?.total_findings ?? 0}
          title="Verified findings from the latest execution of each review"
        />
        <SummaryMetric
          label="Critical"
          value={summary?.critical_findings ?? 0}
          tone={(summary?.critical_findings ?? 0) > 0 ? 'error' : undefined}
        />
      </section>

      <div className="flex flex-wrap items-center gap-2" role="group" aria-label="Filter reviews by status">
        {LOCAL_REVIEW_FILTERS.map((option) => {
          const selected = filter === option.value;
          const count = filterCount(summary, option.value);
          return (
            <button
              key={option.value}
              type="button"
              aria-pressed={selected}
              onClick={() => setFilter(option.value)}
              className={`inline-flex items-center gap-1.5 rounded-lg border px-3 py-1.5 text-xs font-medium transition-colors ${
                selected
                  ? 'border-foreground bg-foreground text-background'
                  : 'border-border bg-surface-1 text-muted-foreground hover:bg-surface-3 hover:text-foreground'
              }`}
            >
              {option.label}
              <span
                className={`rounded-full px-1.5 py-0.5 text-[10px] tabular-nums ${
                  selected ? 'bg-background/20' : 'bg-muted'
                }`}
              >
                {count}
              </span>
            </button>
          );
        })}
        {activeCount && (
          <span className="ml-auto inline-flex items-center gap-1.5 text-[11px] text-warning">
            <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-warning" />
            live status updates
          </span>
        )}
      </div>
        </>
      )}

      {historyQuery.isPending ? (
        <SkeletonList count={4} height="h-24" />
      ) : historyQuery.isError && reviews.length === 0 ? null : reviews.length === 0 ? (
        <EmptyState
          icon={<History size={20} />}
          title={
            filter === 'all'
              ? 'No reviews yet for this repository'
              : `No ${LOCAL_REVIEW_FILTERS.find((option) => option.value === filter)?.label.toLowerCase()} reviews`
          }
          description={
            filter === 'all'
              ? 'Start a review of the current local changes. The Review Engine reads this checkout directly — nothing is committed or pushed.'
              : 'Switch to All to see every persisted review for this repository.'
          }
          action={
            filter === 'all' ? (
              newReviewButton
            ) : (
              <button
                type="button"
                onClick={() => setFilter('all')}
                className={control('outline', 'sm')}
              >
                Show all reviews
              </button>
            )
          }
        />
      ) : (
        <>
          <div className="space-y-3">
            {reviews.map((review) => (
              <HistoryRow key={review.id} review={review} />
            ))}
          </div>

          <div className="flex flex-wrap items-center justify-between gap-3 pt-1">
            <p className="text-xs text-muted-foreground" data-review-range>
              {range.total > 0
                ? `Showing ${range.start}–${range.end} of ${range.total}`
                : 'No reviews'}
            </p>
            {canLoadMore(pagination) && (
              <button
                type="button"
                onClick={() => void historyQuery.fetchNextPage()}
                disabled={historyQuery.isFetchingNextPage}
                className={control('outline', 'sm')}
              >
                <GitCommitHorizontal size={13} />
                {historyQuery.isFetchingNextPage ? 'Loading…' : 'Load more'}
              </button>
            )}
          </div>
        </>
      )}

      <LocalReviewDialog
        open={reviewOpen}
        onClose={() => setReviewOpen(false)}
        repositoryId={repoId}
        repositoryName={displayName}
        branches={branchesQuery.data?.branches ?? []}
        currentBranch={branchName}
        onStarted={handleStarted}
      />
    </div>
  );
}
