import type { DiffFile, DiffLine } from '@/lib/api';

/**
 * Pure helpers for the structured diff viewer.
 *
 * The backend already parses git output into `StructuredDiff`; the frontend
 * never sees raw diff text and never shells out to git. Everything here is
 * deterministic and side-effect free so it can be unit tested without a DOM.
 */

export type DiffViewMode = 'unified' | 'split';

export const DIFF_VIEW_STORAGE_KEY = 'revora-diff-view';
export const SPLIT_MIN_WIDTH = 768;

export interface StorageLike {
  getItem(key: string): string | null;
  setItem(key: string, value: string): void;
}

export function parseViewMode(raw: unknown): DiffViewMode {
  return raw === 'split' ? 'split' : 'unified';
}

/** Read the remembered mode; anything unexpected falls back to unified. */
export function readStoredViewMode(storage?: StorageLike | null): DiffViewMode {
  if (!storage) return 'unified';
  try {
    return parseViewMode(storage.getItem(DIFF_VIEW_STORAGE_KEY));
  } catch {
    return 'unified';
  }
}

/** Persist the mode; storage failures (private mode, quota) are non-fatal. */
export function persistViewMode(mode: DiffViewMode, storage?: StorageLike | null): void {
  if (!storage) return;
  try {
    storage.setItem(DIFF_VIEW_STORAGE_KEY, mode);
  } catch {
    // Ignore — the preference is a convenience, not required for rendering.
  }
}

/**
 * Split view needs two readable columns. Below 768 px the viewer always uses
 * the unified renderer even if split was remembered.
 */
export function resolveViewMode(preferred: DiffViewMode, viewportWidth: number): DiffViewMode {
  if (preferred === 'split' && viewportWidth >= SPLIT_MIN_WIDTH) return 'split';
  return 'unified';
}

export interface SplitRow {
  old: DiffLine | null;
  new: DiffLine | null;
}

/**
 * Align a hunk into old/new columns.
 *
 * A run of removed lines is paired row-by-row with the run of added lines that
 * follows it (the usual red/green side-by-side layout). Leftover lines on
 * either side become single-sided rows. Context lines occupy the same row on
 * both sides so their line numbers stay aligned.
 */
export function alignHunkForSplit(lines: DiffLine[]): SplitRow[] {
  const rows: SplitRow[] = [];
  let index = 0;

  while (index < lines.length) {
    const line = lines[index];

    if (line.type === 'removed') {
      const removed: DiffLine[] = [];
      while (index < lines.length && lines[index].type === 'removed') {
        removed.push(lines[index]);
        index += 1;
      }
      const added: DiffLine[] = [];
      while (index < lines.length && lines[index].type === 'added') {
        added.push(lines[index]);
        index += 1;
      }
      const count = Math.max(removed.length, added.length);
      for (let i = 0; i < count; i += 1) {
        rows.push({ old: removed[i] ?? null, new: added[i] ?? null });
      }
      continue;
    }

    if (line.type === 'added') {
      rows.push({ old: null, new: line });
      index += 1;
      continue;
    }

    if (line.type === 'context') {
      rows.push({ old: line, new: line });
    } else {
      rows.push({ old: null, new: null });
    }
    index += 1;
  }

  return rows;
}

export function fileStatusLabel(file: DiffFile): string {
  if (file.binary || file.status === 'binary') return 'Binary';
  switch (file.status) {
    case 'added':
      return 'Added';
    case 'modified':
      return 'Modified';
    case 'deleted':
      return 'Deleted';
    case 'renamed':
      return 'Renamed';
    case 'copied':
      return 'Copied';
    case 'untracked':
      return 'Untracked';
    case 'unchanged':
      return 'Unchanged';
    default:
      return 'Modified';
  }
}

/** Theme-token badge classes; no hardcoded palette values. */
export function fileStatusTone(file: DiffFile): string {
  if (file.binary || file.status === 'binary') {
    return 'border-border bg-surface-3 text-muted-foreground';
  }
  switch (file.status) {
    case 'added':
    case 'untracked':
      return 'border-success/30 bg-success/10 text-success';
    case 'deleted':
      return 'border-error/30 bg-error/10 text-error';
    case 'renamed':
    case 'copied':
      return 'border-warning/30 bg-warning/15 text-warning';
    default:
      return 'border-brand/40 bg-brand/10 text-brand';
  }
}

export function fileDisplayPath(file: DiffFile): string {
  return file.new_path ?? file.path ?? file.old_path ?? 'unknown';
}

export function isRenamedFile(file: DiffFile): boolean {
  return (
    file.status === 'renamed' &&
    Boolean(file.old_path) &&
    Boolean(file.new_path) &&
    file.old_path !== file.new_path
  );
}

/** Widths for the +/− mini bar, as percentages that always total 100. */
export function statBarWidths(insertions: number, deletions: number): {
  added: number;
  removed: number;
} {
  const total = Math.max(insertions, 0) + Math.max(deletions, 0);
  if (total === 0) return { added: 0, removed: 0 };
  const added = Math.round((Math.max(insertions, 0) / total) * 100);
  return { added, removed: 100 - added };
}

const LANGUAGE_BY_EXTENSION: Record<string, string> = {
  ts: 'typescript',
  tsx: 'typescript',
  mts: 'typescript',
  cts: 'typescript',
  js: 'javascript',
  jsx: 'javascript',
  mjs: 'javascript',
  cjs: 'javascript',
  py: 'python',
  rb: 'ruby',
  php: 'php',
  go: 'go',
  rs: 'rust',
  java: 'java',
  kt: 'kotlin',
  kts: 'kotlin',
  swift: 'swift',
  scala: 'scala',
  cs: 'csharp',
  c: 'c',
  h: 'c',
  cc: 'cpp',
  cpp: 'cpp',
  hpp: 'cpp',
  sh: 'shell',
  bash: 'shell',
  zsh: 'shell',
  ps1: 'powershell',
  json: 'json',
  yml: 'yaml',
  yaml: 'yaml',
  xml: 'xml',
  html: 'html',
  htm: 'html',
  css: 'css',
  scss: 'scss',
  less: 'less',
  sql: 'sql',
  gql: 'graphql',
  graphql: 'graphql',
  md: 'markdown',
  markdown: 'markdown',
  ini: 'ini',
  toml: 'toml',
};

const KNOWN_LANGUAGES = new Set(Object.values(LANGUAGE_BY_EXTENSION));

/** Monaco language id for a file, falling back to plaintext. */
export function diffLanguage(file: DiffFile): string {
  const declared = (file.language ?? '').toLowerCase().trim();
  if (declared && KNOWN_LANGUAGES.has(declared)) return declared;

  const name = file.new_path ?? file.path ?? file.old_path ?? '';
  const base = name.split('/').pop() ?? name;
  if (/^dockerfile$/i.test(base)) return 'dockerfile';
  const extension = base.includes('.') ? base.split('.').pop()!.toLowerCase() : '';
  return LANGUAGE_BY_EXTENSION[extension] ?? 'plaintext';
}
