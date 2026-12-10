import type { Commit, CommitDetail } from '@/lib/api';

/** One page of the commit list; matches the backend's default limit. */
export const COMMITS_PAGE_SIZE = 50;

const GITHUB_NOREPLY_RE =
  /^(?:\d+\+)?([A-Za-z0-9](?:[A-Za-z0-9-]{0,38}))(?:\[bot\])?@users\.noreply\.github\.com$/i;

/**
 * Derive a GitHub avatar from a noreply address. This is a plain image URL:
 * no GitHub API request is made and nothing is fetched per commit.
 */
export function githubAvatarFromEmail(email?: string | null): string | null {
  const match = GITHUB_NOREPLY_RE.exec((email ?? '').trim());
  if (!match) return null;
  const login = match[1];
  if (login.startsWith('-') || login.endsWith('-') || login.includes('--')) return null;
  return `https://github.com/${login}.png?size=80`;
}

/**
 * Accept only URLs that are safe to put in an <img src>: absolute https URLs
 * and same-origin relative paths. Everything else falls through to the next
 * candidate (and finally to initials).
 */
export function safeAvatarUrl(url?: string | null): string | null {
  const value = (url ?? '').trim();
  if (!value) return null;
  if (value.startsWith('https://')) return value;
  if (value.startsWith('/') && !value.startsWith('//')) return value;
  return null;
}

/** Case- and punctuation-insensitive key for identity comparison. */
function identityKey(value?: string | null): string {
  return (value ?? '').toLowerCase().replace(/[^a-z0-9]+/g, '');
}

/**
 * Extract (owner, repo) from a supported GitHub remote URL. Mirrors the
 * backend parser so the UI resolves the same owner the API verified.
 */
export function parseGithubRemote(
  url?: string | null,
): { owner: string; repo: string } | null {
  const candidate = (url ?? '').trim();
  const patterns = [
    /^https?:\/\/github\.com\/([^/]+)\/([^/]+?)(?:\.git)?\/?$/,
    /^git@github\.com:([^/]+)\/([^/]+?)(?:\.git)?\/?$/,
    /^ssh:\/\/git@github\.com\/([^/]+)\/([^/]+?)(?:\.git)?\/?$/,
  ];
  for (const pattern of patterns) {
    const match = pattern.exec(candidate);
    if (match) return { owner: match[1], repo: match[2] };
  }
  return null;
}

/** Word tokens of a login/display name: `d-kavinraja` -> {d, kavinraja}. */
function identityTokens(value?: string | null): Set<string> {
  return new Set(
    (value ?? '')
      .toLowerCase()
      .split(/[^a-z0-9]+/)
      .filter(Boolean),
  );
}

/** GitHub logins: alphanumerics and single hyphens, no leading/trailing hyphen. */
export function isGithubLogin(login?: string | null): boolean {
  const value = (login ?? '').trim();
  return (
    /^[A-Za-z0-9](?:[A-Za-z0-9]|-(?=[A-Za-z0-9])){0,38}$/.test(value) &&
    value.toLowerCase() !== 'local'
  );
}

/** A GitHub profile image URL for a valid login, else null. */
export function githubProfileAvatar(login?: string | null, size = 80): string | null {
  const value = (login ?? '').trim();
  return isGithubLogin(value) ? `https://github.com/${value}.png?size=${size}` : null;
}

/**
 * Token-set identity match.
 *
 * A shared *distinctive* token (>= 5 characters, e.g. `kavinraja`) is
 * identity evidence: git authors write "Kavinraja R" or
 * "kavinraja-developer" while the GitHub login is `d-kavinraja`, and no
 * ordering rule covers every spelling. Otherwise the smaller token set must
 * be fully contained (>= 2 tokens), so generic overlaps like `dev` never
 * claim a match.
 */
function tokensMatchAuthor(
  authorTokens: Set<string>,
  other?: string | null,
): boolean {
  const otherTokens = identityTokens(other);
  if (authorTokens.size === 0 || otherTokens.size === 0) return false;
  const shared = [...authorTokens].filter((token) => otherTokens.has(token));
  if (shared.some((token) => token.length >= 5)) return true;
  const subset = (a: Set<string>, b: Set<string>) =>
    [...a].every((token) => b.has(token));
  if (subset(authorTokens, otherTokens) || subset(otherTokens, authorTokens)) {
    return Math.min(authorTokens.size, otherTokens.size) >= 2;
  }
  return false;
}

/** The signed-in account, used to resolve avatars for its own local commits. */
export interface CommitViewerIdentity {
  name?: string | null;
  email?: string | null;
  username?: string | null;
  image?: string | null;
}

/** The repository owner's GitHub identity, as derived from full_name/remote. */
export interface CommitOwnerIdentity {
  login?: string | null;
  avatarUrl?: string | null;
}

/**
 * Ordered avatar candidates for a commit author.
 *
 * Local git commits carry the local `user.name`/`user.email`, which rarely
 * matches a GitHub profile image, so an owner's own commits used to fall back
 * to a bare initial while external contributors showed their avatar. The
 * candidates below let the UI try: the backend-provided avatar, a GitHub
 * noreply address, and then the signed-in account or repository owner when the
 * commit identity matches one of them.
 *
 * Pure and URL-only: no GitHub API request is made per commit.
 */
export function commitAvatarSources(
  author: Pick<Commit | CommitDetail, 'author_name' | 'author_email' | 'author_avatar'>,
  context: {
    viewer?: CommitViewerIdentity | null;
    owner?: CommitOwnerIdentity | null;
  } = {},
): string[] {
  const sources: string[] = [];
  const add = (url?: string | null) => {
    const safe = safeAvatarUrl(url);
    if (safe && !sources.includes(safe)) sources.push(safe);
  };

  add(author.author_avatar);
  add(githubAvatarFromEmail(author.author_email));

  const email = (author.author_email ?? '').trim().toLowerCase();
  const nameKey = identityKey(author.author_name);
  const nameTokens = identityTokens(author.author_name);

  const viewer = context.viewer;
  if (viewer) {
    const viewerEmail = (viewer.email ?? '').trim().toLowerCase();
    const viewerKeys = [viewer.name, viewer.username, viewer.email]
      .map(identityKey)
      .filter(Boolean);
    const matchesViewer =
      (viewerEmail.length > 0 && email === viewerEmail) ||
      (nameKey.length > 0 && viewerKeys.includes(nameKey)) ||
      tokensMatchAuthor(nameTokens, viewer.name) ||
      tokensMatchAuthor(nameTokens, viewer.username);
    if (matchesViewer) {
      add(viewer.image);
      add(githubProfileAvatar(viewer.username));
    }
  }

  const ownerLogin = (context.owner?.login ?? '').trim();
  if (ownerLogin) {
    const ownerKey = identityKey(ownerLogin);
    const matchesOwner =
      (nameKey.length > 0 && nameKey === ownerKey) ||
      tokensMatchAuthor(nameTokens, ownerLogin) ||
      (email.length > 0 && identityKey(email) === ownerKey);
    if (matchesOwner) {
      add(context.owner?.avatarUrl);
      add(githubProfileAvatar(ownerLogin));
    }
  }

  return sources;
}

export function initialsFor(name?: string | null): string {
  const words = (name ?? '')
    .trim()
    .split(/\s+/)
    .filter(Boolean);
  if (words.length === 0) return '?';
  const initials = words.slice(0, 2).map((word) => word[0]?.toUpperCase() ?? '');
  return initials.join('') || '?';
}

export interface CommitAuthorBadge {
  src: string | null;
  initials: string;
  label: string;
}

export function authorBadge(
  author: Pick<Commit | CommitDetail, 'author_name' | 'author_email' | 'author_avatar'>,
): CommitAuthorBadge {
  const src = author.author_avatar ?? githubAvatarFromEmail(author.author_email);
  return {
    src: src ?? null,
    initials: initialsFor(author.author_name),
    label: author.author_name ?? 'Unknown author',
  };
}

/**
 * Human-readable relative timestamp. Deterministic (the caller supplies
 * `now`) so it can be unit tested; the absolute ISO timestamp is shown in the
 * `title` attribute by the UI.
 */
export function formatRelativeTime(iso?: string | null, now: number = Date.now()): string {
  if (!iso) return 'unknown';
  const timestamp = Date.parse(iso);
  if (Number.isNaN(timestamp)) return 'unknown';

  const seconds = Math.max(0, Math.round((now - timestamp) / 1000));
  if (seconds < 45) return 'just now';
  const minutes = Math.round(seconds / 60);
  if (minutes < 60) return `${minutes} minute${minutes === 1 ? '' : 's'} ago`;
  const hours = Math.round(minutes / 60);
  if (hours < 24) return `${hours} hour${hours === 1 ? '' : 's'} ago`;
  const days = Math.round(hours / 24);
  if (days === 1) return 'yesterday';
  if (days < 30) return `${days} days ago`;
  const months = Math.round(days / 30);
  if (months < 12) return `${months} month${months === 1 ? '' : 's'} ago`;
  const years = Math.round(months / 12);
  return `${years} year${years === 1 ? '' : 's'} ago`;
}

/** Full UTC timestamp for the hover title (stable across locales). */
export function absoluteTimestamp(iso?: string | null): string {
  if (!iso) return '';
  const timestamp = Date.parse(iso);
  if (Number.isNaN(timestamp)) return '';
  return new Date(timestamp).toISOString();
}

/** Full 40-character hash when available, otherwise the short label. */
export function fullHash(commit: Pick<Commit | CommitDetail, 'sha' | 'short_sha'>): string {
  return commit.sha ?? commit.short_sha ?? '';
}

export function shortHash(commit: Pick<Commit | CommitDetail, 'sha' | 'short_sha'>): string {
  return commit.short_sha ?? (commit.sha ? commit.sha.slice(0, 7) : '');
}

/** Skip offset for the next page, or null when everything is loaded. */
export function nextCommitSkip(
  loaded: number,
  total: number | null | undefined,
  pageSize: number = COMMITS_PAGE_SIZE,
): number | null {
  if (loaded <= 0) return null;
  if (total != null && loaded >= total) return null;
  if (loaded % pageSize !== 0) return null;
  return loaded;
}
