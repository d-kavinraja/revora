'use client';

import { useState, type ComponentPropsWithoutRef, type ReactElement, type ReactNode } from 'react';
import { Check, Copy } from 'lucide-react';

/**
 * Lightweight syntax colouring for documentation code blocks.
 *
 * A tiny line tokenizer (no editor dependency): comments in muted teal
 * italic, the leading command (or config key) in teal, flags/variables in
 * sky, quoted strings in emerald, paths/URLs in amber, numbers in violet.
 * Both themes are covered with explicit light/dark colour pairs.
 */
type TokenKind = 'base' | 'comment' | 'command' | 'string' | 'path' | 'flag' | 'number' | 'key';

const KIND_CLASS: Record<TokenKind, string> = {
  base: '',
  comment: 'italic text-[#1565c0] dark:text-[#a5d8ff]',
  command: 'font-semibold text-[#0d47a1] dark:text-[#e3f2fd]',
  string: 'text-emerald-700 dark:text-emerald-300',
  path: 'text-amber-700 dark:text-amber-300',
  flag: 'text-[#1976d2] dark:text-[#90caf9]',
  number: 'text-amber-700 dark:text-amber-300',
  key: 'text-[#0d47a1] dark:text-[#e3f2fd]',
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
export function CodeBlock({ children }: ComponentPropsWithoutRef<'pre'>) {
  const [copied, setCopied] = useState(false);
  const codeElement =
    typeof children === 'object' && children !== null && 'props' in (children as ReactElement)
      ? (children as ReactElement<{ className?: string; children?: ReactNode }>)
      : null;
  const language =
    /language-(\S+)/.exec(codeElement?.props.className ?? '')?.[1]?.toUpperCase() ?? 'TEXT';
  const code = textOf(codeElement?.props.children).replace(/\n$/, '');
  const lines = highlightCode(code);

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
    <div className="not-prose group relative my-5 overflow-hidden rounded-2xl border border-border bg-white shadow-sm dark:bg-[#0b2447] dark:shadow-none">
      <div className="flex items-center justify-between border-b border-border/70 bg-[#bbdefb] px-3.5 py-2 dark:bg-[#103260]">
        <span className="rounded-md bg-[#0d47a1]/10 px-1.5 py-0.5 font-mono text-[11px] font-semibold uppercase tracking-[0.14em] text-[#0d47a1] dark:bg-white/10 dark:text-[#e3f2fd]">
          {language}
        </span>
        <button
          type="button"
          onClick={copy}
          className="inline-flex items-center gap-1.5 rounded-md px-2 py-1 text-[11px] font-medium text-[#1565c0] transition-colors duration-150 hover:bg-[#0d47a1]/10 hover:text-[#0d47a1] active:translate-y-px focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand/60 dark:text-[#e3f2fd]/85 dark:hover:bg-white/10 dark:hover:text-white"
        >
          {copied ? (
            <Check size={12} className="text-emerald-500" aria-hidden="true" />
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
        aria-label="Code snippet"
        className="my-0 overflow-x-auto px-4 py-3 text-[13px] leading-relaxed text-slate-800 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-brand/60 dark:text-slate-100 [&>code]:bg-transparent [&>code]:p-0"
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

/** Inline code chip: brand-tinted surface with a hover brightening. */
export function InlineCode({ children, ...props }: ComponentPropsWithoutRef<'code'>) {
  return (
    <code
      {...props}
      className="not-prose rounded-md border border-[#90caf9] bg-[#e3f2fd] px-1.5 py-0.5 font-mono text-[0.85em] font-medium text-[#0d47a1] transition-colors duration-150 hover:bg-[#bbdefb] dark:border-[#90caf9]/40 dark:bg-[#90caf9]/15 dark:text-[#e3f2fd] dark:hover:bg-[#90caf9]/25"
    >
      {children}
    </code>
  );
}
