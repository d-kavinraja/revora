'use client';

import { useEffect, useMemo, useState } from 'react';
import {
  ChevronDown,
  ChevronUp,
  ChevronRight,
  MessageSquareText,
  X,
} from 'lucide-react';
import type { Commit, CommitDetail, StructuredDiff } from '@/lib/api';
import { SlideOver } from '@/components/shared/slide-over';
import { AuthorAvatar } from '@/components/shared/author-avatar';
import { GitDiffViewer } from '@/components/shared/git-diff-viewer';
import { CopyButton } from '@/components/shared/copy-button';
import { SkeletonList } from '@/components/shared/skeleton';
import { ErrorBanner } from '@/components/shared/error-banner';
import {
  absoluteTimestamp,
  formatRelativeTime,
  fullHash,
  type CommitOwnerIdentity,
  type CommitViewerIdentity,
} from '@/lib/git-explorer';
import { control } from '@/lib/control-styles';

/**
 * Commit inspector drawer.
 *
 * Opens over the commit list so the sequence stays intact: the reader can step
 * to the previous or next commit without closing and scrolling back. Escape,
 * the header close button and the backdrop all dismiss it (SlideOver owns the
 * focus trap); Arrow Up/Down and J/K step through the same ordered list.
 *
 * The panel is sized for code: at 1100px the split diff has two readable
 * panes, and the file selector and per-file toolbar keep their place while the
 * hunks scroll.
 */
export function CommitInspector({
  open,
  commits,
  selectedSha,
  commit,
  diff,
  isLoading,
  isError,
  diffError = false,
  onClose,
  onSelect,
  onSelectParent,
  viewer,
  owner,
}: {
  open: boolean;
  /** The commit list in display order (newest first). */
  commits: Commit[];
  selectedSha: string | null;
  commit: CommitDetail | null;
  diff: StructuredDiff | null;
  isLoading: boolean;
  isError: boolean;
  /** The structured diff for this commit failed to load. */
  diffError?: boolean;
  onClose: () => void;
  onSelect: (sha: string) => void;
  onSelectParent: (sha: string) => void;
  viewer?: CommitViewerIdentity | null;
  owner?: CommitOwnerIdentity | null;
}) {
  const [bodyOpen, setBodyOpen] = useState(false);

  const activeIndex = useMemo(() => {
    if (!selectedSha) return -1;
    return commits.findIndex(
      (item) => item.sha === selectedSha || item.short_sha === selectedSha,
    );
  }, [commits, selectedSha]);

  const previous =
    activeIndex > 0
      ? commits[activeIndex - 1]?.sha ?? commits[activeIndex - 1]?.short_sha ?? null
      : null;
  const next =
    activeIndex >= 0 && activeIndex < commits.length - 1
      ? commits[activeIndex + 1]?.sha ?? commits[activeIndex + 1]?.short_sha ?? null
      : null;

  useEffect(() => {
    if (!open) return;
    const handleKey = (event: KeyboardEvent) => {
      if (event.metaKey || event.ctrlKey || event.altKey) return;
      const target = event.target as HTMLElement | null;
      if (
        target &&
        (target.isContentEditable ||
          ['INPUT', 'TEXTAREA', 'SELECT'].includes(target.tagName))
      ) {
        return;
      }
      const key = event.key;
      const stepBack = key === 'ArrowUp' || key === 'k' || key === 'K';
      const stepForward = key === 'ArrowDown' || key === 'j' || key === 'J';
      if (stepBack && previous) {
        event.preventDefault();
        onSelect(previous);
      } else if (stepForward && next) {
        event.preventDefault();
        onSelect(next);
      }
    };
    window.addEventListener('keydown', handleKey);
    return () => window.removeEventListener('keydown', handleKey);
  }, [open, previous, next, onSelect]);

  // Only the part of the message below the subject is the "body"; a body that
  // repeats the subject would double the headline.
  const body = useMemo(() => {
    if (!commit?.message) return '';
    const subject = (commit.subject ?? '').trim();
    const message = commit.message.replace(/\r\n/g, '\n').trim();
    const remainder = message.startsWith(subject) ? message.slice(subject.length) : message;
    return remainder.trim();
  }, [commit]);

  const shortSha = selectedSha ? selectedSha.slice(0, 7) : commit ? fullHash(commit).slice(0, 7) : '';
  const position = activeIndex >= 0 ? `${activeIndex + 1} / ${commits.length}` : '—';

  return (
    <SlideOver
      open={open}
      onClose={onClose}
      title={commit?.subject ? `Commit ${shortSha}: ${commit.subject}` : `Commit ${shortSha}`}
      width="md:max-w-5xl lg:max-w-[1100px]"
      bodyClassName="px-0 py-0"
      header={
        <div className="flex items-start justify-between gap-3" data-commit-inspector-header>
          <div className="flex min-w-0 flex-1 items-start gap-3">
            {commit ? (
              <AuthorAvatar
                author={commit}
                viewer={viewer}
                owner={owner}
                size={34}
                className="mt-0.5 shrink-0 rounded-lg"
              />
            ) : null}
            <div className="min-w-0 flex-1">
              <h2 className="line-clamp-2 font-heading text-sm font-semibold leading-snug text-foreground sm:text-base">
                {commit?.subject ?? (isLoading ? 'Loading commit…' : 'Commit')}
              </h2>
              {commit ? (
                <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 text-[11px] text-muted-foreground">
                  <span className="truncate font-medium text-foreground/85">
                    {commit.author_name ?? 'Unknown author'}
                  </span>
                  <span aria-hidden="true">·</span>
                  <time
                    dateTime={commit.author_date ?? undefined}
                    title={absoluteTimestamp(commit.author_date)}
                    className="whitespace-nowrap tabular-nums"
                  >
                    {formatRelativeTime(commit.author_date)}
                  </time>
                  {absoluteTimestamp(commit.author_date) ? (
                    <>
                      <span aria-hidden="true" className="hidden sm:inline">
                        ·
                      </span>
                      <span className="hidden whitespace-nowrap font-mono tabular-nums sm:inline">
                        {absoluteTimestamp(commit.author_date)}
                      </span>
                    </>
                  ) : null}
                  <span className="inline-flex items-center gap-1 rounded-md border border-border bg-surface-2 py-0.5 pl-1.5 pr-1 font-mono text-[10.5px] text-foreground">
                    {shortSha}
                    <CopyButton
                      value={commit.sha ?? fullHash(commit)}
                      label="Copy full commit hash"
                      copiedLabel="Copied"
                      iconOnly
                      className="h-5 w-5 shrink-0 px-0"
                    />
                  </span>
                  {commit.parents.length > 0 ? (
                    <span className="flex flex-wrap items-center gap-1">
                      {commit.parents.map((parent) => (
                        <button
                          key={parent}
                          type="button"
                          onClick={() => onSelectParent(parent)}
                          title="Open the parent commit"
                          className="rounded-md border border-border bg-surface-1 px-1.5 py-0.5 font-mono text-[10.5px] text-brand transition-colors hover:border-brand/40 hover:bg-surface-3"
                        >
                          parent {parent.slice(0, 7)}
                        </button>
                      ))}
                    </span>
                  ) : (
                    <span className="rounded-md border border-border bg-surface-1 px-1.5 py-0.5 font-mono text-[10.5px] text-muted-foreground">
                      root commit
                    </span>
                  )}
                </div>
              ) : null}
            </div>
          </div>

          <div className="flex shrink-0 items-center gap-1.5">
            <span
              className="hidden rounded-lg border border-border bg-surface-2 px-2 py-1 font-mono text-[11px] tabular-nums text-muted-foreground sm:inline"
              aria-label={`Commit ${activeIndex + 1} of ${commits.length}`}
            >
              {position}
            </span>
            <button
              type="button"
              onClick={() => previous && onSelect(previous)}
              disabled={!previous}
              aria-label="Previous commit (newer)"
              title="Previous commit (↑)"
              className={control('outline', 'icon-sm')}
            >
              <ChevronUp size={15} />
            </button>
            <button
              type="button"
              onClick={() => next && onSelect(next)}
              disabled={!next}
              aria-label="Next commit (older)"
              title="Next commit (↓)"
              className={control('outline', 'icon-sm')}
            >
              <ChevronDown size={15} />
            </button>
            <button
              type="button"
              onClick={onClose}
              aria-label="Close commit inspector"
              title="Close (Esc)"
              className={control('ghost', 'icon-sm')}
            >
              <X size={16} />
            </button>
          </div>
        </div>
      }
    >
      {isLoading ? (
        <div className="space-y-3 px-4 py-4 sm:px-5">
          <SkeletonList count={1} height="h-20" />
          <SkeletonList count={1} height="h-32" />
          <SkeletonList count={1} height="h-24" />
        </div>
      ) : isError ? (
        <div className="px-4 py-4 sm:px-5">
          <ErrorBanner message="Could not load commit details." />
        </div>
      ) : commit ? (
        <div className="flex min-h-0 flex-col">
          {body ? (
            <section
              aria-label="Commit description"
              className="border-b border-border bg-surface-1 px-4 py-3 sm:px-5"
            >
              <button
                type="button"
                onClick={() => setBodyOpen((value) => !value)}
                aria-expanded={bodyOpen}
                className="flex w-full items-center gap-2 text-left"
              >
                <ChevronRight
                  size={12}
                  aria-hidden="true"
                  className={`shrink-0 text-muted-foreground transition-transform ${
                    bodyOpen ? 'rotate-90' : ''
                  }`}
                />
                <MessageSquareText size={12} className="shrink-0 text-muted-foreground" />
                <span className="text-xs font-medium text-foreground">Commit description</span>
                <span className="truncate text-[11px] text-muted-foreground">
                  {body.split('\n')[0].slice(0, 80)}
                </span>
              </button>
              <pre
                className={`mt-2 whitespace-pre-wrap break-words rounded-lg border border-border bg-surface-2/60 p-3 font-mono text-[11px] leading-relaxed text-foreground/90 ${
                  bodyOpen ? 'max-h-56 overflow-auto' : 'line-clamp-2 max-h-14 overflow-hidden'
                }`}
              >
                {body}
              </pre>
            </section>
          ) : null}

          <section aria-label="Commit diff">
            {diff ? (
              <GitDiffViewer diff={diff} />
            ) : diffError ? (
              <div className="px-4 py-4 sm:px-5">
                <ErrorBanner message="Could not load the diff for this commit." />
              </div>
            ) : (
              <div className="px-4 py-4 sm:px-5">
                <SkeletonList count={1} height="h-28" />
              </div>
            )}
          </section>
        </div>
      ) : null}
    </SlideOver>
  );
}
