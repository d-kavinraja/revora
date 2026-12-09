'use client';

import { useMemo, useRef, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import {
  ArrowUp,
  ChevronRight,
  FolderGit2,
  Folder,
  FolderOpen,
  Search,
} from 'lucide-react';
import { api, type LocalBrowseEntry, type LocalBrowseResponse } from '@/lib/api';
import { Modal } from '@/components/shared/modal';
import { SkeletonList } from '@/components/shared/skeleton';
import { ErrorBanner } from '@/components/shared/error-banner';
import { control } from '@/lib/control-styles';

export type FolderSelection = { path: string; name: string };

/**
 * Server-side folder picker for the Connect card.
 *
 * The browser cannot read host paths, so this lists directories through the
 * sandboxed `/repositories/local/browse` endpoint. It is read-only: nothing is
 * created, executed or written. Single click targets a folder, double click (or
 * the row chevron) opens it, and "Select folder" returns the targeted path to
 * the caller.
 */
export function LocalFolderBrowserModal({
  onClose,
  onSelect,
  initialPath = null,
}: {
  onClose: () => void;
  onSelect: (selection: FolderSelection) => void;
  /** Start inside this directory (a quick-browse root pill), if provided. */
  initialPath?: string | null;
}) {
  // The caller mounts this component only while it is open, so mounting is the
  // reset: no effect has to clear stale navigation state.
  const [currentPath, setCurrentPath] = useState<string | null>(initialPath);
  const [targetPath, setTargetPath] = useState<string | null>(null);
  const [filter, setFilter] = useState('');
  const searchRef = useRef<HTMLInputElement>(null);

  const listingQuery = useQuery({
    queryKey: ['local-browse', currentPath ?? '__roots__'],
    queryFn: () => api.browseLocalDirectories(currentPath),
    // Directory contents do not change while the dialog is open.
    staleTime: 15_000,
    retry: false,
  });

  const listing: LocalBrowseResponse | undefined = listingQuery.data;

  // Derived, not stored: a folder that is gone from the new listing simply
  // stops being a target.
  const target: LocalBrowseEntry | null =
    listing?.entries.find((entry) => entry.path === targetPath) ?? null;

  const entries = useMemo(() => {
    const all = listing?.entries ?? [];
    const needle = filter.trim().toLowerCase();
    const matched = needle
      ? all.filter((entry) => entry.name.toLowerCase().includes(needle))
      : all;
    // Two names for one directory (a junction, a case alias) would render two
    // rows sharing a React key. Keep the first occurrence only.
    const seen = new Set<string>();
    return matched.filter((entry) => {
      const key = entry.path.toLowerCase();
      if (seen.has(key)) return false;
      seen.add(key);
      return true;
    });
  }, [listing, filter]);

  const navigate = (path: string | null) => {
    setCurrentPath(path);
    setTargetPath(null);
    setFilter('');
  };

  const canConfirm = Boolean(target);

  const confirm = () => {
    if (!target) return;
    onSelect({ path: target.path, name: target.name });
    onClose();
  };

  const crumbs = useMemo(() => {
    if (!listing?.current_path) return [] as Array<{ label: string; path: string }>;
    const root = listing.roots.find((candidate) =>
      listing.current_path!.toLowerCase().startsWith(candidate.path.toLowerCase()),
    );
    if (!root) return [{ label: listing.current_path, path: listing.current_path }];
    const separator = root.path.includes('\\') ? '\\' : '/';
    const remainder = listing.current_path
      .slice(root.path.length)
      .split(separator)
      .filter(Boolean);
    const parts = [{ label: root.label, path: root.path }];
    let running = root.path;
    for (const part of remainder) {
      running = `${running}${separator}${part}`;
      parts.push({ label: part, path: running });
    }
    return parts;
  }, [listing]);

  return (
    <Modal
      open
      onClose={onClose}
      title="Browse Host Directories"
      icon={<FolderGit2 size={16} />}
      description="Select a local Git repository inside your configured host roots"
      width="max-w-2xl"
      footer={
        <div className="flex w-full flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
          <div className="min-w-0">
            <span className="block text-[10px] font-medium uppercase tracking-wide text-muted-foreground">
              Selected folder
            </span>
            <span
              data-browser-target
              className="block truncate font-mono text-xs text-foreground"
              title={target?.path ?? listing?.current_path ?? ''}
            >
              {target?.path ?? listing?.current_path ?? 'No folder selected'}
            </span>
          </div>
          <div className="flex shrink-0 items-center gap-2">
            <button type="button" onClick={onClose} className={control('outline', 'md')}>
              Cancel
            </button>
            <button
              type="button"
              data-browser-confirm
              onClick={confirm}
              disabled={!canConfirm}
              className={control('primary', 'md')}
            >
              <FolderOpen size={14} />
              Select Folder
            </button>
          </div>
        </div>
      }
    >
      <div className="space-y-3">
        {/* Navigation: up, breadcrumb path, quick filter */}
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            data-browser-up
            onClick={() =>
              listing?.current_path
                ? navigate(listing.parent_path)
                : undefined
            }
            disabled={!listing?.current_path}
            aria-label={
              listing?.current_path
                ? listing.parent_path
                  ? 'Go to parent folder'
                  : 'Back to configured roots'
                : 'Already at the roots overview'
            }
            title="Up one level"
            className={control('outline', 'icon-sm')}
          >
            <ArrowUp size={14} />
          </button>

          <div className="flex min-w-0 flex-1 items-center gap-1 overflow-x-auto rounded-lg border border-input bg-background px-2 py-1.5">
            {listing?.current_path ? (
              crumbs.map((crumb, index) => (
                <span key={crumb.path} className="flex shrink-0 items-center gap-1">
                  {index > 0 ? (
                    <ChevronRight size={11} className="text-muted-foreground" aria-hidden="true" />
                  ) : null}
                  <button
                    type="button"
                    onClick={() => navigate(crumb.path)}
                    className={`font-mono text-xs transition-colors hover:text-foreground ${
                      index === crumbs.length - 1
                        ? 'font-medium text-foreground'
                        : 'text-muted-foreground'
                    }`}
                  >
                    {crumb.label}
                  </button>
                </span>
              ))
            ) : (
              <span className="font-mono text-xs text-muted-foreground">
                Allowed roots
              </span>
            )}
          </div>

          <label className="relative flex h-8 min-w-[140px] flex-1 items-center sm:flex-none">
            <Search
              size={12}
              aria-hidden="true"
              className="pointer-events-none absolute left-2.5 text-muted-foreground"
            />
            <input
              ref={searchRef}
              type="search"
              value={filter}
              onChange={(event) => setFilter(event.target.value)}
              placeholder="Filter folders"
              aria-label="Filter folders by name"
              className="h-8 w-full rounded-lg border border-input bg-background pl-7 pr-2 text-xs text-foreground placeholder:text-muted-foreground focus:border-brand focus:outline-none focus:ring-2 focus:ring-brand/20"
            />
          </label>
        </div>

        {/* Directory list */}
        <div
          data-browser-list
          className="max-h-[340px] overflow-y-auto overscroll-contain rounded-lg border border-border bg-background"
        >
          {listingQuery.isPending ? (
            <div className="p-3">
              <SkeletonList count={3} height="h-10" />
            </div>
          ) : listingQuery.isError ? (
            <div className="p-3">
              <ErrorBanner
                message={
                  (listingQuery.error as { response?: { data?: { detail?: string } } })
                    ?.response?.data?.detail ?? 'Could not read this folder.'
                }
                action={
                  <button
                    type="button"
                    onClick={() => void listingQuery.refetch()}
                    className="text-xs font-medium text-error hover:underline"
                  >
                    Retry
                  </button>
                }
              />
            </div>
          ) : entries.length === 0 ? (
            <div className="px-4 py-10 text-center">
              <p className="text-sm font-medium text-foreground">
                {filter ? 'No folders match this filter' : 'No subfolders here'}
              </p>
              <p className="mx-auto mt-1 max-w-sm text-xs leading-relaxed text-muted-foreground">
                {filter
                  ? 'Clear the filter to see every folder in this directory.'
                  : listing?.current_path
                    ? 'This directory has no browsable subfolders. Select it to connect it.'
                    : 'No allowed roots are available on this host.'}
              </p>
            </div>
          ) : (
            <ul className="divide-y divide-border">
              {entries.map((entry) => {
                const isTarget = target?.path === entry.path;
                const isRootOverview = !listing?.current_path;
                return (
                  <li key={`${entry.path}::${entry.name}`}>
                    <div
                      data-browser-row
                      data-targeted={isTarget ? 'true' : 'false'}
                      className={`flex items-center gap-2 px-2 py-1.5 transition-colors ${
                        isTarget ? 'bg-brand/10' : 'hover:bg-muted/60'
                      }`}
                    >
                      <button
                        type="button"
                        onClick={() => setTargetPath(entry.path)}
                        onDoubleClick={() => navigate(entry.path)}
                        aria-pressed={isTarget}
                        className="flex min-w-0 flex-1 items-center gap-2.5 rounded-md px-1.5 py-1 text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand/40"
                      >
                        <span
                          className={`flex h-7 w-7 shrink-0 items-center justify-center rounded-md border border-border bg-card ${
                            entry.is_git_repo ? 'text-brand' : 'text-muted-foreground'
                          }`}
                        >
                          {entry.is_git_repo ? (
                            <FolderGit2 size={14} />
                          ) : (
                            <Folder size={14} />
                          )}
                        </span>
                        <span className="min-w-0 flex-1">
                          <span className="block truncate text-sm text-foreground">
                            {entry.name}
                          </span>
                          <span className="block truncate font-mono text-[10px] text-muted-foreground">
                            {entry.path}
                          </span>
                        </span>
                        <span className="flex shrink-0 items-center gap-1.5">
                          {entry.is_git_repo ? (
                            <span className="inline-flex items-center whitespace-nowrap rounded-full border border-emerald-500/25 bg-emerald-500/10 px-2 py-0.5 text-[10px] font-medium text-emerald-800 dark:border-emerald-500/30 dark:bg-emerald-500/15 dark:text-emerald-300">
                              Git repo
                            </span>
                          ) : null}
                          {entry.is_already_connected ? (
                            <span className="inline-flex items-center whitespace-nowrap rounded-full border border-border bg-muted px-2 py-0.5 text-[10px] font-medium text-foreground/75">
                              Connected
                            </span>
                          ) : null}
                        </span>
                      </button>
                      <button
                        type="button"
                        onClick={() => navigate(entry.path)}
                        aria-label={`Open ${entry.name}`}
                        title={isRootOverview ? 'Browse this root' : 'Open folder'}
                        className={control('ghost', 'icon-sm', 'shrink-0')}
                      >
                        <ChevronRight size={14} />
                      </button>
                    </div>
                  </li>
                );
              })}
            </ul>
          )}
        </div>

        <p className="text-[11px] leading-relaxed text-muted-foreground">
          Single click targets a folder. Double click, or the arrow, opens it.
        </p>
      </div>
    </Modal>
  );
}
