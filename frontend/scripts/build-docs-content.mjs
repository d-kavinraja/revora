#!/usr/bin/env node
/**
 * Builds `src/lib/docs-content.ts` from `src/content/docs/*.md`.
 *
 * The markdown files are the source of truth. This script replaces the former
 * hand-copied registry so a page cannot ship in one form and render in another.
 *
 * Usage:
 *   node scripts/build-docs-content.mjs           write the registry
 *   node scripts/build-docs-content.mjs --check   verify it is current (no write)
 *
 * Contract:
 * - Node ESM and built-in modules only; no dependencies.
 * - Deterministic: same inputs always produce byte-identical output.
 * - UTF-8 in and out, LF newlines, trailing newline.
 * - `--check` never writes; it exits 1 and lists the drift.
 * - Errors name the source file and the invalid field.
 */

import { readFileSync, readdirSync, writeFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const HERE = dirname(fileURLToPath(import.meta.url));
const ROOT = resolve(HERE, '..');
const SOURCE_DIR = join(ROOT, 'src', 'content', 'docs');
const OUTPUT_PATH = join(ROOT, 'src', 'lib', 'docs-content.ts');

const REQUIRED_FIELDS = [
  'id',
  'title',
  'slug',
  'description',
  'section',
  'order',
];

const FRONTMATTER_FENCE = /^---\s*$/;
const THEME_IMPORT = /^import\s+\w+\s+from\s+['"]@theme\/\w+['"];?\s*$/;
const TABS_OPEN = /^<Tabs(\s[^>]*)?>\s*$/;
const TABS_CLOSE = /^<\/Tabs>\s*$/;
const TAB_ITEM_OPEN = /^<TabItem(\s[^>]*)?>\s*$/;
const TAB_ITEM_CLOSE = /^<\/TabItem>\s*$/;
const LABEL_ATTRIBUTE = /\blabel="([^"]*)"/;

class DocsBuildError extends Error {
  constructor(message) {
    super(message);
    this.name = 'DocsBuildError';
  }
}

function fail(file, message) {
  throw new DocsBuildError(`${file}: ${message}`);
}

/** Split a markdown document into frontmatter fields and body text. */
function parseDocument(fileName, rawInput) {
  const raw = rawInput.replace(/^\uFEFF/, '').replace(/\r\n?/g, '\n');
  const lines = raw.split('\n');

  if (!FRONTMATTER_FENCE.test(lines[0] ?? '')) {
    fail(fileName, 'missing frontmatter block (the file must start with ---)');
  }

  const closing = lines.findIndex((line, index) => index > 0 && FRONTMATTER_FENCE.test(line));
  if (closing === -1) {
    fail(fileName, 'unterminated frontmatter block (missing closing ---)');
  }

  const fields = {};
  for (let index = 1; index < closing; index += 1) {
    const line = lines[index];
    if (!line.trim()) continue;
    const match = /^([A-Za-z_][A-Za-z0-9_]*):\s*(.*)$/.exec(line);
    if (!match) {
      fail(fileName, `invalid frontmatter line ${index + 1}: ${line}`);
    }
    const [, key, value] = match;
    fields[key] = value.trim();
  }

  for (const key of REQUIRED_FIELDS) {
    if (!fields[key]) fail(fileName, `missing required frontmatter field "${key}"`);
  }

  const order = Number(fields.order);
  if (!Number.isInteger(order) || order < 1) {
    fail(fileName, `frontmatter field "order" must be a positive integer, got "${fields.order}"`);
  }

  const slug = fields.slug.replace(/^\//, '');
  if (!/^[a-z0-9]+(?:-[a-z0-9]+)*$/.test(slug)) {
    fail(fileName, `frontmatter field "slug" must be a lowercase kebab-case slug, got "${fields.slug}"`);
  }
  if (fields.id !== slug) {
    fail(fileName, `frontmatter "id" (${fields.id}) must equal "slug" (${slug})`);
  }

  return {
    fileName,
    slug,
    title: fields.title,
    description: fields.description,
    section: fields.section,
    order,
    body: transformBody(fileName, lines.slice(closing + 1)),
  };
}

/**
 * Convert the markdown body into the string rendered by the docs viewer.
 *
 * The page sources were written for Docusaurus, so the two constructs it has
 * and the viewer does not are translated here: theme imports are dropped and
 * `<Tabs>`/`<TabItem>` blocks become `### <label>` headings. Everything else
 * is passed through untouched.
 */
function transformBody(fileName, bodyLines) {
  const out = [];
  let tabsDepth = 0;

  for (const line of bodyLines) {
    if (THEME_IMPORT.test(line)) continue;
    if (TABS_OPEN.test(line)) {
      tabsDepth += 1;
      continue;
    }
    if (TABS_CLOSE.test(line)) {
      if (tabsDepth === 0) fail(fileName, 'unbalanced </Tabs> in body');
      tabsDepth -= 1;
      continue;
    }
    if (TAB_ITEM_OPEN.test(line)) {
      const label = LABEL_ATTRIBUTE.exec(line)?.[1];
      if (!label) fail(fileName, `<TabItem> is missing a label attribute: ${line}`);
      out.push(`### ${label}`);
      continue;
    }
    if (TAB_ITEM_CLOSE.test(line)) continue;
    out.push(line);
  }

  if (tabsDepth !== 0) fail(fileName, 'unbalanced <Tabs> block in body');

  const text = out
    .join('\n')
    .replace(/\n{3,}/g, '\n\n')
    .trim();

  if (!text) fail(fileName, 'body is empty after the frontmatter block');
  return text;
}

function validSlugs(content, slugs) {
  const missing = [];
  for (const match of content.matchAll(/\(\/docs\/([a-z0-9-]+)(?:#[^)]*)?\)/g)) {
    if (!slugs.has(match[1])) missing.push(match[1]);
  }
  return missing;
}

function buildRegistry(documents) {
  const seenSlug = new Map();
  const seenOrder = new Map();

  for (const doc of documents) {
    if (seenSlug.has(doc.slug)) {
      fail(doc.fileName, `duplicate slug "${doc.slug}" (also in ${seenSlug.get(doc.slug)})`);
    }
    seenSlug.set(doc.slug, doc.fileName);
    if (seenOrder.has(doc.order)) {
      fail(doc.fileName, `duplicate order ${doc.order} (also in ${seenOrder.get(doc.order)})`);
    }
    seenOrder.set(doc.order, doc.fileName);
  }

  const slugs = new Set(documents.map((doc) => doc.slug));
  for (const doc of documents) {
    const missing = validSlugs(doc.body, slugs);
    if (missing.length > 0) {
      fail(doc.fileName, `link(s) to unregistered docs slug(s): ${[...new Set(missing)].join(', ')}`);
    }
  }

  documents.sort((a, b) => a.order - b.order);

  const sections = [];
  const byTitle = new Map();
  for (const doc of documents) {
    let section = byTitle.get(doc.section);
    if (!section) {
      section = { title: doc.section, slugs: [] };
      byTitle.set(doc.section, section);
      sections.push(section);
    }
    section.slugs.push(doc.slug);
  }

  return { documents, sections };
}

function emitTypeScript({ documents, sections }) {
  const entries = documents
    .map(
      (doc) => `  {
    slug: ${JSON.stringify(doc.slug)},
    title: ${JSON.stringify(doc.title)},
    description: ${JSON.stringify(doc.description)},
    content: ${JSON.stringify(doc.body)},
  },`,
    )
    .join('\n');

  const sectionLines = sections
    .map(
      (section) =>
        `  { title: ${JSON.stringify(section.title)}, slugs: [${section.slugs
          .map((slug) => JSON.stringify(slug))
          .join(', ')}] },`,
    )
    .join('\n');

  return `/**
 * In-app documentation registry.
 *
 * GENERATED by frontend/scripts/build-docs-content.mjs from
 * frontend/src/content/docs/*.md. Do not edit by hand.
 *
 *   npm run docs:build   regenerate this file
 *   npm run docs:check   fail if it is stale
 */

export interface DocEntry {
  slug: string;
  title: string;
  description: string;
  content: string;
}

export interface DocSection {
  title: string;
  slugs: string[];
}

export const DOCS: DocEntry[] = [
${entries}
];

export const DOC_SECTIONS: DocSection[] = [
${sectionLines}
];

export const DOC_BY_SLUG: Record<string, DocEntry> = Object.fromEntries(
  DOCS.map((doc) => [doc.slug, doc]),
);

export const DOC_ORDER: string[] = DOCS.map((doc) => doc.slug);
`;
}

function loadDocuments() {
  let names;
  try {
    names = readdirSync(SOURCE_DIR, { withFileTypes: true })
      .filter((entry) => entry.isFile() && entry.name.endsWith('.md'))
      .map((entry) => entry.name)
      .sort();
  } catch {
    throw new DocsBuildError(`cannot read ${SOURCE_DIR}`);
  }

  if (names.length === 0) {
    throw new DocsBuildError(`no markdown pages found in ${SOURCE_DIR}`);
  }

  return names.map((name) => parseDocument(name, readFileSync(join(SOURCE_DIR, name), 'utf8')));
}

function main(argv) {
  const check = argv.includes('--check');
  const unknown = argv.filter((arg) => arg !== '--check');
  if (unknown.length > 0) {
    throw new DocsBuildError(`unknown argument(s): ${unknown.join(' ')}`);
  }

  const documents = loadDocuments();
  const output = emitTypeScript(buildRegistry(documents));

  if (check) {
    let current;
    try {
      current = readFileSync(OUTPUT_PATH, 'utf8').replace(/\r\n?/g, '\n');
    } catch {
      throw new DocsBuildError(`missing generated file ${OUTPUT_PATH}; run npm run docs:build`);
    }
    if (current !== output) {
      throw new DocsBuildError(
        `src/lib/docs-content.ts is stale (${documentationDiff(output, current)}); ` +
          'run npm run docs:build',
      );
    }
    process.stdout.write(`docs-content.ts is current (${documents.length} pages)\n`);
    return;
  }

  writeFileSync(OUTPUT_PATH, output, { encoding: 'utf8' });
  process.stdout.write(`wrote ${OUTPUT_PATH} (${documents.length} pages)\n`);
}

/** Describes what changed, for a useful `--check` failure. */
function documentationDiff(nextText, currentText) {
  const slugsOf = (text) => [
    ...text.matchAll(/^ {2}slug: "([a-z0-9-]+)"$/gm),
  ].map((match) => match[1]);
  const next = slugsOf(nextText);
  const current = slugsOf(currentText);
  const added = next.filter((slug) => !current.includes(slug));
  const removed = current.filter((slug) => !next.includes(slug));
  const parts = [];
  if (added.length > 0) parts.push(`added: ${added.join(', ')}`);
  if (removed.length > 0) parts.push(`removed: ${removed.join(', ')}`);
  if (parts.length === 0) parts.push('page content or metadata changed');
  return parts.join('; ');
}

try {
  main(process.argv.slice(2));
} catch (error) {
  if (error instanceof DocsBuildError) {
    process.stderr.write(`${error.message}\n`);
    process.exit(1);
  }
  throw error;
}
