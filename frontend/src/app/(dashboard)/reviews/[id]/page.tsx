'use client';

import React, { use } from 'react';
import dynamic from 'next/dynamic';
import { api, Review } from '@/lib/api';
import { isAxiosError } from 'axios';
import Link from 'next/link';
import ReactMarkdown, { type Components } from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { TriangleAlertIcon, ChevronRightIcon } from '@animateicons/react/lucide';
import { LoaderIcon } from '@/components/ui/loader-icon';
import { StatusBadge } from '@/components/shared/status-badge';
import { formatDateTimeWithRelative, timeAgo, formatDateTime } from '@/components/shared/time-ago';
import { SkeletonText } from '@/components/shared/skeleton';
import { ProviderIcon } from '@/components/ui/provider-icon';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { LockIcon, History, BarChart3, Hourglass } from 'lucide-react';
import { motion } from 'framer-motion';
import { useState } from 'react';
import { ReviewActions } from '@/components/shared/review-actions';
import { ReviewWorkspace } from '@/components/shared/review-workspace';
import { useReviewStream, reviewStreamUrl } from '@/lib/events';
import { modelSelectionView } from '@/lib/review-model-selection';
import { reviewExecutionCount, reviewHistoryCountLabel } from '@/lib/review-history';
import { useAuthStore } from '@/store/useAuthStore';
import { useToast } from '@/components/ui/toaster';
import { apiErrorMessage, lifecycleFailureLog } from '@/lib/api-error';

// Code blocks in AI reviews always render in the light CodeView (white,
// GitHub-style) regardless of the portal theme. Loaded on demand so the
// Monaco bundle stays out of the initial page load.
const CodeView = dynamic(
  () => import('@/components/shared/code-view').then((m) => m.CodeView),
  {
    ssr: false,
    loading: () => (
      <div className="rounded-xl border border-border bg-surface-1 p-4 font-mono text-xs text-muted-foreground">
        Loading code viewer…
      </div>
    ),
  },
);

function codeBlockText(children: React.ReactNode): string {
  return React.Children.toArray(children)
    .map((child) =>
      typeof child === 'string'
        ? child
        : codeBlockText(
            (child as React.ReactElement<{ children?: React.ReactNode }>).props
              ?.children,
          ),
    )
    .join('');
}

// Markdown renderers: fenced code blocks use the always-light CodeView;
// inline code keeps the existing portal chip styling. `pre` renders as a
// fragment because CodeView provides its own container.
const markdownComponents: Components = {
  pre: ({ children }) => <>{children}</>,
  code: ({ className, children }) => {
    const match = /language-([\w+-]+)/.exec(className ?? '');
    const text = codeBlockText(children).replace(/\n$/, '');
    if (!match && !text.includes('\n')) {
      return (
        <code className="text-brand bg-brand/10 px-1.5 py-0.5 rounded text-sm before:content-none after:content-none">
          {children}
        </code>
      );
    }
    return <CodeView code={text} language={match?.[1]} />;
  },
};

function requestErrorMessage(error: unknown): string {
  return apiErrorMessage(error);
}

type TimelineEntry = {
  id: string;
  stage: string;
  status: string;
  started_at: string | null;
  completed_at: string | null;
  duration_ms: number | null;
  message: string | null;
  metrics: Record<string, unknown>;
};

export default function ReviewDetailPage({ params }: { params: Promise<{ id: string }> }) {
  const queryClient = useQueryClient();
  const { toast } = useToast();
  const isLocalMode = useAuthStore((state) => state.isLocalMode);
  const { id } = use(params);
  const [showHistory, setShowHistory] = useState(false);
  const [showTimeline, setShowTimeline] = useState(false);
  const [actioningReview, setActioningReview] = useState<string | null>(null);

  const { data: review, isLoading: loading, error, refetch } = useQuery({
    queryKey: ['review', id],
    queryFn: () => api.getReview(id),
    refetchInterval: (query) => {
      const data = query.state.data as Review | undefined;
      const terminal = ['completed', 'failed', 'cancelled', 'stopped', 'timed_out'];
      // Keep polling while a sibling review for this PR is active, so the
      // lifecycle buttons reflect the active-review lock as it changes.
      return (data && terminal.includes(data.status) && !data.pr_has_active_review) ? false : 30000;
    },
    retry: false,
  });

  // Real-time: refresh the moment this review or its PR changes state;
  // the 30s polling interval above is the fallback when SSE drops.
  useReviewStream(reviewStreamUrl(id), (event) => {
    if (event.type === 'review.updated' || event.type === 'pr.state') {
      queryClient.invalidateQueries({ queryKey: ['review', id] });
      // A new execution appends a row to this review's execution history, so
      // the collapsed history count is recomputed with it.
      queryClient.invalidateQueries({ queryKey: ['review-history', id] });
    }
  });

  // Review history. The query always runs (not only while the section is
  // expanded) because the collapsed header shows the execution count from it.
  // The response is cached under one key, so expanding the section reuses the
  // same payload and the count cannot drift from the listed executions.
  const { data: historyData } = useQuery({
    queryKey: ['review-history', id],
    queryFn: () => api.getReviewHistory(id),
  });

  // Fetch review timeline
  const { data: timelineData } = useQuery({
    queryKey: ['review-timeline', id],
    queryFn: () => api.getReviewTimeline(id),
    enabled: showTimeline,
  });

  // Lifecycle mutations — the same review row is reused, so refresh it in place
  const rerunMutation = useMutation({
    mutationFn: () => api.rerunReview(id),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['reviews'] });
      // A rerun appends an execution to this review, so the history count
      // (and the expanded execution list) must pick it up.
      queryClient.invalidateQueries({ queryKey: ['review-history', id] });
      refetch();
    },
    onError: (err: unknown) => {
      toast({ title: 'Rerun failed', description: apiErrorMessage(err, 'The rerun was not queued. Please try again.'), type: 'error' });
    },
  });

  const retryMutation = useMutation({
    mutationFn: () => api.retryReview(id),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['reviews'] });
      queryClient.invalidateQueries({ queryKey: ['review-history', id] });
      refetch();
    },
    onError: (err: unknown) => {
      toast({ title: 'Retry failed', description: apiErrorMessage(err, 'The retry was not queued. Please try again.'), type: 'error' });
    },
  });

  const restartMutation = useMutation({
    mutationFn: () => api.restartReview(id),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['reviews'] });
      queryClient.invalidateQueries({ queryKey: ['review-history', id] });
      refetch();
    },
    onError: (err: unknown) => {
      toast({ title: 'Restart failed', description: apiErrorMessage(err, 'The restart was not queued. Please try again.'), type: 'error' });
    },
  });

  const cancelMutation = useMutation({
    mutationFn: () => api.cancelReview(id),
    onSuccess: () => refetch(),
    onError: (err: unknown) => {
      toast({ title: 'Cancel failed', description: apiErrorMessage(err, 'The review could not be cancelled.'), type: 'error' });
    },
  });

  const handleLifecycleAction = async (action: string) => {
    // Mirror the backend's per-PR active-review lock: a terminal review cannot
    // rerun/retry/restart while another review for the same PR is active.
    if (review?.pr_has_active_review && action !== 'cancel') return;
    setActioningReview(action);
    try {
      switch (action) {
        case 'rerun': await rerunMutation.mutateAsync(); break;
        case 'retry': await retryMutation.mutateAsync(); break;
        case 'restart': await restartMutation.mutateAsync(); break;
        case 'cancel': await cancelMutation.mutateAsync(); break;
      }
    } catch (error) {
      // Each mutation's onError already reports the failure; this prevents
      // the async click handler from producing an unhandled rejection. Log
      // the normalized projection — the raw axios error serializes as `{}`
      // and may carry request headers.
      console.error('[review] lifecycle action failed', lifecycleFailureLog(action, error));
    } finally {
      setActioningReview(null);
    }
  };

  if (loading) {
    return (
      <div className="w-full max-w-[1200px] mx-auto p-4 md:p-6 lg:p-8">
        <div className="h-6 w-48 bg-surface-1 rounded-lg animate-pulse mb-6" />
        <div className="h-28 bg-surface-1 border border-border rounded-xl animate-pulse mb-6" />
        <SkeletonText lines={8} />
      </div>
    );
  }

  if (error) {
    const is404 = isAxiosError(error) && error.response?.status === 404;
    
    if (is404) {
      return (
        <div className="w-full max-w-[1200px] mx-auto p-4 md:p-6 lg:p-8 text-center">
          <p className="text-muted-foreground text-lg">Review not found.</p>
          <Link
            href={isLocalMode ? '/local-repositories' : '/reviews'}
            className="text-brand hover:underline mt-2 block"
          >
            {isLocalMode ? 'Back to Local Repositories' : 'Back to Reviews'}
          </Link>
        </div>
      );
    }
    
    return (
      <div className="w-full max-w-[1200px] mx-auto p-4 md:p-6 lg:p-8 text-center">
        <div className="p-4 bg-error/10 border border-error/30 rounded-xl max-w-md mx-auto">
          <TriangleAlertIcon size={32} className="text-error mx-auto mb-3" />
          <h2 className="text-lg font-bold text-foreground">Failed to load review</h2>
          <p className="text-muted-foreground text-sm mt-1 mb-4">{requestErrorMessage(error)}</p>
          <button onClick={() => refetch()} className="px-4 py-2 bg-brand-solid hover:bg-brand-solid-hover text-brand-foreground rounded-lg text-sm font-semibold transition-colors">
            Retry
          </button>
        </div>
      </div>
    );
  }

  if (!review) return null;

  const pr = review.pull_request;
  // A Local Review has no pull request: it reviewed the developer's checkout.
  const isLocal = review.source === 'local';
  const local = review.local_changes;
  const originLabel = isLocal ? 'Local changes' : `#${pr?.pr_number}`;
  // From a local review, "Reviews" means this repository's local history:
  // the global /reviews list is a GitHub surface the local guard refuses.
  const reviewsHref =
    isLocal && review.repository?.id
      ? `/local-repositories/${review.repository.id}/reviews`
      : '/reviews';
  const selection = modelSelectionView(review.current_execution ?? review);
  const kllmReadiness = (review.current_execution ?? review).kllm_readiness;
  const completedSelection = review.last_completed_execution
    ? modelSelectionView(review.last_completed_execution)
    : null;
  const summarySelection =
    review.status === 'completed' ? selection : (completedSelection ?? selection);
  const reviewProvider = (selection.providerSlug || 'ai').toLowerCase();
  const summaryProviderLower = (
    summarySelection.providerSlug || 'ai'
  ).toLowerCase();

  const providerMeta: Record<string, { label: string; gradient: string }> = {
    gemini: { label: 'Gemini AI Review', gradient: 'from-blue-500 to-brand' },
    openai: { label: 'OpenAI Review', gradient: 'from-green-500 to-teal-500' },
    anthropic: { label: 'Claude AI Review', gradient: 'from-orange-500 to-amber-500' },
    grok: { label: 'Grok AI Review', gradient: 'from-gray-600 to-gray-800' },
    groq: { label: 'Groq Review', gradient: 'from-pink-500 to-red-500' },
    deepseek: { label: 'DeepSeek Review', gradient: 'from-sky-500 to-blue-600' },
    ollama_cloud: { label: 'Ollama Cloud Review', gradient: 'from-gray-400 to-gray-600' },
  };
  const meta = providerMeta[reviewProvider] ?? {
    label: `${selection.providerLabel} Review`,
    gradient: 'from-brand to-brand/80',
  };
  const summaryMeta = providerMeta[summaryProviderLower] ?? {
    label: `${summarySelection.providerLabel} Review`,
    gradient: 'from-brand to-brand/80',
  };
  const repo = review.repository;
  const duration =
    review.started_at && review.completed_at
      ? Math.round((new Date(review.completed_at).getTime() - new Date(review.started_at).getTime()) / 1000)
      : null;
  const hasVerifiedFindings = review.stats.verified_findings !== undefined;
  const verifiedFindings = Number(review.stats.verified_findings ?? 0);
  const rejectedFindings = Number(review.stats.rejected_findings ?? 0);
  const verificationIncomplete =
    review.stats.verification_parse_ok === false ||
    review.stats.llm_truncated === true ||
    Boolean(review.stats.verification_error);
  const publishFailed = review.stats.publish_ok === false;

  /* ─── PR State indicator ─── */
  const prState = review.github_pr_state;
  const prStateIndicator = prState && prState !== 'unknown' ? (
    <span className="inline-flex items-center gap-1 px-2 py-1 rounded-md text-[11px] font-semibold bg-muted text-muted-foreground border border-border">
      <LockIcon size={10} />
      PR {prState === 'open' ? 'Open' : prState === 'closed' ? 'Closed' : prState === 'merged' ? 'Merged' : prState}
    </span>
  ) : null;

  return (
    <div className="w-full max-w-[1200px] mx-auto p-4 md:p-6 lg:p-8">
      {/* Breadcrumb */}
      <nav className="flex items-center gap-1.5 text-sm text-muted-foreground mb-8" aria-label="Breadcrumb">
        {isLocal ? (
          <Link href="/local-repositories" className="hover:text-foreground transition-colors">Local Repositories</Link>
        ) : (
          <Link href="/dashboard" className="hover:text-foreground transition-colors">Dashboard</Link>
        )}
        <ChevronRightIcon size={12} className="text-border" />
        <Link href={reviewsHref} className="hover:text-foreground transition-colors">Reviews</Link>
        <ChevronRightIcon size={12} className="text-border" />
        <span className="text-foreground font-mono">{originLabel}</span>
      </nav>

      {/* PR Header */}
      <div className="rounded-xl border border-border bg-surface-1 p-5 mb-5">
        <div className="flex items-start justify-between gap-4 flex-wrap">
          <div className="flex-1 min-w-0">
            <div className="flex items-center gap-2.5 mb-2 flex-wrap">
              <StatusBadge status={review.status} size="md" />
              <span className="text-xs text-muted-foreground">{formatDateTimeWithRelative(review.created_at)}</span>
            </div>
            <h1 className="text-xl md:text-2xl font-heading font-bold text-foreground leading-snug">
              {pr?.title ?? (isLocal ? 'Local changes' : 'Pull Request')}
            </h1>
            <p className="text-brand/80 text-sm mt-1 font-medium">{repo?.full_name}</p>
            <div className="flex items-center gap-2 mt-2 flex-wrap">
              {isLocal && (
                <span className="inline-flex items-center gap-1 rounded-md border border-border bg-muted px-2 py-1 text-[11px] font-semibold text-muted-foreground">
                  Local Review · not published to GitHub
                </span>
              )}
              {prStateIndicator}
            </div>
          </div>
        </div>

        {/* Meta grid */}
        <div className="grid grid-cols-2 sm:grid-cols-4 gap-4 mt-5 pt-4 border-t border-border">
          <div>
            <div className="text-[11px] text-muted-foreground font-medium mb-0.5">{isLocal ? 'Source' : 'PR number'}</div>
            <div className="text-sm font-semibold text-foreground">{isLocal ? 'Local checkout' : '#' + pr?.pr_number}</div>
          </div>
          <div>
            <div className="text-[11px] text-muted-foreground font-medium mb-0.5">{isLocal ? 'Change set' : 'Author'}</div>
            <div className="text-sm font-semibold text-foreground">{isLocal ? (local ? local.changed_files + ' files · ' + (local.truncated ? 'truncated' : 'complete') : 'Working tree') : '@' + pr?.author}</div>
          </div>
          <div>
            <div className="text-[11px] text-muted-foreground font-medium mb-0.5">Branch</div>
            <div className="text-sm font-semibold text-foreground truncate font-mono text-xs">
              {isLocal && local ? local.base_ref + ' → ' + local.head_ref : pr?.head_branch + ' → ' + pr?.base_branch}
            </div>
          </div>
          <div>
            <div className="text-[11px] text-muted-foreground font-medium mb-0.5">Changes</div>
            <div className="text-sm font-semibold">
              <span className="text-success">+{isLocal ? (local?.additions ?? 0) : pr?.additions}</span>
              {' '}
              <span className="text-error">-{isLocal ? (local?.deletions ?? 0) : pr?.deletions}</span>
              <span className="text-muted-foreground text-xs"> ({isLocal ? (local?.changed_files ?? 0) : pr?.changed_files} files)</span>
            </div>
          </div>
          {duration !== null && (
            <div>
              <div className="text-[11px] text-muted-foreground font-medium mb-0.5">Review time</div>
              <div className="text-sm font-mono font-semibold text-foreground">{duration}s</div>
            </div>
          )}
          {hasVerifiedFindings && (
            <div>
              <div className="text-[11px] text-brand font-bold mb-0.5 flex items-center gap-1">
                <TriangleAlertIcon size={10} className="text-brand" /> Machine verified
              </div>
              <div className="text-sm font-semibold">
                <span className="text-success font-mono">{verifiedFindings} verified</span>
                {' '}
                <span className="text-muted-foreground text-xs">/ {verifiedFindings + rejectedFindings} total</span>
              </div>
            </div>
          )}
        </div>
      </div>

      <ReviewActions review={review} onAction={(_, action) => handleLifecycleAction(action)} isActioning={actioningReview !== null} actioningAction={actioningReview} />

      {/* Model selection is the resolved snapshot for this execution; actual
          execution is what the provider recorded. They are deliberately
          separate so a queued/cancelled run never shows a fabricated model. */}
      <div className="grid gap-4 md:grid-cols-2 mb-5">
        <div className="rounded-xl border border-border bg-surface-1 p-4">
          <p className="text-[11px] text-muted-foreground font-medium mb-2">
            Model selection
          </p>
          <div className="text-xs text-muted-foreground flex flex-wrap gap-x-4 gap-y-1">
            <span>Repository mapping: <span className="text-foreground/80">{selection.mappingLabel}</span></span>
            <span>Source: <span className="text-foreground/80">{selection.sourceLabel}</span></span>
          </div>
          <div className="mt-3 flex items-center gap-2 min-w-0">
            <ProviderIcon slug={selection.providerSlug ?? undefined} size={18} />
            {selection.hasSelection ? (
              <span className="text-sm font-semibold text-foreground truncate">
                {selection.providerLabel} &middot; {selection.model}
              </span>
            ) : (
              <span className="text-sm font-semibold text-warning">No model resolved</span>
            )}
            {kllmReadiness?.state === 'loading_model' &&
              kllmReadiness.reason_code !== 'manual_unload' && (
                <span className="inline-flex shrink-0 items-center rounded-full border border-warning/30 bg-warning/10 px-2 py-0.5 text-[11px] font-medium text-warning">
                  Loading model
                </span>
              )}
            {kllmReadiness?.reason_code === 'manual_unload' && (
              <span className="inline-flex shrink-0 items-center rounded-full border border-error/30 bg-error/10 px-2 py-0.5 text-[11px] font-medium text-error">
                Auto-load blocked by admin
              </span>
            )}
            {kllmReadiness?.reason_code === 'load_timeout' && (
              <span className="inline-flex shrink-0 items-center rounded-full border border-error/30 bg-error/10 px-2 py-0.5 text-[11px] font-medium text-error">
                Model load timed out
              </span>
            )}
          </div>
        </div>
        <div className="rounded-xl border border-border bg-surface-1 p-4">
          <p className="text-[11px] text-muted-foreground font-medium mb-2">
            Actual execution
          </p>
          <div className="text-xs text-muted-foreground">
            Status: <span className="text-foreground/80">{review.execution_status ?? review.status}</span>
          </div>
          <div className="mt-3 flex items-center gap-2 min-w-0">
            {selection.executed && (
              <ProviderIcon slug={selection.actualProvider ?? undefined} size={18} />
            )}
            <span className={`text-sm font-semibold truncate ${selection.executed || selection.isExecuting ? 'text-foreground' : 'text-muted-foreground'}`}>
              {selection.actualLabel}
            </span>
            {selection.fallbackUsed && (
              <span className="ml-2 inline-flex items-center rounded-full border border-warning/30 bg-warning/10 px-2 py-0.5 text-[11px] font-medium text-warning">
                Fallback used
              </span>
            )}
          </div>
        </div>
      </div>

      {/* Review Status States */}
      {(review.status === 'running' || review.status === 'pending') && (
        <div className={`rounded-xl border ${review.status === 'running' ? 'border-info/20 bg-info/5' : 'border-warning/25 bg-warning/5'} p-6 md:p-8 mb-5 text-center relative overflow-hidden`}>
          {review.status === 'pending' && (
            <div className="absolute top-0 left-0 right-0 h-[2px] bg-warning/10 overflow-hidden">
              <motion.div
                className="h-full w-1/3 bg-gradient-to-r from-transparent via-amber-400 to-transparent"
                animate={{ x: ['-100%', '400%'] }}
                transition={{ duration: 2.8, repeat: Infinity, ease: 'linear' }}
              />
            </div>
          )}
          <button 
            onClick={() => cancelMutation.mutate()} 
            disabled={cancelMutation.isPending}
            className="absolute top-4 right-4 px-3 py-1.5 bg-error/10 hover:bg-error/20 text-error border border-error/30 rounded-lg text-xs font-semibold transition-colors disabled:opacity-50"
          >
            {cancelMutation.isPending ? 'Stopping...' : 'Stop Review'}
          </button>
          
          <div className="flex justify-center items-center gap-3 mb-4">
            {review.status === 'running' ? (
              <div className="w-10 h-10 relative">
                <div className="w-10 h-10 rounded-full border-2 border-info/20" />
                <div className="absolute inset-0 flex items-center justify-center text-info">
                  <LoaderIcon size={20} className="text-info" animate />
                </div>
              </div>
            ) : (
              <motion.div
                className="w-10 h-10 flex items-center justify-center text-warning"
                animate={{ opacity: [0.55, 1, 0.55], scale: [0.92, 1, 0.92] }}
                transition={{ duration: 2, repeat: Infinity, ease: 'easeInOut' }}
              >
                <Hourglass size={26} strokeWidth={1.75} />
              </motion.div>
            )}
          </div>
          
          <div className="flex flex-col items-center gap-1.5">
            <div className="flex items-center gap-2">
              <span className="text-[11px] font-mono text-muted-foreground bg-surface-2 px-2 py-0.5 rounded-md border border-border">
                Execution #{review.current_execution?.execution_number || '?'}
              </span>
              <span className={`text-[11px] font-semibold flex items-center gap-1 capitalize ${review.status === 'running' ? 'text-info' : 'text-warning'}`}>
                <div className={`w-1.5 h-1.5 rounded-full ${review.status === 'running' ? 'bg-info animate-pulse' : 'bg-warning'}`} />
                {review.status.replace(/_/g, ' ')}
              </span>
            </div>
            <p className="text-foreground font-bold text-lg mt-1 flex items-center gap-2">
              <ProviderIcon slug={selection.providerSlug ?? undefined} size={16} />
              {selection.hasSelection ? selection.providerLabel : 'AI'}
              <span className="text-muted-foreground font-normal text-sm ml-1">&middot; {selection.model || 'Model not resolved'}</span>
            </p>
            <p className="text-muted-foreground text-sm mt-2 max-w-lg mx-auto">
              {review.summary 
                ? "Currently generating a new review. Showing the previous completed review while execution continues." 
                : "AI is analyzing your code... This page will update automatically when the review is ready."}
            </p>
          </div>
        </div>
      )}

      {review.status === 'failed' && (
        <div className="rounded-xl border border-error/30 bg-surface-1 overflow-hidden">
          <div className="flex items-center gap-2.5 px-5 py-3 border-b border-border bg-error/5">
            <div className="w-6 h-6 rounded-md bg-error/15 flex items-center justify-center shrink-0 text-error">
              <TriangleAlertIcon size={12} className="text-error animate-pulse" />
            </div>
            <div>
              <span className="text-sm font-semibold text-error">AI Review Failed</span>
              {selection.hasSelection && (
                <span className="flex items-center text-xs text-muted-foreground ml-2 gap-1.5">
                  <ProviderIcon slug={selection.providerSlug ?? undefined} size={12} />
                  {selection.providerLabel} &middot; {selection.model}
                </span>
              )}
            </div>
          </div>
          <div className="p-5 md:p-6 space-y-4">
            <div>
              <h3 className="text-sm font-bold text-foreground mb-2">Error Details</h3>
              <div className="p-4 bg-surface-2 border border-border rounded-lg text-xs font-mono text-error/90 overflow-x-auto whitespace-pre-wrap leading-relaxed">
                {review.error_message || 'An unknown error occurred during execution.'}
              </div>
            </div>
            {review.stats && Object.keys(review.stats).length > 0 && (
              <div>
                <h3 className="text-sm font-bold text-foreground mb-2">Execution Metrics</h3>
                <div className="grid grid-cols-2 sm:grid-cols-3 gap-3 bg-surface-2/50 border border-border rounded-lg p-3 text-xs">
                  {Object.entries(review.stats).map(([key, val]) => (
                    <div key={key} className="flex flex-col">
                      <span className="text-muted-foreground text-[11px]">{key.replace(/_/g, ' ')}</span>
                      <span className="font-semibold text-foreground mt-0.5">{String(val)}</span>
                    </div>
                  ))}
                </div>
              </div>
            )}
          </div>
        </div>
      )}

      {(verificationIncomplete || publishFailed) && review.status === 'completed' && (
        <div role="status" className="mb-5 rounded-xl border border-warning/30 bg-warning/5 px-4 py-3 text-xs text-foreground">
          {verificationIncomplete && (
            <p>
              <span className="font-semibold">Review incomplete:</span>{' '}
              {String(review.stats.verification_error ?? '') ||
                (review.stats.llm_truncated ? 'Model output was truncated before verification completed.' : 'The model response could not be parsed into structured findings.')}{' '}
              No approval was issued and unverified findings were not published.
            </p>
          )}
          {publishFailed && (
            <p className="mt-1">
              <span className="font-semibold">GitHub publication failed:</span> the summary may be incomplete on the pull request. Use Rerun to retry publication.
            </p>
          )}
        </div>
      )}

      {/* AI Review Markdown Output */}
      {review.summary ? (
        <div className="rounded-xl border border-border bg-surface-1 overflow-hidden">
          <div className="flex items-center gap-2.5 px-5 py-3 border-b border-border">
            <div className="shrink-0 flex items-center justify-center">
              <ProviderIcon slug={summarySelection.providerSlug ?? undefined} size={24} />
            </div>
            <div>
              <span className="text-sm font-semibold text-foreground">{summaryMeta.label}</span>
              <span className="flex items-center text-xs text-muted-foreground ml-2 gap-1.5">
                {summarySelection.providerLabel} &middot; {summarySelection.model || 'Model not resolved'}
              </span>
            </div>
          </div>
          <div className="p-5 md:p-6 prose prose-invert prose-sm max-w-none
            prose-headings:text-foreground prose-headings:font-bold prose-headings:border-b prose-headings:border-border prose-headings:pb-2
            prose-h1:text-xl prose-h2:text-lg prose-h3:text-base
            prose-p:text-muted-foreground prose-p:leading-relaxed
            prose-strong:text-foreground
            prose-code:text-brand prose-code:bg-brand/10 prose-code:px-1.5 prose-code:py-0.5 prose-code:rounded prose-code:text-sm prose-code:before:content-none prose-code:after:content-none
            prose-ul:text-muted-foreground prose-ol:text-muted-foreground
            prose-li:marker:text-brand
            prose-blockquote:border-l-brand prose-blockquote:text-muted-foreground
            prose-a:text-brand prose-a:no-underline hover:prose-a:underline
            prose-table:text-sm prose-th:text-foreground prose-td:text-muted-foreground prose-th:border-border prose-td:border-border
          ">
            <ReactMarkdown remarkPlugins={[remarkGfm]} components={markdownComponents}>
              {review.summary}
            </ReactMarkdown>
          </div>
        </div>
      ) : review.status === 'completed' ? (
        <div className="rounded-xl border border-border bg-surface-1 overflow-hidden mb-5">
          <div className="flex items-center gap-2.5 px-5 py-3 border-b border-border">
            <div className="shrink-0 flex items-center justify-center">
              <ProviderIcon slug={reviewProvider} size={24} />
            </div>
            <div>
              <span className="text-sm font-semibold text-foreground">{meta.label}</span>
            </div>
          </div>
          <div className="p-6 text-center">
            <p className="text-sm text-muted-foreground">
              No review content was saved for this execution.
            </p>
            {repo?.full_name && pr?.pr_number && (
              <a
                href={`https://github.com/${repo.full_name}/pull/${pr.pr_number}`}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-block mt-2 text-xs text-brand hover:underline"
              >
                View the review on GitHub (pull request #{pr.pr_number})
              </a>
            )}
          </div>
        </div>
      ) : null}

      <ReviewWorkspace reviewId={id} />

      {/* Review History Toggle */}
      <div className="mt-6">
        <button
          onClick={() => setShowHistory(!showHistory)}
          className="flex items-center gap-2 px-4 py-2.5 rounded-xl border border-border bg-surface-1 hover:bg-surface-3 text-foreground text-sm font-medium transition-colors cursor-pointer"
        >
          <History size={16} />
          {isLocal ? 'Review History for these local changes' : 'Review History for PR #' + pr?.pr_number}
          <span className="text-xs text-muted-foreground ml-2" aria-live="polite">
            {historyData ? reviewHistoryCountLabel(reviewExecutionCount(historyData)) : '…'}
          </span>
        </button>

        {showHistory && historyData && (
          <div className="mt-3 rounded-xl border border-border bg-surface-1 overflow-hidden">
            <div className="px-4 py-2 border-b border-border">
              <span className="text-xs text-muted-foreground">
                {isLocal
                  ? 'Complete review history for this local change set'
                  : 'Complete review history for this pull request'}
              </span>
            </div>
            <div className="divide-y divide-border">
              {historyData.history.map((h: Review) => (
                <Link
                  key={h.id}
                  href={`/reviews/${h.id}`}
                  className="flex items-center gap-3 px-4 py-3 hover:bg-foreground/[0.04] transition-colors"
                >
                  <StatusBadge status={h.status} size="sm" />
                  <div className="flex-1 min-w-0">
                    <span className="block text-xs font-mono text-muted-foreground truncate">
                      {h.source === 'local'
                        ? 'Local · ' + (h.pull_request?.title ?? 'Local changes')
                        : 'PR #' + h.pull_request?.pr_number + ' · ' + h.pull_request?.title}
                    </span>
                  </div>
                  <span className="text-xs text-muted-foreground text-right leading-tight shrink-0">
                    <span className="block whitespace-nowrap">{timeAgo(h.created_at)}</span>
                    <span className="block whitespace-nowrap">{formatDateTime(h.created_at)}</span>
                  </span>
                </Link>
              ))}
            </div>

            {historyData.executions && historyData.executions.length > 0 && (
              <>
                <div className="px-4 py-2 border-b border-border bg-surface-2/50">
                  <span className="text-xs text-muted-foreground">Executions for this review ({historyData.executions.length})</span>
                </div>
                <div className="divide-y divide-border">
                  {historyData.executions.map((e) => (
                    <div
                      key={e.id}
                      className="flex flex-col gap-2 px-4 py-2.5 sm:grid sm:grid-cols-[3rem_5.5rem_5.75rem_minmax(0,1fr)_3rem_9rem] sm:items-center sm:gap-3"
                    >
                      {/* Mobile line 1: execution # + trigger + status.
                          At sm+ this wrapper vanishes (contents) and its children
                          become grid columns 1-3. */}
                      <div className="flex items-center justify-between gap-3 sm:contents">
                        <div className="flex items-center gap-3 min-w-0 sm:contents">
                          <span className="text-[11px] font-mono text-muted-foreground shrink-0">#{e.execution_number}</span>
                          <span className="text-xs text-muted-foreground shrink-0">{e.trigger}</span>
                        </div>
                        <span className={`px-2 py-0.5 rounded-full text-xs font-semibold whitespace-nowrap justify-self-start ${
                          e.status === 'completed' ? 'bg-success/10 text-success' :
                          e.status === 'failed' ? 'bg-error/10 text-error' :
                          e.status === 'cancelled' ? 'bg-muted/10 text-muted-foreground' :
                          e.status === 'running' ? 'bg-info/10 text-info' :
                          'bg-warning/10 text-warning'
                        }`}>
                          {e.status}
                        </span>
                      </div>
                      {/* Provider/model cell: own line on mobile, grid column 4 at sm+.
                          Icon is shrink-proof; only the model name truncates. */}
                      {(e.model || e.provider) ? (
                        <div className="flex items-center gap-1.5 px-2 py-1 rounded-md bg-muted border border-border text-xs font-semibold text-foreground/80 w-max max-w-full min-w-0 sm:justify-self-start" title={e.model || undefined}>
                          {e.provider && <ProviderIcon slug={e.provider} size={14} className="shrink-0" />}
                          {e.provider && <span className="shrink-0">{e.provider}</span>}
                          <span className="truncate min-w-0">{e.model}</span>
                        </div>
                      ) : (
                        <span className="text-xs text-muted-foreground">—</span>
                      )}
                      {/* Mobile line 3: duration + timestamp.
                          At sm+ this wrapper vanishes (contents) and its children
                          become grid columns 5-6. */}
                      <div className="flex items-center justify-between gap-3 sm:contents">
                        <span className="text-xs text-muted-foreground text-right justify-self-end">
                          {e.duration_ms !== null ? `${Math.round(e.duration_ms / 1000)}s` : '—'}
                        </span>
                        <span className="text-xs text-muted-foreground text-right leading-tight justify-self-end">
                          <span className="block whitespace-nowrap">{timeAgo(e.started_at)}</span>
                          <span className="block whitespace-nowrap">{formatDateTime(e.started_at)}</span>
                        </span>
                      </div>
                    </div>
                  ))}
                </div>
              </>
            )}
          </div>
        )}
      </div>

      {/* Review Timeline Toggle */}
      <div className="mt-4">
        <button
          onClick={() => setShowTimeline(!showTimeline)}
          className="flex items-center gap-2 px-4 py-2.5 rounded-xl border border-border bg-surface-1 hover:bg-surface-3 text-foreground text-sm font-medium transition-colors cursor-pointer"
        >
          <BarChart3 size={16} />
          Execution Timeline
        </button>

        {showTimeline && timelineData && (
          <div className="mt-3 rounded-xl border border-border bg-surface-1 overflow-hidden">
            <div className="px-4 py-2 border-b border-border">
              <span className="text-xs text-muted-foreground">Pipeline stages for this review</span>
            </div>
            <div className="p-4 space-y-2">
              {timelineData.timeline.map((entry: TimelineEntry) => (
                <div key={entry.id} className="flex items-center gap-3 text-xs">
                  <div className={`w-2 h-2 rounded-full shrink-0 ${
                    entry.status === 'completed' ? 'bg-success' :
                    entry.status === 'failed' ? 'bg-error' :
                    entry.status === 'running' ? 'bg-info animate-pulse' :
                    entry.status === 'skipped' ? 'bg-muted-foreground' :
                    'bg-muted-foreground/50'
                  }`} />
                  <span className="text-foreground font-medium w-48 truncate">{entry.stage}</span>
                  <span className={`px-2 py-0.5 rounded-full text-xs font-semibold ${
                    entry.status === 'completed' ? 'bg-success/10 text-success' :
                    entry.status === 'failed' ? 'bg-error/10 text-error' :
                    entry.status === 'running' ? 'bg-info/10 text-info' :
                    'bg-muted/10 text-muted-foreground'
                  }`}>
                    {entry.status}
                  </span>
                  {entry.duration_ms && (
                    <span className="text-muted-foreground ml-auto">{Math.round(entry.duration_ms / 1000)}s</span>
                  )}
                </div>
              ))}
              {timelineData.timeline.length === 0 && (
                <p className="text-xs text-muted-foreground text-center py-4">No timeline data available yet.</p>
              )}
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
