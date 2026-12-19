'use client';

import { useEffect, useMemo, useRef, useState, type KeyboardEvent, type RefObject } from 'react';
import { useRouter } from 'next/navigation';
import { CornerDownLeft, FileText, Search, X } from 'lucide-react';

import { DOC_BY_SLUG, DOC_ORDER, DOC_SECTIONS } from '@/lib/docs-content';
import { useFocusTrap } from './use-focus-trap';

interface Result {
  slug: string;
  title: string;
  description: string;
  snippet: string;
  href: string;
}

/** Wraps every case-insensitive occurrence of the query in a tinted mark. */
function Highlight({ text, query }: { text: string; query: string }) {
  const q = query.trim();
  if (!q) return <>{text}</>;
  const escaped = q.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const parts = text.split(new RegExp(`(${escaped})`, 'ig'));
  return (
    <>
      {parts.map((part, index) =>
        part.toLowerCase() === q.toLowerCase() ? (
          <mark
            key={index}
            className="rounded bg-[var(--docs-accent-soft)] px-0.5 text-foreground"
          >
            {part}
          </mark>
        ) : (
          part
        ),
      )}
    </>
  );
}

/**
 * Global documentation search palette.
 *
 * Searches titles, descriptions and body text locally (the docs are static,
 * so there is no index to fetch). Open with the header search field,
 * Cmd/Ctrl+K, or `/`. Arrow keys move, Enter opens, Esc closes.
 */
export function DocsSearch({
  open,
  onClose,
  returnFocus,
}: {
  open: boolean;
  onClose: () => void;
  returnFocus?: RefObject<HTMLElement | null>;
}) {
  const router = useRouter();
  const dialogRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const listRef = useRef<HTMLUListElement>(null);
  const [query, setQuery] = useState('');
  const [index, setIndex] = useState(0);
  useFocusTrap(dialogRef, open, { initialFocus: inputRef, returnFocus });

  const sectionOf = useMemo(() => {
    const map = new Map<string, string>();
    for (const section of DOC_SECTIONS) {
      for (const slug of section.slugs) map.set(slug, section.title);
    }
    return map;
  }, []);

  const results = useMemo<Result[]>(() => {
    const q = query.trim().toLowerCase();
    const toResult = (slug: string, snippet: string): Result => {
      const doc = DOC_BY_SLUG[slug];
      return {
        slug,
        title: doc.title,
        description: doc.description,
        snippet,
        href: slug === 'intro' ? '/docs' : `/docs/${slug}`,
      };
    };
    if (!q) {
      return DOC_ORDER.map((slug) => toResult(slug, DOC_BY_SLUG[slug].description));
    }
    const scored: { result: Result; score: number }[] = [];
    for (const slug of DOC_ORDER) {
      const doc = DOC_BY_SLUG[slug];
      let score = 0;
      if (doc.title.toLowerCase().includes(q)) score += 3;
      if (doc.description.toLowerCase().includes(q)) score += 2;
      const at = doc.content.toLowerCase().indexOf(q);
      if (at >= 0) score += 1;
      if (score === 0) continue;
      const snippet =
        at >= 0
          ? doc.content
              .slice(Math.max(0, at - 60), at + q.length + 90)
              .replace(/\s+/g, ' ')
              .replace(/[#>*`]/g, '')
              .trim()
          : doc.description;
      scored.push({ result: toResult(slug, snippet), score });
    }
    return scored.sort((a, b) => b.score - a.score).map((entry) => entry.result);
  }, [query]);

  useEffect(() => {
    if (!open) return;
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    if (window.matchMedia('(pointer: fine)').matches) {
      inputRef.current?.focus();
    }
    return () => {
      document.body.style.overflow = previousOverflow;
    };
  }, [open]);

  useEffect(() => {
    listRef.current
      ?.querySelector<HTMLElement>(`[data-result-index="${index}"]`)
      ?.scrollIntoView({ block: 'nearest' });
  }, [index]);

  if (!open) return null;

  const navigate = (href: string) => {
    onClose();
    router.push(href);
  };

  const onKeyDown = (event: React.KeyboardEvent) => {
    // Escape is handled once, at the dialog container, so it also works
    // after focus moves to a result.
    if (event.key === 'ArrowDown') {
      event.preventDefault();
      setIndex((current) => Math.min(current + 1, results.length - 1));
    } else if (event.key === 'ArrowUp') {
      event.preventDefault();
      setIndex((current) => Math.max(current - 1, 0));
    } else if (event.key === 'Enter') {
      event.preventDefault();
      const result = results[index];
      if (result) navigate(result.href);
    }
  };

  return (
    <div
      className="fixed inset-0 z-[70] flex items-start justify-center px-4 pt-[12dvh]"
      role="dialog"
      aria-modal="true"
      aria-label="Search documentation"
    >
      <button
        type="button"
        aria-label="Close search"
        onClick={onClose}
        className="absolute inset-0 cursor-default bg-foreground/40 backdrop-blur-[2px]"
      />
      <div
        ref={dialogRef}
        tabIndex={-1}
        onKeyDown={(event: KeyboardEvent) => {
          if (event.key === 'Escape') {
            event.preventDefault();
            event.stopPropagation();
            onClose();
          }
        }}
        className="relative w-full max-w-[560px] overflow-hidden rounded-2xl border border-border bg-card shadow-2xl focus:outline-none"
      >
        <div className="flex items-center gap-2 border-b border-border px-4">
          <Search size={16} className="shrink-0 text-muted-foreground" aria-hidden="true" />
          <label htmlFor="docs-search-palette" className="sr-only">
            Search documentation
          </label>
          <input
            id="docs-search-palette"
            ref={inputRef}
            type="search"
            name="docs-q"
            autoComplete="off"
            spellCheck={false}
            value={query}
            onChange={(event) => {
              setQuery(event.target.value);
              setIndex(0);
            }}
            onKeyDown={onKeyDown}
            placeholder="Search docs…"
            className="h-12 w-full bg-transparent text-[15px] text-foreground placeholder:text-muted-foreground focus:outline-none"
          />
          <kbd className="hidden shrink-0 rounded border border-border bg-muted px-1.5 py-0.5 font-mono text-[11px] text-muted-foreground sm:block">
            ESC
          </kbd>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close search"
            className="docs-focus inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-[var(--docs-hover)] hover:text-foreground active:bg-[var(--docs-accent-soft)]"
          >
            <X size={15} aria-hidden="true" />
          </button>
        </div>

        <ul
          ref={listRef}
          role="listbox"
          aria-label="Search results"
          className="max-h-[46dvh] divide-y divide-border overflow-y-auto overscroll-contain"
        >
          {results.map((result, i) => (
            <li key={result.slug} role="option" aria-selected={i === index}>
              <button
                type="button"
                data-result-index={i}
                onClick={() => navigate(result.href)}
                onMouseEnter={() => setIndex(i)}
                className={`docs-focus flex w-full items-start gap-2.5 px-4 py-3 text-left transition-colors [&:focus-visible]:-outline-offset-2 ${
                  i === index ? 'bg-[var(--docs-accent-soft)]' : 'hover:bg-[var(--docs-hover)] active:bg-[var(--docs-accent-soft)]'
                }`}
              >
                <FileText size={15} className="mt-0.5 shrink-0 text-brand" aria-hidden="true" />
                <span className="min-w-0 flex-1">
                  <span className="flex flex-wrap items-baseline gap-x-2">
                    <span className="font-medium text-foreground">
                      <Highlight text={result.title} query={query} />
                    </span>
                    <span className="text-[11px] uppercase tracking-wide text-muted-foreground">
                      {sectionOf.get(result.slug)}
                    </span>
                  </span>
                  <span className="mt-0.5 line-clamp-2 block text-[13px] leading-snug text-muted-foreground">
                    <Highlight text={result.snippet} query={query} />
                  </span>
                </span>
                {i === index ? (
                  <CornerDownLeft size={14} className="mt-1 shrink-0 text-brand" aria-hidden="true" />
                ) : null}
              </button>
            </li>
          ))}
          {results.length === 0 ? (
            <li className="px-4 py-8 text-center text-sm text-muted-foreground" role="status">
              No results for “{query}”. Try a different phrase.
            </li>
          ) : null}
        </ul>

        <div className="flex items-center gap-4 border-t border-border px-4 py-2 text-[11px] text-muted-foreground">
          <span><kbd className="rounded border border-border bg-muted px-1 font-mono text-muted-foreground">↑↓</kbd> navigate</span>
          <span><kbd className="rounded border border-border bg-muted px-1 font-mono text-muted-foreground">↵</kbd> open</span>
          <span><kbd className="rounded border border-border bg-muted px-1 font-mono text-muted-foreground">esc</kbd> close</span>
        </div>
      </div>
    </div>
  );
}
