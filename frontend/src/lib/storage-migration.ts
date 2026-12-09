/**
 * Storage transition helpers (Local JSON ⇄ PostgreSQL).
 *
 * Pure functions so the mapping between the backend status document and what
 * the UI shows is unit-testable without a browser. Nothing here ever accepts or
 * returns a credential: the prompt collects the URL and posts it once, and every
 * rendered string goes through `sanitizeForDisplay`.
 */

export type StorageStatusName = 'json' | 'postgres' | 'migration_required' | 'unknown';

export interface PostgresHint {
  host?: string;
  port?: number;
  database?: string;
  fingerprint?: string;
}

export interface StorageStatus {
  status: StorageStatusName;
  active_backend: string;
  previous_backend: string | null;
  needs_upgrade: boolean;
  fingerprint: string | null;
  postgres_hint: PostgresHint;
  local_counts: Record<string, number>;
  reason: string;
  can_migrate: boolean;
}

export interface MigrationSummary {
  direction: string;
  counts: Record<string, number>;
  backup: string | null;
  resumed: boolean;
  warnings: string[];
}

/** Boot payload arrives as an unknown shape; coerce it without trusting it. */
export function parseStorageStatus(raw: unknown): StorageStatus {
  const source = (raw ?? {}) as Record<string, unknown>;
  const rawStatus = String(source.status ?? '').toLowerCase();
  const status: StorageStatusName =
    rawStatus === 'json' || rawStatus === 'postgres' || rawStatus === 'migration_required'
      ? (rawStatus as StorageStatusName)
      : 'unknown';

  const hint = (source.postgres_hint ?? {}) as Record<string, unknown>;
  const counts = (source.local_counts ?? {}) as Record<string, unknown>;

  const numericCounts: Record<string, number> = {};
  for (const [key, value] of Object.entries(counts)) {
    const parsed = Number(value);
    if (Number.isFinite(parsed) && parsed >= 0) numericCounts[key] = parsed;
  }

  return {
    status,
    active_backend: String(source.active_backend ?? 'json'),
    previous_backend: source.previous_backend ? String(source.previous_backend) : null,
    needs_upgrade: Boolean(source.needs_upgrade),
    fingerprint: source.fingerprint ? String(source.fingerprint) : null,
    postgres_hint: {
      host: hint.host ? String(hint.host) : undefined,
      port: typeof hint.port === 'number' ? hint.port : undefined,
      database: hint.database ? String(hint.database) : undefined,
      fingerprint: hint.fingerprint ? String(hint.fingerprint) : undefined,
    },
    local_counts: numericCounts,
    reason: String(source.reason ?? ''),
    can_migrate: Boolean(source.can_migrate),
  };
}

/** True when the sign-in / dashboard entry points must show the prompt. */
export function shouldPromptMigration(status: StorageStatus | null): boolean {
  if (!status) return false;
  return status.status === 'migration_required';
}

/**
 * Human-readable name for the database the user was previously on.
 * Host and database only — never a user, password or DSN.
 */
export function describePreviousDatabase(status: StorageStatus | null): string {
  const hint = status?.postgres_hint ?? {};
  if (!hint.host) return 'your previous PostgreSQL database';
  const database = hint.database ? `/${hint.database}` : '';
  const port = hint.port ? `:${hint.port}` : '';
  return `${hint.host}${port}${database}`;
}

/** Counts worth showing in the post-migration summary, with friendly labels. */
const COUNT_LABELS: Record<string, string> = {
  users: 'users',
  repositories: 'GitHub repositories',
  local_repositories: 'local checkouts',
  pull_requests: 'pull requests',
  reviews: 'reviews',
  review_comments: 'review comments',
  analysis_runs: 'analysis runs',
  usage_events: 'usage events',
  settings: 'settings',
};

export function summariseCounts(counts: Record<string, number>): string[] {
  const parts: string[] = [];
  for (const [key, label] of Object.entries(COUNT_LABELS)) {
    const value = counts[key];
    if (typeof value === 'number' && value > 0) {
      parts.push(`${value} ${label}`);
    }
  }
  return parts;
}

/** Strip anything that looks like a DSN credential from text we render. */
export function sanitizeForDisplay(text: string): string {
  return text
    .replace(/postgres(?:ql)?(?:\+\w+)?:\/\/[^\s"']+/gi, 'postgres://[redacted]')
    .replace(/(password|passwd|pwd)=([^\s&;]+)/gi, '$1=[redacted]');
}

/**
 * Client-side sanity check before a round trip. Kept deliberately shallow: the
 * backend is the authority, and a strict client check would reject legitimate
 * URLs (IPv6, query params, non-default ports).
 */
export function looksLikePostgresUrl(value: string): boolean {
  const trimmed = value.trim();
  if (!trimmed) return false;
  return /^postgres(ql)?(\+\w+)?:\/\/.+/i.test(trimmed);
}
