/**
 * Heading extraction for the in-app docs.
 *
 * Article headings get stable, GitHub-style ids from their text via
 * slugifyHeading; the table of contents derives the same ids from the raw
 * markdown so links and scroll-spy agree with the rendered article.
 */
export interface DocHeading {
  level: 2 | 3 | 4;
  text: string;
  id: string;
  /** 1-based line in the markdown source (the AST keeps the same position). */
  line: number;
}

export function slugifyHeading(text: string): string {
  return text
    .trim()
    .toLowerCase()
    .replace(/[^\w\s-]/g, '')
    .replace(/\s+/g, '-')
    .replace(/-{2,}/g, '-')
    .replace(/^-+|-+$/g, '');
}

function stripInlineMarkdown(text: string): string {
  return text
    .replace(/\[([^\]]+)\]\([^)]*\)/g, '$1')
    .replace(/[*_`]/g, '')
    .trim();
}

export function extractHeadings(content: string): DocHeading[] {
  const headings: DocHeading[] = [];
  const seen = new Map<string, number>();

  content.split('\n').forEach((lineText, index) => {
    const match = /^(#{2,4})\s+(.+?)\s*#*\s*$/.exec(lineText.trim());
    if (!match) return;
    const level = (match[1].length === 2 ? 2 : match[1].length === 3 ? 3 : 4) as 2 | 3 | 4;
    const text = stripInlineMarkdown(match[2]);
    const base = slugifyHeading(text) || 'section';
    const count = seen.get(base) ?? 0;
    seen.set(base, count + 1);
    headings.push({
      level,
      text,
      id: count === 0 ? base : `${base}-${count}`,
      line: index + 1,
    });
  });

  return headings;
}
