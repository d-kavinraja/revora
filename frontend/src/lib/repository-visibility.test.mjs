/**
 * Repository visibility contract.
 *
 * `visibility` is the single source of truth (public | private | internal |
 * unknown). A repository whose remote was never verified is *unknown*: the UI
 * must say so, and no surface may fall back to "Private" or "Public" from a
 * missing/`null` boolean.
 */
import assert from 'node:assert/strict';
import test from 'node:test';
import { readFileSync } from 'node:fs';

import {
  VISIBILITY_UNKNOWN_TOOLTIP,
  normalizeVisibility,
  repositoryVisibility,
  visibilityLabel,
  visibilityTooltip,
} from './repository-visibility.ts';

const read = (relativePath) => readFileSync(new URL(relativePath, import.meta.url), 'utf8');

test('normalizeVisibility keeps only the four canonical values', () => {
  assert.equal(normalizeVisibility('public'), 'public');
  assert.equal(normalizeVisibility('PRIVATE'), 'private');
  assert.equal(normalizeVisibility(' Internal '), 'internal');
  assert.equal(normalizeVisibility('unknown'), 'unknown');
  assert.equal(normalizeVisibility('public-ish'), 'unknown');
  assert.equal(normalizeVisibility(''), 'unknown');
  assert.equal(normalizeVisibility(null), 'unknown');
  assert.equal(normalizeVisibility(undefined), 'unknown');
});

test('an unverified repository is unknown, never public or private', () => {
  assert.equal(repositoryVisibility({}), 'unknown');
  assert.equal(repositoryVisibility({ visibility: null, is_private: null }), 'unknown');
  assert.equal(repositoryVisibility({ visibility: 'unknown', is_private: null }), 'unknown');
});

test('visibility wins over the derived boolean', () => {
  assert.equal(repositoryVisibility({ visibility: 'private', is_private: false }), 'private');
  assert.equal(repositoryVisibility({ visibility: 'internal', is_private: true }), 'internal');
  assert.equal(repositoryVisibility({ visibility: 'public', is_private: true }), 'public');
});

test('the boolean is only used when it was actually reported', () => {
  assert.equal(repositoryVisibility({ is_private: true }), 'private');
  assert.equal(repositoryVisibility({ is_private: false }), 'public');
});

test('labels and tooltips cover every value, including unknown', () => {
  assert.equal(visibilityLabel('public'), 'Public');
  assert.equal(visibilityLabel('private'), 'Private');
  assert.equal(visibilityLabel('internal'), 'Internal');
  assert.equal(visibilityLabel('unknown'), 'Unknown');
  assert.equal(visibilityTooltip('unknown'), VISIBILITY_UNKNOWN_TOOLTIP);
  assert.equal(
    VISIBILITY_UNKNOWN_TOOLTIP,
    'Visibility could not be verified from the GitHub remote',
  );
  assert.doesNotMatch(visibilityTooltip('public'), /unknown/i);
});

// ─── Source guards ───────────────────────────────────────────────────────────

const localListPage = read('../app/(dashboard)/local-repositories/page.tsx');
const localDetailPage = read('../app/(dashboard)/local-repositories/[id]/page.tsx');
const repositoriesPage = read('../app/(dashboard)/repositories/page.tsx');
const configModal = read('../components/shared/repository-config-modal.tsx');
const reviewWorkspace = read('../components/shared/review-workspace.tsx');
const diffViewer = read('../components/shared/git-diff-viewer.tsx');
const badge = read('../components/shared/visibility-badge.tsx');
const identity = read('../components/shared/repository-identity.tsx');
const adminRepositories = read('../app/admin/(console)/repositories/page.tsx');
const adminUserDetail = read('../app/admin/(console)/users/[id]/page.tsx');
const reviewPolicy = read('../app/(dashboard)/settings/review-policy/page.tsx');
const customEndpoints = read('../app/admin/(console)/custom-endpoints/page.tsx');
const platformPage = read('../app/admin/(console)/platform/page.tsx');
const reviewWorkspaceAdmin = read('../app/admin/(console)/review-workspace/page.tsx');

test('the local repository card renders an explicit visibility badge', () => {
  // The card and the details hero share one identity block, which always
  // renders the badge (never a silent "unknown").
  assert.match(localListPage, /<RepositoryIdentity/);
  assert.match(localDetailPage, /<RepositoryIdentity/);
  assert.match(identity, /<VisibilityBadge/);
  // The badge is rendered unconditionally: "unknown" must not be silent.
  assert.match(badge, /data-visibility=\{visibility\}/);
  assert.match(badge, /visibilityTooltip\(visibility\)/);
  assert.match(badge, /title=\{[^}]*visibilityTooltip/);
});

test('the detail page shows the derived label, not a raw enum', () => {
  // The page passes the derived visibility in (git endpoint value merged
  // over the repository row, exactly like the card); the shared badge owns
  // the label and the tooltip that explains it.
  assert.match(
    localDetailPage,
    /visibility=\{repositoryVisibility\(\{\s*visibility:\s*gitQuery\.data\?\.visibility \?\? repository\.visibility,/,
  );
  assert.match(badge, /visibilityLabel\(visibility\)/);
  assert.match(badge, /visibilityTooltip\(visibility\)/);
});

test('no surface derives privacy from a falsy boolean', () => {
  const sources = [
    localListPage,
    localDetailPage,
    repositoriesPage,
    adminRepositories,
    adminUserDetail,
  ];
  for (const source of sources) {
    assert.doesNotMatch(source, /is_private\s*!==\s*false/);
    assert.doesNotMatch(source, /!repo\.is_private\b/);
    assert.doesNotMatch(source, /is_private\s+\?(?!\?)/);
  }
});

// ─── Theme-token guard ──────────────────────────────────────────────────────
//
// Every new or changed surface must resolve in dark and light themes, so
// palette classes and hardcoded colours are not allowed. `LANG_COLORS` (a data
// map of GitHub language colours, not a theme decision) is excluded.

const THEMED_FILES = {
  'local-repositories/page.tsx': localListPage,
  'local-repositories/[id]/page.tsx': localDetailPage,
  'repositories/page.tsx': repositoriesPage,
  'settings/review-policy/page.tsx': reviewPolicy,
  'admin/custom-endpoints/page.tsx': customEndpoints,
  'admin/platform/page.tsx': platformPage,
  'admin/review-workspace/page.tsx': reviewWorkspaceAdmin,
  'admin/repositories/page.tsx': adminRepositories,
  'admin/users/[id]/page.tsx': adminUserDetail,
  'shared/repository-config-modal.tsx': configModal,
  'shared/review-workspace.tsx': reviewWorkspace,
  'shared/git-diff-viewer.tsx': diffViewer,
  'shared/visibility-badge.tsx': badge,
  'shared/repository-identity.tsx': identity,
};

const PALETTE_PATTERNS = [
  /\bbg-white\b/,
  /\bbg-black\b/,
  /\btext-white\b/,
  /\btext-black\b/,
  /\b(?:bg|text|border|ring|from|to|via|hover:bg|hover:text|hover:border)-(?:slate|gray|grey|zinc|neutral|stone)-\d{2,3}\b/,
  /\brgba?\(/,
];

test('changed surfaces use theme tokens only', () => {
  const problems = [];
  for (const [name, rawSource] of Object.entries(THEMED_FILES)) {
    // The capability checkbox is the one control that must read crisply in both
    // themes: it pairs explicit values (white + slate-400 / zinc-900 + zinc-500)
    // because no single token expresses "high-contrast border in both modes".
    // Every other surface still has to resolve through theme tokens.
    //
    // The repository card controls (`CARD_SYNC_BUTTON` / `CARD_ICON_BUTTON` in
    // repositories/page.tsx) are the second explicit exception. That card is
    // pinned to the light palette in both themes by `.repo-card-light`, so its
    // Sync/gear buttons state their resting, hover, pressed, focus and disabled
    // colours literally. Semantic tokens are what went wrong there: `bg-surface-3`
    // resolved to the dark value inside the white card and the label disappeared.
    // The card-scope tokens still back every other child (borders, muted text).
    const source = rawSource
      .replace(/data-task-checkbox[\s\S]*?<\/span>/, '')
      .replace(/const CARD_[A-Z_]+ =[\s\S]*?;\s*\n/g, '');
    for (const pattern of PALETTE_PATTERNS) {
      if (pattern.test(source)) problems.push(`${name}: ${pattern}`);
    }
    // Hex colours in a className are a hardcoded theme decision.
    const classNames = source.match(/className=(?:"[^"]*"|\{[^}]*\})/g) ?? [];
    for (const block of classNames) {
      if (/#[0-9a-fA-F]{3,8}/.test(block)) problems.push(`${name}: hex in className`);
    }
  }
  assert.deepEqual(problems, []);
});
