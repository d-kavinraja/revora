'use client';

import { useMemo, useState } from 'react';
import { useRouter } from 'next/navigation';
import { useMutation, useQuery } from '@tanstack/react-query';
import { isAxiosError } from 'axios';
import { GitBranch, Play, TriangleAlert } from 'lucide-react';
import { Modal } from '@/components/shared/modal';
import { LoaderIcon } from '@/components/ui/loader-icon';
import { useToast } from '@/components/ui/toaster';
import { api, type Branch, type LocalChangePreview } from '@/lib/api';
import { control } from '@/lib/control-styles';

const BASE_CANDIDATES = ['main', 'master', 'develop'];

function describeError(error: unknown): string {
  if (isAxiosError(error)) {
    const detail = error.response?.data?.detail;
    if (typeof detail === 'string') return detail;
    if (detail && typeof detail === 'object' && 'message' in detail) {
      return String((detail as { message?: unknown }).message ?? 'Request failed.');
    }
  }
  if (error instanceof Error && error.message) return error.message;
  return 'An unexpected error occurred.';
}

interface LocalReviewDialogProps {
  open: boolean;
  onClose: () => void;
  repositoryId: string;
  repositoryName: string;
  branches: Branch[];
  currentBranch: string | null;
  /**
   * Called with the new review id after a successful start. When omitted the
   * dialog opens the review detail page (its historical behaviour). The
   * repository Reviews page passes this so the new queued review appears in
   * the history list without leaving the page.
   */
  onStarted?: (reviewId: string) => void;
}

/**
 * Start a Local Review: pick the base branch, inspect the exact change set the
 * Review Engine would read, then run it. Findings appear in Reviews.
 */
export function LocalReviewDialog({
  open,
  onClose,
  repositoryId,
  repositoryName,
  branches,
  currentBranch,
  onStarted,
}: LocalReviewDialogProps) {
  const router = useRouter();
  const { toast } = useToast();

  const branchNames = useMemo(() => branches.map((branch) => branch.name), [branches]);
  const suggestedBase = useMemo(
    () =>
      BASE_CANDIDATES.find((name) =>
        branchNames.some((candidate) => candidate === name),
      ) ??
      branchNames.find((name) => name !== currentBranch) ??
      currentBranch ??
      'main',
    [branchNames, currentBranch],
  );

  const [baseRef, setBaseRef] = useState(suggestedBase);
  const [submittedError, setSubmittedError] = useState<string | null>(null);

  // Reset the form each time the dialog opens. Adjusting state during render
  // (rather than in an effect) applies the reset before anything paints.
  const [prevOpen, setPrevOpen] = useState(open);
  if (open !== prevOpen) {
    setPrevOpen(open);
    if (open) {
      setBaseRef(suggestedBase);
      setSubmittedError(null);
    }
  }

  const preview = useQuery({
    queryKey: ['local-review-preview', repositoryId, baseRef],
    queryFn: () => api.previewLocalChanges(repositoryId, baseRef),
    enabled: open && Boolean(baseRef),
    retry: false,
    staleTime: 5_000,
  });

  const start = useMutation({
    mutationFn: () => api.startLocalReview(repositoryId, { base_ref: baseRef }),
    onSuccess: (result) => {
      toast({
        type: 'success',
        title: 'Review queued',
        description: 'Local changes are being reviewed. Findings appear inside the review.',
      });
      if (onStarted) {
        onStarted(result.review_id);
      } else {
        router.push('/reviews/' + result.review_id);
      }
    },
    onError: (error) => setSubmittedError(describeError(error)),
  });

  const changes: LocalChangePreview | undefined = preview.data;
  const files = changes?.files ?? [];

  const footer = (
    <div className="flex flex-wrap items-center justify-end gap-2">
      <button type="button" onClick={onClose} className={control('ghost', 'sm')}>
        Cancel
      </button>
      <button
        type="button"
        onClick={() => {
          setSubmittedError(null);
          start.mutate();
        }}
        disabled={!changes || start.isPending}
        className={control('primary', 'sm')}
      >
        {start.isPending ? <LoaderIcon size={13} animate /> : <Play size={13} />}
        {start.isPending ? 'Starting…' : 'Review changes'}
      </button>
    </div>
  );

  return (
    <Modal
      open={open}
      onClose={onClose}
      title="Review local changes"
      icon={<GitBranch size={16} />}
      description={
        <span>
          Runs the same Review Engine used for pull requests against this checkout.
          Nothing is pushed to GitHub.
        </span>
      }
      width="max-w-2xl"
      footer={footer}
      busy={start.isPending}
    >
      <div className="space-y-4">
        <div className="grid gap-3 sm:grid-cols-2">
          <label className="block text-xs font-medium text-muted-foreground">
            Base branch
            <select
              value={baseRef}
              onChange={(event) => setBaseRef(event.target.value)}
              className="mt-1 w-full rounded-lg border border-border bg-surface-2 px-3 py-2 text-sm text-foreground"
            >
              {branchNames.length === 0 ? (
                <option value={baseRef}>{baseRef || 'main'}</option>
              ) : (
                branchNames.map((name) => (
                  <option key={name} value={name}>
                    {name}
                  </option>
                ))
              )}
            </select>
          </label>
          <div className="text-xs text-muted-foreground">
            <span className="block font-medium">Working tree</span>
            <span className="mt-1 block">
              {currentBranch ? 'On ' + currentBranch : 'Detached or unknown branch'}
              {' · '}{repositoryName}
            </span>
          </div>
        </div>

        {preview.isPending && baseRef ? (
          <p className="flex items-center gap-2 text-sm text-muted-foreground">
            <LoaderIcon size={13} animate /> Collecting local changes…
          </p>
        ) : null}

        {preview.isError ? (
          <p className="rounded-lg border border-warning/30 bg-warning/10 p-3 text-xs text-warning">
            {describeError(preview.error)}
          </p>
        ) : null}

        {changes ? (
          <div className="space-y-3">
            <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
              <span className="font-mono">{changes.base_ref} → {changes.head_ref}</span>
              <span>·</span>
              <span>{changes.changed_files} files</span>
              <span>·</span>
              <span className="text-success">+{changes.additions}</span>
              <span className="text-error">-{changes.deletions}</span>
            </div>
            {changes.truncated ? (
              <p className="flex items-start gap-1.5 rounded-lg border border-warning/30 bg-warning/10 p-2.5 text-[11px] text-warning">
                <TriangleAlert size={12} className="mt-0.5 shrink-0" />
                <span>
                  This change set is large and was cut down before review:
                  {' '}{changes.truncation_reasons.join(', ') || 'size limit reached'}. The
                  complete diff stays available in your checkout.
                </span>
              </p>
            ) : null}
            <ul className="max-h-64 overflow-auto rounded-lg border border-border divide-y divide-border">
              {files.slice(0, 200).map((file) => (
                <li
                  key={file.path}
                  className="flex items-center justify-between gap-3 px-3 py-1.5 text-xs"
                >
                  <span className="truncate font-mono text-foreground/90">{file.path}</span>
                  <span className="shrink-0 font-mono">
                    <span className="text-success">+{file.additions}</span>{' '}
                    <span className="text-error">-{file.deletions}</span>
                  </span>
                </li>
              ))}
            </ul>
            {files.length > 200 ? (
              <p className="text-[11px] text-muted-foreground">
                Showing 200 of {files.length} files.
              </p>
            ) : null}
          </div>
        ) : null}

        {submittedError ? (
          <p className="rounded-lg border border-error/30 bg-error/10 p-3 text-xs text-error">
            {submittedError}
          </p>
        ) : null}
      </div>
    </Modal>
  );
}