'use client';

import { useState, useMemo } from 'react';
import { api } from '@/lib/api';
import { GitBranchIcon } from '@animateicons/react/lucide';
import { CalendarIcon, ChevronDown, FolderGit2, GitPullRequest, RotateCcw, LockIcon } from 'lucide-react';
import { EmptyState } from '@/components/shared/empty-state';
import { ErrorBanner } from '@/components/shared/error-banner';
import { ErrorState } from '@/components/shared/error-state';
import { FeatureUnavailable } from '@/components/shared/feature-unavailable';
import { SkeletonList } from '@/components/shared/skeleton';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { ReviewItem } from '@/components/shared/review-item';
import { ReviewActions } from '@/components/shared/review-actions';
import { usePlatformFeatures, featureState } from '@/lib/use-platform-features';
import { DateRangeFilter } from '@/components/shared/date-range-filter';
import { useToast } from '@/components/ui/toaster';
import { useReviewStream, reviewsStreamUrl } from '@/lib/events';
import { apiErrorMessage, extractApiError, lifecycleFailureLog } from '@/lib/api-error';
import { describeListState } from '@/lib/list-state';

const filterOptions = [
  { label: 'All statuses', value: 'all' },
  { label: 'Queued', value: 'queued' },
  { label: 'Running', value: 'running' },
  { label: 'Completed', value: 'completed' },
  { label: 'Failed', value: 'failed' },
  { label: 'Pending', value: 'pending' },
  { label: 'Cancelled', value: 'cancelled' },
  { label: 'Stopped', value: 'stopped' },
  { label: 'Timed out', value: 'timed_out' },
];

/* ─── Main Page ─── */
export default function ReviewsPage() {
  const queryClient = useQueryClient();
  const { toast } = useToast();
  const { data: platformFeatures } = usePlatformFeatures();
  const initiationState = featureState(platformFeatures, 'review_initiation');
  const initiationEnabled = initiationState.status === 'enabled';
  const [filter, setFilter] = useState<string>('all');
  const [searchQuery, setSearchQuery] = useState('');
  const [selectedRepo, setSelectedRepo] = useState<string>('all');
  const [selectedPR, setSelectedPR] = useState<string>('all');
  const [actioningReview, setActioningReview] = useState<{ id: string; action: string } | null>(null);

  // Date range state
  const [fromDate, setFromDate] = useState('');
  const [toDate, setToDate] = useState('');
  const [fromTime, setFromTime] = useState('00:00');
  const [toTime, setToTime] = useState('23:59');
  const [useTime, setUseTime] = useState(false);
  const [showDateFilter, setShowDateFilter] = useState(false);

  // Fetch reviews — SSE pushes status changes, 30s polling is the fallback
  const { data: reviewsData, isLoading, error, refetch } = useQuery({
    queryKey: ['reviews'],
    queryFn: () => api.getReviews(100),
    refetchInterval: 30000,
  });
  // ``reviewsData`` is undefined until the first success. Defaulting it to
  // ``[]`` inside the query hid the difference between "the backend has no
  // reviews" and "the request failed", which is exactly the state a drifted
  // database produced.
  const reviews = useMemo(() => reviewsData ?? [], [reviewsData]);

  // Real-time: refresh the list the moment any review or PR state changes
  useReviewStream(reviewsStreamUrl(), (event) => {
    if (event.type === 'review.updated' || event.type === 'pr.state') {
      queryClient.invalidateQueries({ queryKey: ['reviews'] });
    }
  });

  // Fetch connected repositories
  const { data: repositories = [] } = useQuery({
    queryKey: ['repositories'],
    queryFn: () => api.getRepositories(),
  });

  // Lifecycle mutations — the same review row is reused, so refresh the list in place
  const rerunMutation = useMutation({
    mutationFn: (id: string) => api.rerunReview(id),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['reviews'] });
      toast({ title: 'Rerun initiated', type: 'success' });
    },
    onError: (err: unknown) => {
      toast({ title: 'Rerun failed', description: apiErrorMessage(err, 'The rerun was not queued. Please try again.'), type: 'error' });
    },
  });

  const retryMutation = useMutation({
    mutationFn: (id: string) => api.retryReview(id),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['reviews'] });
      toast({ title: 'Retry initiated', type: 'success' });
    },
    onError: (err: unknown) => {
      toast({ title: 'Retry failed', description: apiErrorMessage(err, 'The retry was not queued. Please try again.'), type: 'error' });
    },
  });

  const restartMutation = useMutation({
    mutationFn: (id: string) => api.restartReview(id),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['reviews'] });
      toast({ title: 'Restart initiated', type: 'success' });
    },
    onError: (err: unknown) => {
      toast({ title: 'Restart failed', description: apiErrorMessage(err, 'The restart was not queued. Please try again.'), type: 'error' });
    },
  });

  const cancelMutation = useMutation({
    mutationFn: (id: string) => api.cancelReview(id),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['reviews'] });
      toast({ title: 'Review cancelled', type: 'success' });
    },
    onError: (err: unknown) => {
      toast({ title: 'Cancel failed', description: apiErrorMessage(err, 'The review could not be cancelled.'), type: 'error' });
    },
  });

  // Build Connected Repowise options
  const repoOptions = useMemo(() => {
    const repoMap = new Map<string, string>();
    repositories.forEach((repo) => {
      if (repo.full_name) {
        repoMap.set(repo.full_name, repo.full_name);
      }
    });
    reviews.forEach((review) => {
      if (review.repository?.full_name) {
        repoMap.set(review.repository.full_name, review.repository.full_name);
      }
    });
    return Array.from(repoMap.values()).sort();
  }, [repositories, reviews]);

  // Build Pull Request Wise options (filtered by selectedRepo if active)
  const prOptions = useMemo(() => {
    const prMap = new Map<string, { pr_number: number; title: string; repo: string }>();
    reviews.forEach((review) => {
      // Local reviews have no pull request number, so they never appear as a
      // PR option; they stay visible under "All pull requests".
      if (review.pull_request && review.pull_request.pr_number !== null) {
        const repoName = review.repository?.full_name || '';
        if (selectedRepo !== 'all' && repoName !== selectedRepo) {
          return;
        }
        const prKey = `${repoName}#${review.pull_request.pr_number}`;
        if (!prMap.has(prKey)) {
          prMap.set(prKey, {
            pr_number: review.pull_request.pr_number,
            title: review.pull_request.title || 'Untitled PR',
            repo: repoName,
          });
        }
      }
    });

    return Array.from(prMap.values()).sort((a, b) => b.pr_number - a.pr_number);
  }, [reviews, selectedRepo]);

  const clearDateFilter = () => {
    setFromDate(''); setToDate('');
    setFromTime('00:00'); setToTime('23:59');
    setUseTime(false);
  };

  const clearAllFilters = () => {
    setFilter('all');
    setSearchQuery('');
    setSelectedRepo('all');
    setSelectedPR('all');
    clearDateFilter();
  };

  // Each Review row is one PR lifecycle: opened/reopened create a new row (new
  // card), while rerun/retry/restart/synchronize mutate the same row in place.
  // No deduping — every lifecycle gets its own card, previous ones stay as
  // historical data. The API already returns rows newest-first.
  const filteredReviews = useMemo(() => {
    // Apply filters to the full list
    return reviews.filter((review) => {
      // 1. Status Filter
      if (filter !== 'all' && review.status !== filter) return false;

      // 2. Search Query Filter
      if (searchQuery) {
        const q = searchQuery.toLowerCase();
        const title = (review.pull_request?.title || '').toLowerCase();
        const repo = (review.repository?.full_name || '').toLowerCase();
        const author = (review.pull_request?.author || '').toLowerCase();
        const prNum = `#${review.pull_request?.pr_number || ''}`;
        // Local reviews are searchable by source and by the branches reviewed.
        const sourceLabel =
          review.source === 'local'
            ? `local changes ${review.local_changes?.base_ref ?? ''} ${review.local_changes?.head_ref ?? ''}`
            : '';
        if (
          !title.includes(q) &&
          !repo.includes(q) &&
          !author.includes(q) &&
          !prNum.includes(q) &&
          !sourceLabel.includes(q)
        )
          return false;
      }

      // 3. Connected Repository Filter
      if (selectedRepo !== 'all') {
        const repoFullName = review.repository?.full_name || '';
        const repoName = review.repository?.name || '';
        if (repoFullName !== selectedRepo && repoName !== selectedRepo) return false;
      }

      // 4. Pull Request Wise Filter
      if (selectedPR !== 'all') {
        if (String(review.pull_request?.pr_number) !== String(selectedPR)) return false;
      }

      // 5. Date Range Filter
      if (fromDate) {
        const reviewDate = new Date(review.created_at ?? '');
        const startStr = useTime && fromTime ? `${fromDate}T${fromTime}:00` : `${fromDate}T00:00:00`;
        if (reviewDate < new Date(startStr)) return false;
      }
      if (toDate) {
        const reviewDate = new Date(review.created_at ?? '');
        const endStr = useTime && toTime ? `${toDate}T${toTime}:59` : `${toDate}T23:59:59`;
        if (reviewDate > new Date(endStr)) return false;
      }

      return true;
    });
  }, [reviews, filter, searchQuery, selectedRepo, selectedPR, fromDate, toDate, fromTime, toTime, useTime]);

  // Compute global queue positions for pending/running (oldest first = #1)
  // Uses the full reviews array so position is stable regardless of current filters
  const queuePositionMap = useMemo(() => {
    const map = new Map<string, number>();
    const pendingCounter: Record<string, number> = {};
    // Sort by created_at ascending so oldest queued item = #1
    const sorted = [...reviews].sort((a, b) =>
      new Date(a.created_at ?? 0).getTime() - new Date(b.created_at ?? 0).getTime()
    );
    for (const r of sorted) {
      if (r.status === 'pending' || r.status === 'running') {
        pendingCounter[r.status] = (pendingCounter[r.status] ?? 0) + 1;
        map.set(r.id, pendingCounter[r.status]);
      }
    }
    return map;
  }, [reviews]);

  // One decision for the whole list: error, loading, legitimately empty, or
  // ready. A failed request must never render the "no reviews yet" empty state
  // — that is what made a broken database look like an untouched workspace.
  const failure = error ? extractApiError(error, 'The reviews request failed.') : null;
  const failureMessage = failure?.message ?? 'The reviews request failed.';
  const authFailure = Boolean(failure && (failure.status === 401 || failure.status === 403));
  const listState = describeListState({
    isLoading,
    error,
    count: filteredReviews.length,
    retainedCount: reviews.length,
  });

  const hasDateFilter = Boolean(fromDate || toDate);
  const hasActiveFilters = Boolean(
    filter !== 'all' ||
    searchQuery !== '' ||
    selectedRepo !== 'all' ||
    selectedPR !== 'all' ||
    hasDateFilter
  );

  const handleLifecycleAction = async (reviewId: string, action: string) => {
    // Mirror the backend's per-PR active-review lock: a terminal review cannot
    // rerun/retry/restart while another review for the same PR is active.
    const target = reviews.find((r) => r.id === reviewId);
    if (target?.pr_has_active_review && action !== 'cancel') return;
    setActioningReview({ id: reviewId, action });
    try {
      switch (action) {
        case 'rerun': await rerunMutation.mutateAsync(reviewId); break;
        case 'retry': await retryMutation.mutateAsync(reviewId); break;
        case 'restart': await restartMutation.mutateAsync(reviewId); break;
        case 'cancel': await cancelMutation.mutateAsync(reviewId); break;
      }
    } catch (error) {
      // Mutation onError already surfaces the message; this prevents the
      // async click handler from becoming an unhandled rejection. Log the
      // normalized projection — the raw axios error serializes as `{}`
      // (its useful fields are non-enumerable) and may carry headers.
      console.error('[reviews] lifecycle action failed', lifecycleFailureLog(action, error));
    } finally {
      setActioningReview(null);
    }
  };

  /* ─── PR State indicator ─── */
  const PRStateIndicator = ({ state }: { state: string }) => {
    if (state === 'unknown') return null;
    const label = state === 'open' ? 'Open' : state === 'closed' ? 'Closed' : state === 'merged' ? 'Merged' : state;
    return (
      <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-md text-xs font-medium bg-muted text-muted-foreground border border-border ml-auto shrink-0" title={`PR is ${label}`}>
        <LockIcon size={10} />
        {label}
      </span>
    );
  };

  const reviewsFeatureState = featureState(platformFeatures, 'reviews');
  if (reviewsFeatureState.status !== 'enabled') {
    return (
      <div className="w-full max-w-[1200px] mx-auto p-4 md:p-6 lg:p-8">
        <FeatureUnavailable
          status={reviewsFeatureState.status}
          message={reviewsFeatureState.message}
          title="Reviews is unavailable"
          variant="page"
        />
      </div>
    );
  }

  return (
    <div className="w-full max-w-[1200px] mx-auto p-4 md:p-6 lg:p-8">
      {/* Header Bar */}
      <div className="flex items-start justify-between mb-8 flex-wrap gap-4">
        <div>
          <h1 className="text-2xl md:text-3xl font-heading font-bold tracking-tight text-foreground">Reviews</h1>
          <p className="text-muted-foreground mt-1 text-sm">Your latest AI code reviews across connected repositories (up to 100 shown).</p>
        </div>
        <div className="flex items-center gap-2">
          {hasActiveFilters && (
            <button
              onClick={clearAllFilters}
              className="flex items-center gap-1.5 px-3 py-2 rounded-lg text-xs font-medium bg-surface-1 border border-border text-muted-foreground hover:text-foreground hover:bg-surface-3 transition-colors cursor-pointer"
            >
              <RotateCcw size={13} />
              Reset filters
            </button>
          )}
          {/* Calendar toggle button */}
          <button
            onClick={() => setShowDateFilter(o => !o)}
            className={`flex items-center gap-2 px-3.5 py-2 rounded-lg text-sm font-medium border transition-colors cursor-pointer ${
              showDateFilter || hasDateFilter
                ? 'bg-brand/10 border-brand/30 text-brand'
                : 'bg-surface-1 border-border text-muted-foreground hover:text-foreground hover:bg-surface-3'
            }`}
          >
            <CalendarIcon size={15} />
            Date filter
            {hasDateFilter && (
              <span className="ml-1 w-1.5 h-1.5 rounded-full bg-brand animate-pulse" />
            )}
          </button>
        </div>
      </div>

      {/* Primary Filter Controls Bar */}
      <div className="space-y-3 mb-6">
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
          {/* Search Input */}
          <div className="w-full">
            <label htmlFor="review-search" className="sr-only">Search reviews</label>
            <input
              id="review-search"
              type="text"
              placeholder="Search by title, repo, author..."
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              className="w-full h-10 px-3.5 py-2 bg-surface-1 border border-border rounded-lg text-sm text-foreground placeholder:text-muted-foreground focus:outline-none focus:ring-2 focus:ring-brand/40 focus:border-brand/60 transition-colors"
            />
          </div>

          {/* Connected Repowise Filter */}
          <div className="relative w-full">
            <div className="absolute inset-y-0 left-3 flex items-center pointer-events-none text-muted-foreground">
              <FolderGit2 size={15} />
            </div>
            <select
              value={selectedRepo}
              onChange={(e) => {
                setSelectedRepo(e.target.value);
                setSelectedPR('all');
              }}
              className={`w-full h-10 pl-9 pr-8 bg-surface-1 border rounded-lg text-sm text-foreground focus:outline-none focus:ring-2 focus:ring-brand/40 focus:border-brand/60 transition-colors appearance-none cursor-pointer ${
                selectedRepo !== 'all' ? 'border-brand/50 text-brand bg-brand/5 font-medium' : 'border-border'
              }`}
            >
              <option value="all">All connected repositories</option>
              {repoOptions.map((repo) => (
                <option key={repo} value={repo}>
                  {repo}
                </option>
              ))}
            </select>
            <div className="absolute inset-y-0 right-3 flex items-center pointer-events-none text-muted-foreground">
              <ChevronDown size={14} />
            </div>
          </div>

          {/* Pull Request Wise Filter */}
          <div className="relative w-full">
            <div className="absolute inset-y-0 left-3 flex items-center pointer-events-none text-muted-foreground">
              <GitPullRequest size={15} />
            </div>
            <select
              value={selectedPR}
              onChange={(e) => setSelectedPR(e.target.value)}
              className={`w-full h-10 pl-9 pr-8 bg-surface-1 border rounded-lg text-sm text-foreground focus:outline-none focus:ring-2 focus:ring-brand/40 focus:border-brand/60 transition-colors appearance-none cursor-pointer ${
                selectedPR !== 'all' ? 'border-brand/50 text-brand bg-brand/5 font-medium' : 'border-border'
              }`}
            >
              <option value="all">
                {selectedRepo !== 'all' ? 'All PRs in repo' : 'All pull requests'}
              </option>
              {prOptions.map((pr) => (
                <option key={`${pr.repo}#${pr.pr_number}`} value={String(pr.pr_number)}>
                  PR #{pr.pr_number}: {pr.title.length > 28 ? `${pr.title.slice(0, 28)}...` : pr.title}
                </option>
              ))}
            </select>
            <div className="absolute inset-y-0 right-3 flex items-center pointer-events-none text-muted-foreground">
              <ChevronDown size={14} />
            </div>
          </div>

          {/* Status Filter Dropdown */}
          <div className="hidden lg:block w-full">
            <select
              value={filter}
              onChange={(e) => setFilter(e.target.value)}
              className={`w-full h-10 px-3.5 bg-surface-1 border rounded-lg text-sm focus:outline-none focus:ring-2 focus:ring-brand/40 focus:border-brand/60 transition-colors cursor-pointer appearance-none ${
                filter !== 'all' ? 'border-brand/50 text-brand bg-brand/5 font-medium' : 'border-border text-foreground'
              }`}
            >
              {filterOptions.map((opt) => (
                <option key={opt.value} value={opt.value}>
                  {opt.label}
                </option>
              ))}
            </select>
          </div>
        </div>

        {/* Status Filter Pills Bar */}
        <div className="flex items-center gap-2 overflow-x-auto pb-1 scrollbar-hide pt-1">
          <span className="text-xs text-muted-foreground font-medium mr-1 hidden sm:inline">Status:</span>
          {filterOptions.map((opt) => (
            <button
              key={opt.value}
              onClick={() => setFilter(opt.value)}
              className={`px-3 py-1.5 rounded-lg text-xs font-medium whitespace-nowrap transition-colors cursor-pointer ${
                filter === opt.value
                  ? 'bg-foreground text-background font-semibold'
                  : 'bg-surface-1 border border-border text-muted-foreground hover:text-foreground hover:bg-surface-3'
              }`}
            >
              {opt.label}
            </button>
          ))}
        </div>
      </div>

      {/* Date Range Filter Panel — sits with the filters it applies to */}
      {showDateFilter && (
        <div className="mb-6">
          <DateRangeFilter
            fromDate={fromDate} toDate={toDate}
            fromTime={fromTime} toTime={toTime}
            useTime={useTime}
            onFromDate={setFromDate} onToDate={setToDate}
            onFromTime={setFromTime} onToTime={setToTime}
            onToggleTime={() => setUseTime(u => !u)}
            onClear={clearDateFilter}
          />
        </div>
      )}

      {!initiationEnabled && (
        <div className="mb-6 rounded-lg border border-border bg-surface-1 p-4 text-sm text-muted-foreground">
          {initiationState.message || 'New review initiation is paused. Existing reviews and details remain available.'}
        </div>
      )}

      {/* A failed refresh keeps the rows already on screen and says so, instead
          of replacing them with an empty list. */}
      {listState.state === 'ready' && listState.stale && (
        <ErrorBanner
          message={`Could not refresh reviews. Showing the last loaded list. ${failureMessage}`}
          action={
            <button
              type="button"
              onClick={() => void refetch()}
              className="cursor-pointer rounded-lg border border-error/30 px-3 py-1.5 text-xs font-medium text-error transition-colors hover:bg-error/10"
            >
              Retry
            </button>
          }
        />
      )}

      {listState.state === 'loading' ? (
        <SkeletonList count={5} />
      ) : listState.state === 'error' ? (
        <ErrorState
          title={authFailure ? 'Your session has expired' : 'Failed to load reviews'}
          message={
            authFailure
              ? 'Sign in again to continue. Nothing on this page was changed.'
              : failureMessage
          }
          onRetry={authFailure ? undefined : () => void refetch()}
        />
      ) : listState.state === 'empty' ? (
        <EmptyState
          icon={<GitBranchIcon size={32} />}
          title={hasActiveFilters ? 'No matching reviews' : 'No reviews found'}
          description={
            hasActiveFilters
              ? 'Try adjusting or resetting your repo, PR, status, or date range filters.'
              : 'Pull request reviews will appear here once your repositories are active.'
          }
        />
      ) : (
        <div className="space-y-2.5">
          {filteredReviews.map((review) => (
            <div key={review.id} className="flex items-center gap-2">
              <div className="flex-1 min-w-0">
                <ReviewItem review={review} queuePosition={queuePositionMap.get(review.id)} />
              </div>
              <div className="flex shrink-0 flex-col items-end gap-1">
                <ReviewActions review={review} onAction={handleLifecycleAction} isActioning={actioningReview?.id === review.id} actioningAction={actioningReview?.action ?? null} variant="compact" />
                <PRStateIndicator state={review.github_pr_state} />
              </div>
            </div>
          ))}
          <p className="text-center text-xs text-muted-foreground pt-2">
            {filteredReviews.length} review{filteredReviews.length !== 1 ? 's' : ''} shown
            {selectedRepo !== 'all' ? ` for ${selectedRepo}` : ''}
            {selectedPR !== 'all' ? ` (PR #${selectedPR})` : ''}
            {hasDateFilter ? ' in selected date range' : ''}
          </p>
        </div>
      )}
    </div>
  );
}
