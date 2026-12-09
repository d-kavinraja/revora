'use client';

import { useCallback, useEffect, useMemo, useState, useSyncExternalStore } from 'react';
import {
  ArrowRight,
  Check,
  ChevronDown,
  ChevronsDownUp,
  ChevronsUpDown,
  Columns2,
  Copy,
  FileCode2,
  GitCompare,
  Rows3,
} from 'lucide-react';
import type { DiffFile, DiffHunk, DiffLine, StructuredDiff } from '@/lib/api';
import { EmptyState } from '@/components/shared/empty-state';
import { useThemeStore } from '@/store/useThemeStore';
import {
  alignHunkForSplit,
  diffLanguage,
  fileDisplayPath,
  fileStatusLabel,
  fileStatusTone,
  isRenamedFile,
  persistViewMode,
  readStoredViewMode,
  resolveViewMode,
  SPLIT_MIN_WIDTH,
  statBarWidths,
  type DiffViewMode,
} from '@/lib/git-diff-model';
import { colorizeDiffLines, MAX_HIGHLIGHT_CHARS } from '@/lib/git-diff-colorize';

interface GitDiffViewerProps {
  diff: StructuredDiff;
  /** Pre-select a file (e.g. from a commit detail link). */
  filePath?: string | null;
}

const MAX_RENDERED_HUNKS = 60;

const SPLIT_MEDIA_QUERY = `(min-width: ${SPLIT_MIN_WIDTH}px)`;

function subscribeToSplitViewport(onChange: () => void): () => void {
  const query = window.matchMedia(SPLIT_MEDIA_QUERY);
  query.addEventListener('change', onChange);
  return () => query.removeEventListener('change', onChange);
}

function splitViewportSnapshot(): boolean {
  return window.matchMedia(SPLIT_MEDIA_QUERY).matches;
}

function subscribeToViewMode(onChange: () => void): () => void {
  window.addEventListener('storage', onChange);
  return () => window.removeEventListener('storage', onChange);
}

function viewModeSnapshot(): DiffViewMode {
  return readStoredViewMode(window.localStorage);
}

function serverViewModeSnapshot(): DiffViewMode {
  return 'unified';
}

function hunkKey(hunk: DiffHunk): string {
  return `${hunk.header}|${hunk.old_start}-${hunk.old_count}-${hunk.new_start}-${hunk.new_count}`;
}

function fileKey(file: DiffFile): string {
  return file.path ?? `${file.old_path ?? ''}-${file.new_path ?? ''}`;
}

/** `dir/file.tsx` → { dir: 'dir/', name: 'file.tsx' } so the name can lead. */
export function splitFilePath(path: string): { dir: string; name: string } {
  const parts = path.split('/');
  const name = parts.pop() ?? path;
  return { dir: parts.length ? `${parts.join('/')}/` : '', name };
}

const STATUS_LETTER: Record<string, string> = {
  added: 'A',
  untracked: 'A',
  deleted: 'D',
  renamed: 'R',
  copied: 'C',
  binary: 'B',
  modified: 'M',
  unchanged: 'M',
};

function statusLetter(file: DiffFile): string {
  return STATUS_LETTER[fileStatusLabel(file).toLowerCase()] ?? 'M';
}

function toneFor(line: DiffLine | null): string {
  if (line?.type === 'added') return 'bg-emerald-500/10 dark:bg-emerald-500/15';
  if (line?.type === 'removed') return 'bg-rose-500/10 dark:bg-rose-500/15';
  return 'bg-transparent';
}

function gutterToneFor(line: DiffLine | null): string {
  if (line?.type === 'added') return 'text-emerald-700 dark:text-emerald-400';
  if (line?.type === 'removed') return 'text-rose-700 dark:text-rose-400';
  return 'text-muted-foreground';
}

/**
 * One code line's content. The span never wraps (`whitespace-pre`) and never
 * shrinks, so a long line widens the row and the hunk scroller takes over —
 * the line number gutters are separate flex children and cannot be overlapped.
 */
function LineContent({ html, content }: { html?: string; content: string }) {
  if (html) {
    // `html` is produced by `monaco.editor.colorize`: Monaco escapes the input
    // text and only adds `<span class="mtkN">` wrappers. Nothing else is ever
    // passed here, and the viewer never renders raw diff text or backend HTML.
    return (
      <span
        className="whitespace-pre pr-6 leading-6 text-foreground"
        data-diff-highlighted
        dangerouslySetInnerHTML={{ __html: html }}
      />
    );
  }
  return (
    <span className="whitespace-pre pr-6 leading-6 text-foreground">
      {content.length > 0 ? content : ' '}
    </span>
  );
}

/** Fixed-width, non-interactive line-number column. */
function LineNumber({ value, tone }: { value: number | null; tone: string }) {
  return (
    <span
      aria-hidden="true"
      className={`w-12 shrink-0 select-none border-r border-border/60 pr-3 text-right text-[11px] leading-6 tabular-nums ${tone}`}
    >
      {value ?? ''}
    </span>
  );
}

function UnifiedRow({ line, html }: { line: DiffLine; html?: string }) {
  const oldLn =
    line.type === 'removed' || line.type === 'context' ? line.old_line_number ?? null : null;
  const newLn =
    line.type === 'added' || line.type === 'context' ? line.new_line_number ?? null : null;
  const gutterTone = gutterToneFor(line);

  return (
    <div
      className={`flex w-max min-w-full items-stretch font-mono text-xs ${toneFor(line)}`}
      data-diff-line={line.type}
      data-diff-view-row="unified"
    >
      <LineNumber value={oldLn} tone={gutterTone} />
      <LineNumber value={newLn} tone={gutterTone} />
      <span
        aria-hidden="true"
        className={`w-5 shrink-0 select-none text-center leading-6 ${gutterTone}`}
      >
        {line.type === 'added' ? '+' : line.type === 'removed' ? '−' : ' '}
      </span>
      <LineContent html={html} content={line.content} />
    </div>
  );
}

function SplitCell({
  line,
  side,
  html,
}: {
  line: DiffLine | null;
  side: 'old' | 'new';
  html?: string;
}) {
  const lineNumber =
    side === 'old'
      ? line?.type === 'removed' || line?.type === 'context'
        ? line.old_line_number ?? null
        : null
      : line?.type === 'added' || line?.type === 'context'
        ? line.new_line_number ?? null
        : null;

  return (
    <div
      className={`flex w-max min-w-full items-stretch font-mono text-xs ${toneFor(line)}`}
      data-diff-cell={side}
    >
      <LineNumber value={lineNumber} tone={gutterToneFor(line)} />
      <LineContent html={html} content={line?.content ?? ''} />
    </div>
  );
}

/** `X files changed · +81 −29` with the proportional green/red bar. */
function DiffSummary({ files }: { files: DiffFile[] }) {
  const totals = files.reduce(
    (sum, file) => ({
      insertions: sum.insertions + (file.insertions ?? 0),
      deletions: sum.deletions + (file.deletions ?? 0),
    }),
    { insertions: 0, deletions: 0 },
  );
  const total = totals.insertions + totals.deletions;
  const added = total > 0 ? (totals.insertions / total) * 100 : 0;
  const removed = total > 0 ? (totals.deletions / total) * 100 : 0;

  return (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-2" data-diff-summary>
      <p className="text-xs font-medium text-foreground">
        {files.length} file{files.length === 1 ? '' : 's'} changed
      </p>
      <span className="flex items-center gap-2 font-mono text-[11px] tabular-nums">
        <span className="text-emerald-700 dark:text-emerald-400">+{totals.insertions}</span>
        <span className="text-rose-700 dark:text-rose-400">−{totals.deletions}</span>
      </span>
      {total > 0 ? (
        <span
          className="flex h-1.5 min-w-[80px] flex-1 overflow-hidden rounded-full bg-surface-3"
          aria-hidden="true"
        >
          <span className="bg-emerald-500" style={{ width: `${added}%` }} />
          <span className="bg-rose-500" style={{ width: `${removed}%` }} />
        </span>
      ) : null}
    </div>
  );
}

/** Horizontally scrollable strip of file pills; the active one is brand-bold. */
function FileStrip({
  files,
  selectedKey,
  onSelect,
}: {
  files: DiffFile[];
  selectedKey: string;
  onSelect: (file: DiffFile) => void;
}) {
  return (
    <ul
      className="flex gap-1.5 overflow-x-auto pb-1 [scrollbar-width:thin]"
      aria-label="Changed files"
      data-diff-file-strip
    >
      {files.map((file) => {
        const path = fileDisplayPath(file);
        const { dir, name } = splitFilePath(path);
        const isActive = fileKey(file) === selectedKey;
        return (
          <li key={fileKey(file)} className="shrink-0">
            <button
              type="button"
              onClick={() => onSelect(file)}
              aria-current={isActive ? 'true' : undefined}
              title={path}
              className={`inline-flex max-w-[320px] items-center gap-2 rounded-lg border px-2.5 py-1.5 text-xs transition-colors ${
                isActive
                  ? 'border-brand bg-brand/10 text-foreground'
                  : 'border-border bg-surface-2 text-muted-foreground hover:border-brand/35 hover:bg-surface-3 hover:text-foreground'
              }`}
            >
              <span
                aria-hidden="true"
                className={`inline-flex h-4 w-4 shrink-0 items-center justify-center rounded font-mono text-[10px] font-bold ${fileStatusTone(file)}`}
              >
                {statusLetter(file)}
              </span>
              <span className="flex min-w-0 items-baseline gap-0.5 font-mono">
                {dir ? <span className="truncate text-[11px] opacity-70">{dir}</span> : null}
                <span className={`truncate ${isActive ? 'font-semibold text-foreground' : ''}`}>
                  {name}
                </span>
              </span>
              <span className="shrink-0 font-mono text-[10px] tabular-nums">
                <span className="text-emerald-700 dark:text-emerald-400">+{file.insertions}</span>{' '}
                <span className="text-rose-700 dark:text-rose-400">−{file.deletions}</span>
              </span>
            </button>
          </li>
        );
      })}
    </ul>
  );
}

export function GitDiffViewer({ diff, filePath }: GitDiffViewerProps) {
  const files = useMemo(() => diff.files ?? [], [diff.files]);
  const theme = useThemeStore((state) => state.theme);

  // The locally picked file is keyed on the incoming `filePath`: when the
  // parent supplies a different file the stored pick no longer applies and the
  // derivation falls back to the prop. That keeps this out of an effect (no
  // setState during render-sync) while still following prop changes.
  const [picked, setPicked] = useState<{ base: string | null; file: string | null }>({
    base: null,
    file: null,
  });
  const internalFile = picked.base === (filePath ?? null) ? picked.file : filePath ?? null;

  const selected = useMemo(() => {
    const key = internalFile ?? filePath;
    const found = key
      ? files.find((f) => f.path === key) ?? files.find((f) => (f.new_path ?? f.old_path) === key)
      : null;
    return found ?? files[0] ?? null;
  }, [files, internalFile, filePath]);

  const [collapsed, setCollapsed] = useState<Record<string, boolean>>({});
  const [localViewMode, setLocalViewMode] = useState<DiffViewMode | null>(null);
  const storedViewMode = useSyncExternalStore(
    subscribeToViewMode,
    viewModeSnapshot,
    serverViewModeSnapshot,
  );
  const viewMode = localViewMode ?? storedViewMode;
  const isWide = useSyncExternalStore(subscribeToSplitViewport, splitViewportSnapshot, () => false);
  const [copied, setCopied] = useState(false);
  const [highlighted, setHighlighted] = useState<Record<string, string[]>>({});

  const effectiveMode = resolveViewMode(viewMode, isWide ? SPLIT_MIN_WIDTH : 0);

  const chooseMode = useCallback((mode: DiffViewMode) => {
    setLocalViewMode(mode);
    persistViewMode(mode, window.localStorage);
  }, []);

  const selectedKey = selected ? fileKey(selected) : '';
  const visibleHunks = useMemo(
    () => (selected?.hunks ?? []).slice(0, MAX_RENDERED_HUNKS),
    [selected],
  );
  const hunkSignature = useMemo(() => visibleHunks.map(hunkKey).join('|'), [visibleHunks]);

  // Lazily tokenize only the visible hunks; the Monaco bundle is never part of
  // the initial page load and no file is fetched from git.
  useEffect(() => {
    if (!selected || selected.binary || selected.too_large || visibleHunks.length === 0) {
      return;
    }
    const totalChars = visibleHunks.reduce(
      (sum, hunk) => sum + hunk.lines.reduce((lineSum, line) => lineSum + line.content.length, 0),
      0,
    );
    if (totalChars > MAX_HIGHLIGHT_CHARS) return;

    let cancelled = false;
    const language = diffLanguage(selected);
    const chunks = visibleHunks.map((hunk) => ({
      key: hunkKey(hunk),
      lines: hunk.lines.map((line) => line.content),
    }));

    colorizeDiffLines(
      chunks.flatMap((chunk) => chunk.lines),
      language,
      theme,
    )
      .then((html) => {
        if (cancelled) return;
        let offset = 0;
        const next: Record<string, string[]> = {};
        for (const chunk of chunks) {
          next[`${selectedKey}:${chunk.key}`] = html.slice(offset, offset + chunk.lines.length);
          offset += chunk.lines.length;
        }
        setHighlighted(next);
      })
      .catch(() => {
        // Highlighting is an enhancement; plain escaped text stays readable.
        if (!cancelled) setHighlighted({});
      });

    return () => {
      cancelled = true;
    };
  }, [selected, selectedKey, hunkSignature, theme, visibleHunks]);

  const toggleHunk = useCallback((key: string) => {
    setCollapsed((prev) => ({ ...prev, [key]: !prev[key] }));
  }, []);

  const setAllHunks = useCallback(
    (value: boolean) => {
      setCollapsed((prev) => {
        const next = { ...prev };
        for (const hunk of visibleHunks) {
          next[`${selectedKey}:${hunkKey(hunk)}`] = value;
        }
        return next;
      });
    },
    [selectedKey, visibleHunks],
  );

  const copyPath = useCallback(async () => {
    if (!selected) return;
    const path = fileDisplayPath(selected);
    try {
      await navigator.clipboard.writeText(path);
    } catch {
      const textarea = document.createElement('textarea');
      textarea.value = path;
      document.body.appendChild(textarea);
      textarea.select();
      document.execCommand('copy');
      document.body.removeChild(textarea);
    }
    setCopied(true);
    window.setTimeout(() => setCopied(false), 1600);
  }, [selected]);

  if (diff.too_large) {
    return (
      <div className="rounded-xl border border-border bg-surface-1 p-6 text-sm text-muted-foreground">
        <p className="font-semibold text-foreground">Diff too large to display</p>
        <p className="mt-1">
          This diff exceeds the 500 KB limit, so the structured diff was replaced with a
          placeholder. Narrow the diff (for example a single commit or file) to inspect it.
        </p>
      </div>
    );
  }

  if (files.length === 0) {
    return (
      <EmptyState
        icon={<GitCompare size={20} />}
        title="No changes"
        description="This revision has no diff to display."
      />
    );
  }

  const statWidths = selected
    ? statBarWidths(selected.insertions, selected.deletions)
    : { added: 0, removed: 0 };
  const anyExpanded = visibleHunks.some((hunk) => !collapsed[`${selectedKey}:${hunkKey(hunk)}`]);

  return (
    <div data-git-diff-viewer data-diff-mode={effectiveMode}>
      {/* One summary + one selector strip: the only file list on screen. */}
      <div className="space-y-2.5 border-b border-border bg-surface-1 px-4 py-3 sm:px-5">
        <DiffSummary files={files} />
        <FileStrip
          files={files}
          selectedKey={selectedKey}
          onSelect={(file) => setPicked({ base: filePath ?? null, file: file.path })}
        />
      </div>

      {selected && (
        <div>
          {/* Per-file toolbar: which file, what changed, how to read it. It
              stays pinned while the hunks scroll so the reader never loses
              track of the file they are in. */}
          <div
            className="sticky top-0 z-20 flex flex-col gap-3 border-b border-border bg-surface-1/95 px-4 py-3 backdrop-blur-sm sm:flex-row sm:items-center sm:justify-between sm:px-5"
            data-diff-toolbar
          >
            <div className="min-w-0 flex-1">
              <div className="flex min-w-0 flex-wrap items-center gap-2">
                <FileCode2 size={14} className="shrink-0 text-muted-foreground" />
                {isRenamedFile(selected) ? (
                  <span
                    className="flex min-w-0 items-center gap-1.5 font-mono text-xs sm:text-sm"
                    data-diff-rename
                  >
                    <span className="truncate text-muted-foreground">{selected.old_path}</span>
                    <ArrowRight
                      size={12}
                      className="shrink-0 text-muted-foreground"
                      aria-label="renamed to"
                    />
                    <span className="truncate text-foreground">{selected.new_path}</span>
                  </span>
                ) : (
                  <span
                    className="truncate font-mono text-xs font-medium text-foreground sm:text-sm"
                    data-diff-path
                  >
                    {fileDisplayPath(selected)}
                  </span>
                )}
                <span
                  className={`shrink-0 rounded-full border px-2 py-0.5 text-[10px] font-medium ${fileStatusTone(selected)}`}
                  data-diff-status={fileStatusLabel(selected).toLowerCase()}
                >
                  {fileStatusLabel(selected)}
                </span>
              </div>
              <div className="mt-1 flex items-center gap-2 text-xs">
                <span className="font-mono text-emerald-700 dark:text-emerald-400">
                  +{selected.insertions}
                </span>
                <span className="font-mono text-rose-700 dark:text-rose-400">
                  −{selected.deletions}
                </span>
                <span
                  className="flex h-1.5 w-24 overflow-hidden rounded-full bg-surface-3"
                  aria-hidden="true"
                >
                  <span className="bg-emerald-500" style={{ width: `${statWidths.added}%` }} />
                  <span className="bg-rose-500" style={{ width: `${statWidths.removed}%` }} />
                </span>
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-1.5">
              <div className="inline-flex rounded-lg border border-border bg-surface-2 p-0.5">
                <button
                  type="button"
                  onClick={() => chooseMode('unified')}
                  aria-pressed={effectiveMode === 'unified'}
                  className={`inline-flex items-center gap-1 rounded-md px-2 py-1 text-xs font-medium transition-colors ${
                    effectiveMode === 'unified'
                      ? 'bg-surface-1 text-foreground shadow-sm'
                      : 'text-muted-foreground hover:text-foreground'
                  }`}
                >
                  <Rows3 size={12} />
                  Unified
                </button>
                <button
                  type="button"
                  onClick={() => chooseMode('split')}
                  disabled={!isWide}
                  aria-pressed={effectiveMode === 'split'}
                  title={!isWide ? 'Split view needs at least 768px' : undefined}
                  className={`inline-flex items-center gap-1 rounded-md px-2 py-1 text-xs font-medium transition-colors disabled:cursor-not-allowed disabled:opacity-50 ${
                    effectiveMode === 'split'
                      ? 'bg-surface-1 text-foreground shadow-sm'
                      : 'text-muted-foreground hover:text-foreground'
                  }`}
                >
                  <Columns2 size={12} />
                  Split
                </button>
              </div>
              <div className="inline-flex overflow-hidden rounded-lg border border-border bg-surface-2">
                <button
                  type="button"
                  onClick={() => setAllHunks(false)}
                  disabled={anyExpanded}
                  title="Expand all hunks"
                  className="inline-flex items-center gap-1 px-2 py-1.5 text-xs font-medium text-muted-foreground transition-colors hover:text-foreground disabled:cursor-not-allowed disabled:opacity-50"
                >
                  <ChevronsUpDown size={12} />
                  <span className="hidden sm:inline">Expand</span>
                </button>
                <button
                  type="button"
                  onClick={() => setAllHunks(true)}
                  disabled={!anyExpanded}
                  title="Collapse all hunks"
                  className="inline-flex items-center gap-1 border-l border-border px-2 py-1.5 text-xs font-medium text-muted-foreground transition-colors hover:text-foreground disabled:cursor-not-allowed disabled:opacity-50"
                >
                  <ChevronsDownUp size={12} />
                  <span className="hidden sm:inline">Collapse</span>
                </button>
              </div>
              <button
                type="button"
                onClick={copyPath}
                className="inline-flex items-center gap-1 rounded-lg border border-border bg-surface-2 px-2 py-1.5 text-xs font-medium text-muted-foreground transition-colors hover:bg-surface-3 hover:text-foreground"
                aria-label="Copy file path"
              >
                {copied ? (
                  <Check size={12} className="text-emerald-600 dark:text-emerald-400" />
                ) : (
                  <Copy size={12} />
                )}
                <span className="hidden sm:inline">{copied ? 'Copied' : 'Copy path'}</span>
              </button>
            </div>
          </div>

          <div className="px-0 py-3">
            {selected.binary ? (
              <div className="mx-4 rounded-lg border border-border bg-surface-2 p-4 text-sm text-muted-foreground sm:mx-5">
                <p className="font-medium text-foreground">Binary file</p>
                <p className="mt-1">No line-level diff is available for this file.</p>
              </div>
            ) : selected.too_large ? (
              <div className="mx-4 rounded-lg border border-warning/30 bg-warning/5 p-4 text-sm text-muted-foreground sm:mx-5">
                <p className="font-medium text-foreground">File diff too large</p>
                <p className="mt-1">
                  This file&apos;s diff exceeds the 500 KB limit, so it is shown as a
                  placeholder. Narrow the diff to inspect it.
                </p>
              </div>
            ) : visibleHunks.length === 0 ? (
              <p className="mx-4 text-sm text-muted-foreground sm:mx-5">No hunks reported.</p>
            ) : (
              <div className="flex flex-col">
                {visibleHunks.map((hunk) => {
                  const key = `${selectedKey}:${hunkKey(hunk)}`;
                  const isCollapsed = Boolean(collapsed[key]);
                  const addedCount = hunk.lines.filter((line) => line.type === 'added').length;
                  const removedCount = hunk.lines.filter((line) => line.type === 'removed').length;
                  const splitRows =
                    effectiveMode === 'split' ? alignHunkForSplit(hunk.lines) : [];

                  return (
                    <div key={key} data-diff-hunk>
                      <button
                        type="button"
                        onClick={() => toggleHunk(key)}
                        aria-expanded={!isCollapsed}
                        className="flex w-full items-center justify-between gap-3 border-y border-border bg-brand/[0.06] px-4 py-1.5 text-left transition-colors hover:bg-brand/[0.1] dark:bg-brand/[0.12] dark:hover:bg-brand/[0.16] sm:px-5"
                      >
                        <span className="flex min-w-0 items-center gap-2">
                          <ChevronDown
                            size={12}
                            aria-hidden="true"
                            className={`shrink-0 text-brand transition-transform ${
                              isCollapsed ? '-rotate-90' : ''
                            }`}
                          />
                          <span className="truncate font-mono text-xs text-brand">
                            {hunk.header}
                          </span>
                        </span>
                        <span className="flex shrink-0 items-center gap-2 font-mono text-[11px] tabular-nums">
                          {addedCount > 0 ? (
                            <span className="text-emerald-700 dark:text-emerald-400">
                              +{addedCount}
                            </span>
                          ) : null}
                          {removedCount > 0 ? (
                            <span className="text-rose-700 dark:text-rose-400">
                              −{removedCount}
                            </span>
                          ) : null}
                          <span className="text-muted-foreground">
                            {isCollapsed ? `${hunk.lines.length} lines` : ''}
                          </span>
                        </span>
                      </button>

                      {isCollapsed ? null : effectiveMode === 'split' ? (
                        <div className="flex" data-diff-split>
                          <div className="w-1/2 min-w-0 overflow-x-auto border-r border-border">
                            {splitRows.map((row, index) => (
                              <SplitCell
                                key={`${key}:old:${index}`}
                                line={row.old}
                                side="old"
                                html={
                                  row.old && row.old.type !== 'added'
                                    ? (highlighted[key] ?? [])[hunk.lines.indexOf(row.old)]
                                    : undefined
                                }
                              />
                            ))}
                          </div>
                          <div className="w-1/2 min-w-0 overflow-x-auto">
                            {splitRows.map((row, index) => (
                              <SplitCell
                                key={`${key}:new:${index}`}
                                line={row.new}
                                side="new"
                                html={
                                  row.new && row.new.type !== 'removed'
                                    ? (highlighted[key] ?? [])[hunk.lines.indexOf(row.new)]
                                    : undefined
                                }
                              />
                            ))}
                          </div>
                        </div>
                      ) : (
                        <div className="overflow-x-auto" data-diff-unified>
                          {hunk.lines.map((line, index) => (
                            <UnifiedRow
                              key={`${key}:line:${index}`}
                              line={line}
                              html={(highlighted[key] ?? [])[index]}
                            />
                          ))}
                        </div>
                      )}
                    </div>
                  );
                })}

                {selected.hunks.length > MAX_RENDERED_HUNKS && (
                  <p className="px-4 pt-2 text-xs text-muted-foreground sm:px-5">
                    Showing the first {MAX_RENDERED_HUNKS} of {selected.hunks.length} hunks.
                  </p>
                )}
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
