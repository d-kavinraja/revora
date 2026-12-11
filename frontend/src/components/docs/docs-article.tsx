'use client';

import {
  cloneElement,
  isValidElement,
  useState,
  type ComponentPropsWithoutRef,
  type ReactNode,
} from 'react';
import Link from 'next/link';
import { AlertTriangle, Check, Copy, Info, Lightbulb, ShieldAlert } from 'lucide-react';
import { FaGithub } from 'react-icons/fa6';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';

import { DOC_BY_SLUG, DOC_ORDER, DOC_SECTIONS, type DocEntry } from '@/lib/docs-content';
import { extractHeadings, slugifyHeading } from '@/lib/docs-toc';
import { REVORA } from '@/lib/site';
import { CodeBlock, InlineCode } from './docs-code';
import { DocsToc } from './docs-toc';

function textOf(node: ReactNode): string {
  if (node === null || node === undefined || typeof node === 'boolean') return '';
  if (typeof node === 'string' || typeof node === 'number') return String(node);
  if (Array.isArray(node)) return node.map(textOf).join('');
  if (isValidElement(node)) {
    return textOf((node.props as { children?: ReactNode }).children);
  }
  return '';
}

const CALLOUTS = {
  note: { label: 'Note', icon: Info, classes: 'border-sky-500 bg-sky-500/[0.06] text-sky-900 dark:text-sky-100' },
  tip: { label: 'Tip', icon: Lightbulb, classes: 'border-emerald-500 bg-emerald-500/[0.06] text-emerald-900 dark:text-emerald-100' },
  warning: { label: 'Warning', icon: AlertTriangle, classes: 'border-amber-500 bg-amber-500/[0.08] text-amber-900 dark:text-amber-100' },
  important: { label: 'Important', icon: ShieldAlert, classes: 'border-brand bg-brand/[0.06] text-foreground' },
  info: { label: 'Info', icon: Info, classes: 'border-sky-500 bg-sky-500/[0.06] text-sky-900 dark:text-sky-100' },
} as const;

type CalloutKind = keyof typeof CALLOUTS;

/** GitHub-style callouts ([!NOTE] etc.) plus plain quoted notes. */
function Callout({ children }: ComponentPropsWithoutRef<'blockquote'>) {
  const raw = textOf(children).trim();
  const marker = /^\[!(NOTE|TIP|WARNING|IMPORTANT|INFO)\]/i.exec(raw);
  const kind: CalloutKind = marker
    ? (marker[1].toLowerCase() as CalloutKind)
    : 'note';
  const style = CALLOUTS[kind];
  const Icon = style.icon;
  // Strip the marker from the first paragraph by re-rendering children with
  // the marker text removed from the flattened first text node is complex;
  // instead the marker paragraph is replaced by the styled label row.
  const rendered = marker
    ? stripMarker(children)
    : children;

  return (
    <blockquote
      className={`my-6 rounded-r-2xl border-l-[3px] px-4 py-3 not-italic ${style.classes} [&>p]:m-0`}
    >
      <span className="mb-1 flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-[0.14em]">
        <Icon size={13} aria-hidden="true" />
        {style.label}
      </span>
      {rendered}
    </blockquote>
  );
}

function stripMarker(children: ReactNode): ReactNode {
  // Remove the leading [!KIND] token from the first text node found.
  let stripped = false;
  const visit = (node: ReactNode): ReactNode => {
    if (stripped) return node;
    if (typeof node === 'string') {
      const next = node.replace(/^\s*\[!(NOTE|TIP|WARNING|IMPORTANT|INFO)\]\s*/i, '');
      if (next !== node) stripped = true;
      return next;
    }
    if (Array.isArray(node)) return node.map(visit);
    if (isValidElement(node)) {
      const props = node.props as { children?: ReactNode };
      return cloneElement(node, undefined, visit(props.children));
    }
    return node;
  };
  return visit(children);
}

function ArticleActions({ doc }: { doc: DocEntry }) {
  const [copied, setCopied] = useState(false);
  const markdown = `# ${doc.title}\n\n${doc.content}`;
  const editHref = `${REVORA.github.blob}/frontend/src/content/docs/${doc.slug}.md`;

  const copyMarkdown = async () => {
    try {
      await navigator.clipboard.writeText(markdown);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1800);
    } catch {
      // Clipboard unavailable; the buttons remain the only action taken.
    }
  };

  const pill =
    'inline-flex items-center gap-1.5 rounded-lg border border-border bg-card px-3 py-1.5 text-xs font-medium text-foreground transition-colors duration-150 hover:border-brand/40 hover:bg-muted active:translate-y-px focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand/60';

  return (
    <div className="mt-5 flex flex-wrap items-center gap-2">
      <button type="button" onClick={copyMarkdown} className={pill}>
        {copied ? (
          <Check size={13} className="text-emerald-500" aria-hidden="true" />
        ) : (
          <Copy size={13} aria-hidden="true" />
        )}
        {copied ? 'Copied' : 'Copy Markdown'}
        <span aria-live="polite" className="sr-only">
          {copied ? 'Markdown copied to clipboard' : ''}
        </span>
      </button>
      <a href={editHref} target="_blank" rel="noopener noreferrer" className={pill}>
        <FaGithub size={13} aria-hidden="true" />
        Edit on GitHub
      </a>
    </div>
  );
}

/**
 * One documentation article: breadcrumb, title and lede, action pills,
 * prose with stable heading anchors and copyable code, a right-hand table
 * of contents on wide screens, and previous/next navigation.
 */
export function DocsArticle({ doc }: { doc: DocEntry }) {
  const headings = extractHeadings(doc.content);
  // Pure lookup: every heading id is precomputed from the source line, so a
  // child re-render (StrictMode, ReactMarkdown) can never advance a counter
  // and produce a `-1` suffix that differs from the server HTML.
  const idByLine = new Map(headings.map((heading) => [heading.line, heading.id]));
  const index = DOC_ORDER.indexOf(doc.slug);
  const previous = index > 0 ? DOC_BY_SLUG[DOC_ORDER[index - 1]] : null;
  const next =
    index >= 0 && index < DOC_ORDER.length - 1
      ? DOC_BY_SLUG[DOC_ORDER[index + 1]]
      : null;
  const section = DOC_SECTIONS.find((item) => item.slugs.includes(doc.slug));

  const heading = (level: 2 | 3 | 4) =>
    function Heading({
      children,
      node,
      ...props
    }: ComponentPropsWithoutRef<'h2'> & {
      node?: { position?: { start?: { line?: number } } };
    }) {
      const Tag = `h${level}` as const;
      const line = node?.position?.start?.line;
      const id =
        (line !== undefined ? idByLine.get(line) : undefined) ??
        slugifyHeading(textOf(children)) ??
        'section';
      return (
        <Tag id={id} {...props} className="group scroll-mt-24">
          {children}
          <a
            href={`#${id}`}
            aria-label={`Link to “${textOf(children).trim()}”`}
            className="ml-2 font-normal text-muted-foreground opacity-0 transition-opacity hover:text-brand focus-visible:opacity-100 group-hover:opacity-100"
          >
            #
          </a>
        </Tag>
      );
    };

  return (
    <div className="grid gap-10 xl:grid-cols-[minmax(0,1fr)_13.75rem]">
      <article className="min-w-0 max-w-[72ch]">
        <nav aria-label="Breadcrumb" className="text-[13px] text-muted-foreground">
          <Link href="/docs" className="transition-colors duration-150 hover:text-foreground">
            Docs
          </Link>
          {section ? (
            <>
              <span aria-hidden="true" className="mx-1.5 text-border">/</span>
              <span>{section.title}</span>
            </>
          ) : null}
          <span aria-hidden="true" className="mx-1.5 text-border">/</span>
          <span aria-current="page" className="text-foreground">
            {doc.title}
          </span>
        </nav>

        <h1 className="mt-3 text-balance font-heading text-[32px] font-semibold leading-tight tracking-tight text-[#0d47a1] sm:text-4xl dark:text-[#e3f2fd]">
          {doc.title}
        </h1>
        {doc.description ? (
          <p className="mt-3 text-pretty text-[17px] leading-relaxed text-muted-foreground">
            {doc.description}
          </p>
        ) : null}
        <ArticleActions doc={doc} />

        <div className="prose prose-slate mt-8 max-w-none dark:prose-invert prose-headings:font-heading prose-headings:font-semibold prose-headings:tracking-tight prose-headings:text-[#0d47a1] prose-h2:mt-12 prose-h2:border-t prose-h2:border-border prose-h2:pt-8 prose-h2:text-[1.4rem] prose-h3:mt-8 prose-p:font-sans prose-p:leading-7 prose-p:text-[#0f172a] prose-strong:text-foreground prose-a:font-medium prose-a:text-brand prose-a:no-underline hover:prose-a:underline prose-code:before:content-none prose-code:after:content-none prose-pre:bg-transparent prose-pre:p-0 dark:prose-headings:text-[#e3f2fd] dark:prose-p:text-[#dbeafe]">
          <ReactMarkdown
            remarkPlugins={[remarkGfm]}
            components={{
              h2: heading(2),
              h3: heading(3),
              h4: heading(4),
              pre: CodeBlock,
              code: InlineCode,
              blockquote: Callout,
              table: ({ children }) => (
                <div
                  tabIndex={0}
                  role="region"
                  aria-label="Data table"
                  className="not-prose my-6 w-full overflow-x-auto rounded-xl border border-border bg-white focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand/60 dark:bg-[#0b2447]"
                >
                  <table className="w-full table-auto border-collapse text-left text-[13.5px] leading-relaxed">
                    {children}
                  </table>
                </div>
              ),
              thead: ({ children }) => (
                <thead className="border-b border-border bg-[#bbdefb] text-xs font-semibold uppercase tracking-wider text-[#0d47a1] dark:bg-[#103260] dark:text-[#e3f2fd]">
                  {children}
                </thead>
              ),
              tbody: ({ children }) => (
                <tbody className="[&>tr]:border-b [&>tr]:border-border/70 [&>tr]:transition-colors [&>tr]:duration-150 [&>tr:last-child]:border-b-0 [&>tr:nth-child(even)]:bg-[#e3f2fd]/60 [&>tr:hover]:bg-[var(--brand)]/[0.06] dark:[&>tr:nth-child(even)]:bg-white/[0.03]">
                  {children}
                </tbody>
              ),
              th: ({ children, ...props }) => (
                <th {...props} className="px-4 py-3 text-left align-top">
                  {children}
                </th>
              ),
              td: ({ children, ...props }) => (
                <td {...props} className="px-4 py-3 align-top">
                  {children}
                </td>
              ),
              a: ({ href, children }) => {
                const target = href ?? '';
                if (target.startsWith('/')) return <Link href={target}>{children}</Link>;
                if (target.startsWith('#')) return <a href={target}>{children}</a>;
                return (
                  <a href={target} target="_blank" rel="noopener noreferrer">
                    {children}
                  </a>
                );
              },
            }}
          >
            {doc.content}
          </ReactMarkdown>
        </div>

        <nav
          aria-label="Previous and next documentation pages"
          className="mt-14 grid gap-3 border-t border-border pt-6 sm:grid-cols-2"
        >
          {previous ? (
            <Link
              href={`/docs/${previous.slug}`}
              rel="prev"
              className="group rounded-xl border border-border bg-card p-4 transition-colors duration-150 hover:border-brand/45 hover:bg-muted/30 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand/60 dark:hover:bg-white/[0.03]"
            >
              <span className="text-[11px] font-medium uppercase tracking-wide text-muted-foreground">
                ← Previous
              </span>
              <span className="mt-1 block text-sm font-semibold text-foreground group-hover:text-brand">
                {previous.title}
              </span>
            </Link>
          ) : (
            <span />
          )}
          {next ? (
            <Link
              href={`/docs/${next.slug}`}
              rel="next"
              className="group rounded-xl border border-border bg-card p-4 text-right transition-colors duration-150 hover:border-brand/45 hover:bg-muted/30 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand/60 dark:hover:bg-white/[0.03] sm:col-start-2"
            >
              <span className="text-[11px] font-medium uppercase tracking-wide text-muted-foreground">
                Next →
              </span>
              <span className="mt-1 block text-sm font-semibold text-foreground group-hover:text-brand">
                {next.title}
              </span>
            </Link>
          ) : null}
        </nav>
      </article>

      <aside className="hidden xl:block">
        <div className="sticky top-20 max-h-[calc(100dvh-6rem)] overflow-y-auto pb-6">
          <DocsToc headings={headings} />
        </div>
      </aside>
    </div>
  );
}
