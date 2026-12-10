import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import assert from 'node:assert/strict';

import {
  absoluteTimestamp,
  authorBadge,
  commitAvatarSources,
  COMMITS_PAGE_SIZE,
  formatRelativeTime,
  fullHash,
  githubAvatarFromEmail,
  initialsFor,
  nextCommitSkip,
  parseGithubRemote,
  shortHash,
} from './git-explorer.ts';

const read = (path) => readFileSync(new URL(path, import.meta.url), 'utf8');
const page = () =>
  read('../app/(dashboard)/local-repositories/[id]/page.tsx');

const NOW = Date.parse('2026-06-01T12:00:00Z');

test('GitHub noreply addresses produce an avatar without an API call', () => {
  assert.equal(
    githubAvatarFromEmail('49699333+dependabot[bot]@users.noreply.github.com'),
    'https://github.com/dependabot.png?size=80',
  );
  assert.equal(
    githubAvatarFromEmail('octocat@users.noreply.github.com'),
    'https://github.com/octocat.png?size=80',
  );
  assert.equal(
    githubAvatarFromEmail('12345+octo-cat@users.noreply.github.com'),
    'https://github.com/octo-cat.png?size=80',
  );
  assert.equal(githubAvatarFromEmail('person@example.com'), null);
  assert.equal(githubAvatarFromEmail(''), null);
  assert.equal(githubAvatarFromEmail(null), null);
  assert.equal(githubAvatarFromEmail('-bad@users.noreply.github.com'), null);
});

test('authors without a GitHub identity fall back to initials', () => {
  assert.equal(initialsFor('Ada Lovelace'), 'AL');
  assert.equal(initialsFor('grace hopper'), 'GH');
  assert.equal(initialsFor('Cher'), 'C');
  assert.equal(initialsFor('  '), '?');
  assert.equal(initialsFor(null), '?');

  const badge = authorBadge({
    author_name: 'Ada Lovelace',
    author_email: 'ada@example.com',
    author_avatar: null,
  });
  assert.equal(badge.src, null);
  assert.equal(badge.initials, 'AL');
  assert.equal(badge.label, 'Ada Lovelace');

  const identified = authorBadge({
    author_name: 'Ada',
    author_email: '1+ada@users.noreply.github.com',
    author_avatar: null,
  });
  assert.equal(identified.src, 'https://github.com/ada.png?size=80');

  const stored = authorBadge({
    author_name: 'Ada',
    author_email: null,
    author_avatar: 'https://example.com/avatar.png',
  });
  assert.equal(stored.src, 'https://example.com/avatar.png');
});

test('a local commit identity resolves the signed-in owner avatar', () => {
  // Local git commits carry user.name/user.email, not a GitHub profile image.
  const author = {
    author_name: 'Kavinraja D',
    author_email: 'kavinrajanet@gmail.com',
    author_avatar: null,
  };
  const sources = commitAvatarSources(author, {
    viewer: {
      name: 'Kavinraja.D',
      email: 'kavinrajanet@gmail.com',
      username: 'd-kavinraja',
      image: 'https://avatars.githubusercontent.com/u/1?v=4',
    },
  });
  assert.deepEqual(sources, [
    'https://avatars.githubusercontent.com/u/1?v=4',
    'https://github.com/d-kavinraja.png?size=80',
  ]);

  // An unrelated contributor keeps no owner avatar.
  assert.deepEqual(
    commitAvatarSources(
      { author_name: 'Ada Lovelace', author_email: 'ada@example.com', author_avatar: null },
      { viewer: { name: 'Kavinraja.D', email: 'kavinrajanet@gmail.com' } },
    ),
    [],
  );

  // The local workspace username is not a GitHub login: never request
  // github.com/local.png ahead of the next candidate.
  assert.deepEqual(
    commitAvatarSources(
      { author_name: 'Local Developer', author_email: 'local-developer@example.com', author_avatar: null },
      { viewer: { name: 'Local Developer', email: 'local-developer@example.com', username: 'local' } },
    ),
    [],
  );

  // A stored backend avatar always wins and unsafe URLs are skipped.
  assert.deepEqual(
    commitAvatarSources(
      { author_name: 'Ada', author_email: null, author_avatar: 'javascript:alert(1)' },
      { viewer: { name: 'Ada', image: 'http://insecure.example/a.png' } },
    ),
    [],
  );
});

test('token-order differences still resolve the repository owner avatar', () => {
  // The commit author is "Kavinraja D" while the remote owner login is
  // `d-kavinraja`: same tokens, different order/format. The flattened key
  // differs, so the owner avatar must come from token matching.
  const sources = commitAvatarSources(
    {
      author_name: 'Kavinraja D',
      author_email: 'kavinrajanet@gmail.com',
      author_avatar: null,
    },
    { owner: { login: 'd-kavinraja', avatarUrl: 'https://avatars.githubusercontent.com/u/9?v=4' } },
  );
  assert.deepEqual(sources, [
    'https://avatars.githubusercontent.com/u/9?v=4',
    'https://github.com/d-kavinraja.png?size=80',
  ]);

  // A distinctive shared token (a longer alias like kavinraja-developer)
  // still resolves the same owner.
  assert.deepEqual(
    commitAvatarSources(
      { author_name: 'kavinraja-developer', author_email: 'dev@example.com', author_avatar: null },
      { owner: { login: 'd-kavinraja' } },
    ),
    ['https://github.com/d-kavinraja.png?size=80'],
  );

  // A short generic token is not identity evidence.
  assert.deepEqual(
    commitAvatarSources(
      { author_name: 'Dev', author_email: 'other@example.com', author_avatar: null },
      { owner: { login: 'dev-tools' } },
    ),
    [],
  );
});

test('GitHub remotes parse to owner/repo for avatar and identity resolution', () => {
  assert.deepEqual(parseGithubRemote('https://github.com/SEC/test-revora.git'), {
    owner: 'SEC',
    repo: 'test-revora',
  });
  assert.deepEqual(parseGithubRemote('git@github.com:SEC/test-revora.git'), {
    owner: 'SEC',
    repo: 'test-revora',
  });
  assert.deepEqual(parseGithubRemote('ssh://git@github.com/SEC/test-revora'), {
    owner: 'SEC',
    repo: 'test-revora',
  });
  assert.equal(parseGithubRemote('https://gitlab.com/SEC/test-revora'), null);
  assert.equal(parseGithubRemote('/local/path/repo'), null);
  assert.equal(parseGithubRemote(null), null);
});

test('relative timestamps cover minutes, hours, days, months and years', () => {
  const at = (iso) => formatRelativeTime(iso, NOW);
  assert.equal(at('2026-06-01T11:59:40Z'), 'just now');
  assert.equal(at('2026-06-01T11:59:00Z'), '1 minute ago');
  assert.equal(at('2026-06-01T11:30:00Z'), '30 minutes ago');
  assert.equal(at('2026-06-01T11:00:00Z'), '1 hour ago');
  assert.equal(at('2026-06-01T06:00:00Z'), '6 hours ago');
  assert.equal(at('2026-05-31T12:00:00Z'), 'yesterday');
  assert.equal(at('2026-05-25T12:00:00Z'), '7 days ago');
  assert.equal(at('2026-04-01T12:00:00Z'), '2 months ago');
  assert.equal(at('2024-06-01T12:00:00Z'), '2 years ago');
  assert.equal(at('not-a-date'), 'unknown');
  assert.equal(at(null), 'unknown');
});

test('absolute timestamp is the exact UTC instant shown on hover', () => {
  assert.equal(absoluteTimestamp('2026-06-01T12:00:00Z'), '2026-06-01T12:00:00.000Z');
  assert.equal(absoluteTimestamp('nope'), '');
  assert.equal(absoluteTimestamp(null), '');
});

test('short and full hashes are both available for copying', () => {
  const commit = { sha: 'abcdef1234567890abcdef1234567890abcdef12', short_sha: 'abcdef1' };
  assert.equal(fullHash(commit), commit.sha);
  assert.equal(shortHash(commit), 'abcdef1');
  assert.equal(shortHash({ sha: 'abcdef1234', short_sha: null }), 'abcdef1');
  assert.equal(fullHash({ sha: null, short_sha: 'abc1234' }), 'abc1234');
});

test('commit pagination advances 50 at a time and stops at the total', () => {
  assert.equal(COMMITS_PAGE_SIZE, 50);
  assert.equal(nextCommitSkip(0, 120), null);
  assert.equal(nextCommitSkip(50, 120), 50);
  assert.equal(nextCommitSkip(100, 120), 100);
  assert.equal(nextCommitSkip(120, 120), null);
  assert.equal(nextCommitSkip(50, null), 50);
  assert.equal(nextCommitSkip(23, 120), null);
});

test('the explorer paginates, copies hashes, shows avatars and links parents', () => {
  const source = page();
  const inspector = read('../components/shared/commit-inspector.tsx');
  // The commit detail moved into the inspector drawer; the behaviour stays.
  assert.match(inspector, /onSelectParent\(parent\)/);
  assert.match(inspector, /onClose={onClose}/);
  assert.match(inspector, /aria-label="Previous commit/);
  assert.match(inspector, /aria-label="Next commit/);
  assert.match(source, /setSelectedSha\(parent\)/);
  assert.match(source, /useInfiniteQuery/);
  assert.match(source, /COMMITS_PAGE_SIZE/);
  assert.match(source, /Load more/);
  assert.match(source, /nextCommitSkip/);
  assert.match(source, /CopyHash/);
  assert.match(source, /AuthorAvatar/);
  assert.match(source, /setSelectedSha\(parent\)/);
  assert.match(source, /formatRelativeTime/);
  assert.match(source, /absoluteTimestamp/);
  assert.match(source, /files_changed/);
  assert.match(source, /primary_language/);
  assert.match(source, /no upstream/);
});

test('explorer markup uses theme tokens only', () => {
  const sources = [
    page(),
    read('../components/shared/commit-inspector.tsx'),
    read('../components/shared/author-avatar.tsx'),
    read('./git-explorer.ts'),
  ].join('\n');
  const forbidden = [
    { label: 'hex colour', pattern: /#[0-9a-fA-F]{3,8}\b/ },
    { label: 'rgb()', pattern: /\brgba?\(/ },
    { label: 'bg-white', pattern: /\bbg-white\b/ },
    { label: 'bg-black', pattern: /\bbg-black\b/ },
    { label: 'text-black', pattern: /\btext-black\b/ },
    { label: 'slate palette', pattern: /\bslate-[0-9]{2,3}\b/ },
    { label: 'gray palette', pattern: /\bgray-[0-9]{2,3}\b/ },
    { label: 'zinc palette', pattern: /\bzinc-[0-9]{2,3}\b/ },
  ];
  for (const rule of forbidden) {
    assert.doesNotMatch(sources, rule.pattern, `explorer must not contain ${rule.label}`);
  }
  assert.match(sources, /bg-surface-2/);
  assert.match(sources, /text-muted-foreground/);
});
