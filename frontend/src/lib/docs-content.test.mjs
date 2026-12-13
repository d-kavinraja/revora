import { execFileSync } from 'node:child_process';
import { readFileSync, readdirSync } from 'node:fs';
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { fileURLToPath } from 'node:url';

const read = (path) => readFileSync(new URL(path, import.meta.url), 'utf8');
const registry = () => read('./docs-content.ts');
const sourceDir = new URL('../content/docs/', import.meta.url);

/** Parse the frontmatter block of a docs page (single-line `key: value`). */
function frontmatter(name) {
  const raw = readFileSync(new URL(name, sourceDir), 'utf8').replace(/\r\n?/g, '\n');
  const lines = raw.split('\n');
  assert.equal(lines[0], '---', `${name}: must start with frontmatter`);
  const end = lines.indexOf('---', 1);
  assert.ok(end > 0, `${name}: unterminated frontmatter`);
  const fields = {};
  for (const line of lines.slice(1, end)) {
    const match = /^([A-Za-z_][A-Za-z0-9_]*):\s*(.*)$/.exec(line);
    if (match) fields[match[1]] = match[2].trim();
  }
  return { ...fields, body: lines.slice(end + 1).join('\n') };
}

/** Parse the generated DOCS entries without importing TypeScript. */
function entries() {
  const text = registry();
  const found = [
    ...text.matchAll(
      /^ {2}\{\n {4}slug: ("(?:[^"\\]|\\.)*"),\n {4}title: ("(?:[^"\\]|\\.)*"),\n {4}description: ("(?:[^"\\]|\\.)*"),\n {4}content: ("(?:[^"\\]|\\.)*"),\n {2}\},$/gm,
    ),
  ];
  return found.map((match) => ({
    slug: JSON.parse(match[1]),
    title: JSON.parse(match[2]),
    description: JSON.parse(match[3]),
  }));
}

/** Parse the generated sections. */
function sections() {
  const found = [
    ...registry().matchAll(/^ {2}\{ title: ("(?:[^"\\]|\\.)*"), slugs: \[(.*?)\] \},$/gm),
  ];
  return found.map((match) => ({
    title: JSON.parse(match[1]),
    slugs: match[2]
      ? match[2].split(', ').map((slug) => JSON.parse(slug))
      : [],
  }));
}

test('the generated registry matches the markdown sources', () => {
  const files = readdirSync(sourceDir)
    .filter((name) => name.endsWith('.md'))
    .sort();
  const pages = files.map((name) => ({ name, ...frontmatter(name) }));

  const bySlug = new Map(pages.map((page) => [page.id, page]));
  assert.equal(bySlug.size, pages.length, 'duplicate id in content/docs');

  const generated = entries();
  const registrySlugs = generated.map((entry) => entry.slug);
  assert.deepEqual(
    [...registrySlugs].sort(),
    [...bySlug.keys()].sort(),
    'every markdown page maps to exactly one registry entry and nothing else',
  );

  for (const entry of generated) {
    const page = bySlug.get(entry.slug);
    assert.equal(entry.title, page.title, `${page.name}: title drift`);
    assert.equal(entry.description, page.description, `${page.name}: description drift`);
    assert.equal(page.slug, `/${page.id}`, `${page.name}: slug must be /<id>`);
  }
});

test('registry sections are complete, unique, and ordered', () => {
  const pages = readdirSync(sourceDir)
    .filter((name) => name.endsWith('.md'))
    .map((name) => ({ name, ...frontmatter(name) }));

  const expected = [];
  for (const page of [...pages].sort((a, b) => Number(a.order) - Number(b.order))) {
    const last = expected[expected.length - 1];
    if (last && last.title === page.section) last.slugs.push(page.id);
    else expected.push({ title: page.section, slugs: [page.id] });
  }

  assert.deepEqual(sections(), expected, 'DOC_SECTIONS must mirror section/order frontmatter');

  const flattened = sections().flatMap((section) => section.slugs);
  assert.equal(new Set(flattened).size, flattened.length, 'a slug appears in two sections');
  assert.equal(flattened.length, pages.length, 'every page belongs to one section');
});

test('every internal docs link resolves to a registered page', () => {
  const slugs = new Set(entries().map((entry) => entry.slug));
  for (const name of readdirSync(sourceDir).filter((file) => file.endsWith('.md'))) {
    const { body } = frontmatter(name);
    for (const match of body.matchAll(/\(\/docs\/([a-z0-9-]+)(?:#[^)]*)?\)/g)) {
      assert.ok(slugs.has(match[1]), `${name}: /docs/${match[1]} does not exist`);
    }
  }
});

test('docs-content.ts is current (no hand edits, no stale pages)', () => {
  const script = fileURLToPath(new URL('../../scripts/build-docs-content.mjs', import.meta.url));
  assert.doesNotThrow(
    () => execFileSync(process.execPath, [script, '--check'], { stdio: 'pipe' }),
    'run npm run docs:build to regenerate src/lib/docs-content.ts',
  );
});

test('archive material is not published in the in-app registry', () => {
  assert.doesNotMatch(registry(), /slug: "(archive|byok-orchestrator-plan|prompt-builder-engine-plan)"/);
  assert.ok(!readdirSync(sourceDir).includes('archive'), 'archive pages must stay out of content/docs');
});
