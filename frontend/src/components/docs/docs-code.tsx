'use client';

import { useState, type ComponentPropsWithoutRef, type ReactElement, type ReactNode } from 'react';
import { Check, Copy } from 'lucide-react';

/**
 * Lightweight syntax colouring for documentation code blocks.
 *
 * A tiny line tokenizer (no editor dependency): comments muted italic, the
 * leading command (or config key) in the strongest ink, flags in accent blue,
 * quoted strings in teal, paths/URLs in amber, numbers in violet. Every kind
 * maps to a `--docs-tok-*` token (light + dark values in globals.css) so the
 * block never carries a literal colour.
 */
type TokenKind = 'base' | 'comment' | 'command' | 'string' | 'path' | 'flag' | 'number' | 'key';

const KIND_CLASS: Record<TokenKind, string> = {
  base: '',
  comment: 'italic text-[var(--docs-tok-comment)]',
  command: 'font-semibold text-[var(--docs-tok-command)]',
  string: 'text-[var(--docs-tok-string)]',
  path: 'text-[var(--docs-tok-path)]',
  flag: 'text-[var(--docs-tok-flag)]',
  number: 'text-[var(--docs-tok-number)]',
  key: 'font-semibold text-[var(--docs-tok-command)]',
};

interface Segment {
  text: string;
  kind: TokenKind;
}

const TOKEN_RE =
  /(https?:\/\/[^\s"']+)|("(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*')|(--[A-Za-z][\w-]*|-[A-Za-z]+\b)|(\$\{[^}]+\}|\$[A-Za-z_][\w]*|%[A-Za-z_]+%)|(\b\d+(?:\.\d+)?\b)|((?:[\w.~@%+=:-]+\/)+[\w./~%+=:-]*)/g;

function tokenizeRest(line: string): Segment[] {
  const segments: Segment[] = [];
  let last = 0;
  let match: RegExpExecArray | null;
  TOKEN_RE.lastIndex = 0;
  while ((match = TOKEN_RE.exec(line)) !== null) {
    if (match.index > last) {
      segments.push({ text: line.slice(last, match.index), kind: 'base' });
    }
    const [whole, url, str, flag, variable, number, path] = match;
    const kind: TokenKind = url
      ? 'path'
      : str
        ? 'string'
        : flag || variable
          ? 'flag'
          : number
            ? 'number'
            : path
              ? 'path'
              : 'base';
    segments.push({ text: whole, kind });
    last = match.index + whole.length;
  }
  if (last < line.length) segments.push({ text: line.slice(last), kind: 'base' });
  return segments;
}

function tokenizeLine(rawLine: string): Segment[] {
  const trimmed = rawLine.trimStart();
  const indent = rawLine.slice(0, rawLine.length - trimmed.length);
  const segments: Segment[] = indent ? [{ text: indent, kind: 'base' }] : [];

  // Whole-line comments (# … or // …), and ini ; comments.
  if (trimmed.startsWith('#') || trimmed.startsWith('//') || trimmed.startsWith(';')) {
    segments.push({ text: trimmed, kind: 'comment' });
    return segments;
  }

  // Trailing comments: a # or // preceded by whitespace (never inside a URL).
  let end = trimmed.length;
  let comment = '';
  const hashAt = trimmed.search(/\s#/);
  const slashAt = trimmed.search(/\s\/\//);
  const candidates = [hashAt, slashAt].filter((at) => at >= 0);
  if (candidates.length > 0) {
    const at = Math.min(...candidates);
    end = at + 1;
    comment = trimmed.slice(at + 1);
  }

  const body = trimmed.slice(0, end);
  // Config line: key = value / key=value -> the key gets its own colour.
  const eqAt = body.indexOf('=');
  const firstSpace = body.search(/\s/);
  if (eqAt > 0 && (firstSpace === -1 || eqAt < firstSpace)) {
    segments.push({ text: body.slice(0, eqAt), kind: 'key' });
    segments.push(...tokenizeRest(body.slice(eqAt)));
  } else {
    const firstWord = /^(\S+)([\s\S]*)$/.exec(body);
    if (firstWord) {
      const [, head, rest] = firstWord;
      const headKind: TokenKind =
        head.startsWith('[') || /^(export|set|if|then|else|fi|for|while|do|done|function|return|source)$/.test(head)
          ? 'command'
          : 'command';
      segments.push({ text: head, kind: headKind });
      segments.push(...tokenizeRest(rest));
    } else if (body) {
      segments.push(...tokenizeRest(body));
    }
  }

  if (comment) segments.push({ text: comment, kind: 'comment' });
  return segments;
}

export function highlightCode(code: string): Segment[][] {
  return code.split('\n').map(tokenizeLine);
}

function textOf(node: ReactNode): string {
  if (node === null || node === undefined || typeof node === 'boolean') return '';
  if (typeof node === 'string' || typeof node === 'number') return String(node);
  if (Array.isArray(node)) return node.map(textOf).join('');
  if (typeof node === 'object' && 'props' in (node as ReactElement)) {
    return textOf((node as ReactElement<{ children?: ReactNode }>).props.children);
  }
  return '';
}

/** Fenced code block: language pill, copy button, tokenised source. */
export function CodeBlock({
  children,
  variant,
}: ComponentPropsWithoutRef<'pre'> & { variant?: number }) {
  const [copied, setCopied] = useState(false);
  const codeElement =
    typeof children === 'object' && children !== null && 'props' in (children as ReactElement)
      ? (children as ReactElement<{ className?: string; children?: ReactNode }>)
      : null;
  const language =
    /language-(\S+)/.exec(codeElement?.props.className ?? '')?.[1]?.toUpperCase() ?? 'TEXT';
  const code = textOf(codeElement?.props.children).replace(/\n$/, '');
  const lines = highlightCode(code);
  // A per-block name keeps the scrollable regions distinct for assistive tech
  // (the page can hold many code blocks) and tells the reader which one.
  // The region name is derived from the block itself (language + hash) so it
  // is unique across the page (axe landmark-unique) and stable across
  // re-renders, unlike a render-time counter.
  let hash = 0;
  for (let i = 0; i < code.length; i++) hash = (hash * 31 + code.charCodeAt(i)) | 0;
  const regionLabel = `${language.toLowerCase()} code snippet ${(hash >>> 0).toString(36)}${variant && variant > 1 ? ` copy ${variant}` : ''}`;

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(code);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1600);
    } catch {
      // Clipboard needs a secure context; the code stays selectable.
    }
  };

  return (
    <div className="not-prose group relative my-5 overflow-hidden rounded-2xl border border-border bg-[var(--docs-code-bg)] shadow-sm">
      <div className="flex items-center justify-between border-b border-border bg-[var(--docs-code-header)] px-3.5 py-2">
        <span className="rounded-md bg-[var(--docs-accent-soft)] px-1.5 py-0.5 font-mono text-[11px] font-semibold uppercase tracking-[0.14em] text-brand">
          {language}
        </span>
        <button
          type="button"
          onClick={copy}
          className="docs-focus inline-flex items-center gap-1.5 rounded-md px-2 py-1 text-[11px] font-medium text-muted-foreground transition-colors duration-150 hover:bg-[var(--docs-hover)] hover:text-foreground active:bg-[var(--docs-accent-soft)] active:translate-y-px"
        >
          {copied ? (
            <Check size={12} className="text-[var(--docs-tok-string)]" aria-hidden="true" />
          ) : (
            <Copy size={12} aria-hidden="true" />
          )}
          {copied ? 'Copied!' : 'Copy'}
          <span aria-live="polite" className="sr-only">
            {copied ? 'Code copied to clipboard' : ''}
          </span>
        </button>
      </div>
      <pre
        tabIndex={0}
        role="region"
        aria-label={regionLabel}
        className="docs-focus my-0 overflow-x-auto px-4 py-3 text-[13px] leading-relaxed text-[var(--docs-code-fg)] focus-visible:-outline-offset-2"
      >
        <code>
          {lines.map((line, lineIndex) => (
            <span key={lineIndex} className="block">
              {line.length === 0
                ? ' '
                : line.map((segment, segmentIndex) => (
                    <span key={segmentIndex} className={KIND_CLASS[segment.kind] || undefined}>
                      {segment.text}
                    </span>
                  ))}
            </span>
          ))}
        </code>
      </pre>
    </div>
  );
}

/** Inline code chip: accent-tinted surface with a hover/active shift. */
export function InlineCode({ children, ...props }: ComponentPropsWithoutRef<'code'>) {
  return (
    <code
      {...props}
      className="not-prose rounded-md border border-border bg-[var(--docs-surface-2)] px-1.5 py-0.5 font-mono text-[0.85em] font-medium text-[var(--docs-code-fg)] transition-colors duration-150 hover:border-brand hover:bg-[var(--docs-accent-soft)]"
    >
      {children}
    </code>
  );
}
