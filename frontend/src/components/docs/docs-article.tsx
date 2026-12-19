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

/**
 * For each fenced code block in the markdown (in order), how many earlier
 * blocks had identical content. Used to disambiguate accessible names.
 */
function codeBlockOccurrences(markdown: string): Map<number, number> {
  const counts = new Map<string, number>();
  const out = new Map<number, number>();
  // [ \t]* (not \s*) so the match starts on the fence's own line and the
  // computed source line matches the hast node position.
  const fence = /^[ \t]*(```|~~~)[^\n]*\n([\s\S]*?)^[ \t]*\1[ \t]*$/gm;
  let match: RegExpExecArray | null;
  while ((match = fence.exec(markdown)) !== null) {
    const body = match[2].replace(/\n$/, '');
    const seen = (counts.get(body) ?? 0) + 1;
    counts.set(body, seen);
    // 1-based source line of the opening fence; the hast node for the same
    // block carries this position, so no render-order cursor is needed.
    const line = markdown.slice(0, match.index).split('\n').length;
    out.set(line, seen);
  }
  return out;
}

/**
 * For each markdown pipe table (in order), the 1-based count of earlier tables
 * with the same header row. Parsed from the separator row (`| --- | --- |`)
 * that follows every GFM header line.
 */
function tableOccurrencesOf(markdown: string): Map<number, number> {
  const counts = new Map<string, number>();
  const out = new Map<number, number>();
  const lines = markdown.split('\n');
  for (let i = 0; i < lines.length - 1; i++) {
    const header = lines[i].trim();
    const sep = lines[i + 1].trim();
    if (!header.startsWith('|') || !/^\|?\s*:?-{3,}/.test(sep)) continue;
    const sig = header
      .split('|')
      .slice(1, -1)
      .map((c) => c.trim().toLowerCase())
      .join('|');
    const seen = (counts.get(sig) ?? 0) + 1;
    counts.set(sig, seen);
    // 1-based source line of the table header row.
    out.set(i + 1, seen);
  }
  return out;
}

/**
 * Accessible name for a table region from its header cells: "Table: A, B" so
 * several tables on one page never share the generic name "Data table".
 */
function tableLabel(rows: ReactNode, hast?: unknown, occurrence?: number): string {
  const headers: string[] = [];
  // Walk the rendered table tree (thead > tr > th) and take the text of each
  // header cell. Works whether the cell is a plain <th> or one rendered via
  // the `th` component override below, so the name reflects the visible
  // column heads (e.g. "Table: Path, Reads").
  const walk = (node: ReactNode): void => {
    if (node === null || node === undefined || typeof node === "boolean") return;
    if (Array.isArray(node)) {
      node.forEach(walk);
      return;
    }
    if (!isValidElement(node)) return;
    const props = node.props as { children?: ReactNode };
    if (typeof node.type === "string" && node.type === "th") {
      const text = textOf(props.children).trim();
      if (text) headers.push(text);
      return;
    }
    walk(props.children);
  };
  walk(rows);
  // Fallback for react-markdown v10: `children` is the hast-derived tree whose
  // element types may be wrapped; read the first table header row straight from
  // the hast node when the walk found nothing.
  if (headers.length === 0 && hast && typeof hast === 'object') {
    const nodes = (hast as { children?: unknown[] }).children ?? [];
    const textOfHast = (n: unknown): string => {
      if (!n || typeof n !== 'object') return '';
      const o = n as { type?: string; value?: string; tagName?: string; children?: unknown[] };
      if (o.type === 'text') return o.value ?? '';
      if (o.tagName === 'th') return (o.children ?? []).map(textOfHast).join('').trim();
      return (o.children ?? []).map(textOfHast).join('');
    };
    const thead = nodes.find((n: unknown) => (n as { tagName?: string })?.tagName === 'thead') as { children?: unknown[] } | undefined;
    const tr = thead?.children?.find((n: unknown) => (n as { tagName?: string })?.tagName === 'tr') as { children?: unknown[] } | undefined;
    const ths = tr?.children ?? [];
    for (const th of ths) {
      const t = textOfHast(th).replace(/\s+/g, ' ').trim();
      if (t) headers.push(t);
    }
  }
  const unique = [...new Set(headers)].slice(0, 3);
  const base = unique.join(', ');
  const suffix = occurrence && occurrence > 1 ? ` (table ${occurrence})` : '';
  return base ? `Table: ${base}${suffix}` : 'Table';
}

function textOf(node: ReactNode): string {
  if (node === null || node === undefined || typeof node === 'boolean') return '';
  if (typeof node === 'string' || typeof node === 'number') return String(node);
  if (Array.isArray(node)) return node.map(textOf).join('');
  if (isValidElement(node)) {
    return textOf((node.props as { children?: ReactNode }).children);
  }
  return '';
}

/**
 * 1-based source line of the document's leading `# Title`, or 0 when the body
 * opens with something else. Every content file repeats its frontmatter title
 * as that first heading; the article header already renders the title as the
 * page <h1>, so the in-body duplicate must not ship as a second <h1>.
 */
function titleHeadingLine(markdown: string): number {
  const lines = markdown.split('\n');
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i].trim();
    if (!line) continue;
    return /^#\s+\S/.test(line) ? i + 1 : 0;
  }
  return 0;
}

type HeadingProps = ComponentPropsWithoutRef<'h2'> & {
  node?: { position?: { start?: { line?: number } } };
};

/** The `#` affordance that copies a section link; visible on hover/focus. */
function HeadingAnchor({ id, children }: { id: string; children?: ReactNode }) {
  return (
    <a
      href={`#${id}`}
      aria-label={`Link to “${textOf(children).trim()}”`}
      className="docs-focus ml-2 rounded-sm font-normal text-muted-foreground opacity-0 transition-opacity hover:text-brand focus-visible:opacity-100 group-hover:opacity-100"
    >
      #
    </a>
  );
}

/**
 * Callout kinds map to the --docs-callout-* tokens (light + dark). Each kind
 * carries its own tinted paper, stronger left rule, a title ink and a body ink;
 * no Tailwind palette class or dark: override is involved.
 */
const CALLOUTS = {
  note: {
    label: 'Note',
    icon: Info,
    classes:
      '[border-left-color:var(--docs-callout-info-border)] [background-color:var(--docs-callout-info-bg)] [color:var(--docs-callout-info-text)] [--callout-title:var(--docs-callout-info-title)]',
  },
  tip: {
    label: 'Tip',
    icon: Lightbulb,
    classes:
      '[border-left-color:var(--docs-callout-tip-border)] [background-color:var(--docs-callout-tip-bg)] [color:var(--docs-callout-tip-text)] [--callout-title:var(--docs-callout-tip-title)]',
  },
  warning: {
    label: 'Warning',
    icon: AlertTriangle,
    classes:
      '[border-left-color:var(--docs-callout-warn-border)] [background-color:var(--docs-callout-warn-bg)] [color:var(--docs-callout-warn-text)] [--callout-title:var(--docs-callout-warn-title)]',
  },
  important: {
    label: 'Important',
    icon: ShieldAlert,
    classes:
      '[border-left-color:var(--docs-callout-important-border)] [background-color:var(--docs-callout-important-bg)] [color:var(--docs-callout-important-text)] [--callout-title:var(--docs-callout-important-title)]',
  },
  info: {
    label: 'Info',
    icon: Info,
    classes:
      '[border-left-color:var(--docs-callout-info-border)] [background-color:var(--docs-callout-info-bg)] [color:var(--docs-callout-info-text)] [--callout-title:var(--docs-callout-info-title)]',
  },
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
      className={`my-6 rounded-r-2xl border-l-[3px] px-4 py-3 not-italic [&>p]:m-0 [&>p]:text-[inherit] [&_strong]:font-semibold [&_a]:font-medium [&_a]:underline [&_a]:underline-offset-2 [&_a]:[color:var(--callout-title)] [&_code]:border-0 [&_code]:bg-black/5 [&_code]:[color:var(--callout-title)] dark:[&_code]:bg-white/10 ${style.classes}`}
    >
      <span className="mb-1 flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-[0.14em] [color:var(--callout-title)]">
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
    'docs-focus inline-flex items-center gap-1.5 rounded-lg border border-[var(--docs-border-strong)] bg-card px-3 py-1.5 text-xs font-medium text-foreground transition-colors duration-150 hover:border-brand hover:bg-[var(--docs-hover)] active:translate-y-px active:bg-[var(--docs-accent-soft)]';

  return (
    <div className="mt-5 flex flex-wrap items-center gap-2">
      <button type="button" onClick={copyMarkdown} className={pill}>
        {copied ? (
          <Check size={13} className="text-[var(--docs-tok-string)]" aria-hidden="true" />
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
  // Occurrence index for each fenced code block, in document order. Two
  // identical bash blocks (e.g. ./run.sh under macOS and Linux) would otherwise
  // share one accessible name; the second gets "copy 2". Pure + render-stable.
  const blockOccurrences = codeBlockOccurrences(doc.content);
  // 1-based occurrence per table, for unique accessible names on pages with
  // several identical tables (e.g. environment-variables repeats
  // "Variable, Default, Purpose").
  const tableOccurrences = tableOccurrencesOf(doc.content);

  const heading = (level: 2 | 3 | 4) =>
    function Heading({ children, node, ...props }: HeadingProps) {
      const Tag = `h${level}` as const;
      const line = node?.position?.start?.line;
      const id =
        (line !== undefined ? idByLine.get(line) : undefined) ??
        slugifyHeading(textOf(children)) ??
        'section';
      return (
        <Tag id={id} {...props} className="group scroll-mt-24">
          {children}
          <HeadingAnchor id={id}>{children}</HeadingAnchor>
        </Tag>
      );
    };

  // The document's leading `# Title` duplicates the article header, which is
  // the page's only <h1>. Any later h1 is genuine content and is demoted to a
  // section heading so the outline keeps a single top-level entry.
  const titleLine = titleHeadingLine(doc.content);
  const TitleHeading = ({ children, node, ...props }: HeadingProps) => {
    if (node?.position?.start?.line === titleLine) return null;
    const text = textOf(children).trim();
    const id = slugifyHeading(text) ?? 'section';
    return (
      <h2 id={id} {...props} className="group scroll-mt-24">
        {children}
        <HeadingAnchor id={id}>{children}</HeadingAnchor>
      </h2>
    );
  };

  return (
    <div className="grid gap-10 xl:grid-cols-[minmax(0,1fr)_13.75rem]">
      <article className="min-w-0 max-w-[72ch]">
        <nav aria-label="Breadcrumb" className="text-[13px] text-muted-foreground">
          <Link href="/docs" className="docs-focus rounded-sm transition-colors duration-150 hover:text-foreground">
            Docs
          </Link>
          {section ? (
            <>
              <span aria-hidden="true" className="mx-1.5 text-muted-foreground">/</span>
              <span>{section.title}</span>
            </>
          ) : null}
          <span aria-hidden="true" className="mx-1.5 text-muted-foreground">/</span>
          <span aria-current="page" className="text-foreground">
            {doc.title}
          </span>
        </nav>

        <h1 className="mt-3 text-balance font-heading text-[32px] font-semibold leading-tight tracking-tight text-foreground sm:text-4xl">
          {doc.title}
        </h1>
        {doc.description ? (
          <p className="mt-3 text-pretty text-[17px] leading-relaxed text-muted-foreground">
            {doc.description}
          </p>
        ) : null}
        <ArticleActions doc={doc} />

        <div className="prose mt-8 max-w-none prose-headings:font-heading prose-headings:font-semibold prose-headings:tracking-tight prose-headings:text-foreground prose-h2:mt-12 prose-h2:border-t prose-h2:border-border prose-h2:pt-8 prose-h2:text-[1.4rem] prose-h3:mt-8 prose-p:font-sans prose-p:leading-7 prose-p:text-[var(--docs-fg)] prose-li:text-[var(--docs-fg)] prose-li:marker:text-muted-foreground prose-strong:text-foreground prose-a:font-medium prose-a:text-brand prose-a:no-underline hover:prose-a:underline prose-a:visited:text-[var(--docs-accent-solid)] prose-code:before:content-none prose-code:after:content-none prose-pre:bg-transparent prose-pre:p-0 prose-hr:border-border prose-blockquote:not-italic prose-blockquote:font-normal prose-table:my-0">
          <ReactMarkdown
            remarkPlugins={[remarkGfm]}
            components={{
              h1: TitleHeading,
              h2: heading(2),
              h3: heading(3),
              h4: heading(4),
              pre: (props) => {
                const line = props.node?.position?.start?.line ?? 0;
                const occurrence = blockOccurrences.get(line) ?? 1;
                return <CodeBlock {...props} variant={occurrence} />;
              },
              code: InlineCode,
              blockquote: Callout,
              table: ({ children, node: _node }) => {
                const line = _node?.position?.start?.line ?? 0;
                const label = tableLabel(children, _node, tableOccurrences.get(line) ?? 1);
                return (
                  <div
                    tabIndex={0}
                    role="region"
                    aria-label={label}
                    className="docs-focus not-prose my-6 w-full overflow-x-auto rounded-xl border border-[var(--docs-border-strong)] bg-card"
                  >
                    <table className="w-full table-auto border-collapse text-left text-[13.5px] leading-relaxed">
                      {children}
                    </table>
                  </div>
                );
              },
              thead: ({ children }) => (
                <thead className="border-b border-border bg-[var(--docs-surface-2)] text-xs font-semibold uppercase tracking-wider text-foreground">
                  {children}
                </thead>
              ),
              tbody: ({ children }) => (
                <tbody className="[&>tr]:border-b [&>tr]:border-border [&>tr]:transition-colors [&>tr]:duration-150 [&>tr:last-child]:border-b-0 [&>tr:nth-child(even)]:bg-[var(--docs-surface-2)]/50 [&>tr:hover]:bg-[var(--docs-hover)]">
                  {children}
                </tbody>
              ),
              th: ({ children, node: _node, ...props }) => {
                void _node;
                // Some reference tables lead with a blank header cell (a label
                // column). Give it a visually hidden name so axe sees a header.
                const empty = children === null || children === undefined || children === '';
                return (
                  <th {...props} scope="col" className="px-4 py-3 text-left align-top">
                    {empty ? <span className="sr-only">Row label</span> : children}
                  </th>
                );
              },
              td: ({ children, node: _node, ...props }) => (
                void _node,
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
              className="docs-focus group rounded-xl border border-[var(--docs-border-strong)] bg-card p-4 transition-colors duration-150 hover:border-brand hover:bg-[var(--docs-hover)] active:bg-[var(--docs-accent-soft)]"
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
              className="docs-focus group rounded-xl border border-[var(--docs-border-strong)] bg-card p-4 text-right transition-colors duration-150 hover:border-brand hover:bg-[var(--docs-hover)] active:bg-[var(--docs-accent-soft)] sm:col-start-2"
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

      <aside aria-label="On this page" className="hidden xl:block">
        <div className="sticky top-20 max-h-[calc(100dvh-6rem)] overflow-y-auto pb-6">
          <DocsToc headings={headings} />
        </div>
      </aside>
    </div>
  );
}
