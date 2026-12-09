'use client';

/**
 * PostgreSQL → Local JSON migration prompt.
 *
 * Shown wherever the app refuses to boot on empty JSON storage: the sign-in page
 * (both "Sign in with GitHub" and "Continue with Local Repository"), the local
 * repositories page and the authenticated dashboard shell.
 *
 * Design notes:
 * - It is a blocking card, not a toast: nothing else in the app works until the
 *   migration finishes, so the UI says so plainly instead of letting the user
 *   click into empty pages.
 * - The connection URL is an `<input type="password">` with `autoComplete="off"`
 *   and it is never echoed back. The backend returns counts only.
 * - Colour comes from the theme tokens (`--brand-solid`, `--error`) so text
 *   contrast holds in both light and dark themes.
 */

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { migrateFromPostgres } from '@/lib/storage-api';
import {
  describePreviousDatabase,
  looksLikePostgresUrl,
  sanitizeForDisplay,
  summariseCounts,
  type MigrationSummary,
  type StorageStatus,
} from '@/lib/storage-migration';

interface StorageMigrationPromptProps {
  status: StorageStatus;
  /** Called after a successful migration so the page can re-check the session. */
  onMigrated?: (summary: MigrationSummary) => void;
  className?: string;
}

type Phase = 'idle' | 'running' | 'done' | 'failed';

export function StorageMigrationPrompt({
  status,
  onMigrated,
  className = '',
}: StorageMigrationPromptProps) {
  const [url, setUrl] = useState('');
  const [phase, setPhase] = useState<Phase>('idle');
  const [message, setMessage] = useState<string | null>(null);
  const [summary, setSummary] = useState<MigrationSummary | null>(null);
  const inputRef = useRef<HTMLInputElement | null>(null);

  const target = useMemo(() => describePreviousDatabase(status), [status]);
  const localCounts = useMemo(() => summariseCounts(status.local_counts), [status.local_counts]);
  const valid = looksLikePostgresUrl(url);

  useEffect(() => {
    // Focus the only field: this card is the whole page until it is resolved.
    inputRef.current?.focus();
  }, []);

  const submit = useCallback(async () => {
    if (!valid || phase === 'running') return;
    setPhase('running');
    setMessage(null);
    try {
      const result = await migrateFromPostgres(url.trim());
      const failed = result.direction === 'none' || result.warnings.some((w) => w.includes(':'));
      if (failed) {
        setPhase('failed');
        setSummary(result);
        setMessage(
          sanitizeForDisplay(
            result.warnings[0]?.replace(/^[a-z_]+: /i, '') ||
              'The migration did not finish. Check the connection URL and try again.',
          ),
        );
        return;
      }
      setPhase('done');
      setSummary(result);
      // Clear the field as soon as it is no longer needed.
      setUrl('');
      onMigrated?.(result);
    } catch (error) {
      // The backend answers 422 with `{detail: {code, message}}`; older proxies
      // may still hand back a plain string. Handle both without echoing the URL.
      const response = (
        error as { response?: { data?: { detail?: string | { message?: string } } } }
      )?.response;
      const detail = response?.data?.detail;
      const text =
        typeof detail === 'string'
          ? detail
          : (detail?.message ?? '');
      setPhase('failed');
      setMessage(
        sanitizeForDisplay(
          text || 'Could not reach the migration service. Check the URL and try again.',
        ),
      );
    }
  }, [onMigrated, phase, url, valid]);

  if (phase === 'done' && summary) {
    const parts = summariseCounts(summary.counts);
    return (
      <section
        className={`rounded-xl border border-[var(--success)]/40 bg-[var(--background)] p-5 ${className}`}
        aria-live="polite"
      >
        <h2 className="text-base font-semibold text-[var(--foreground)]">
          Migration complete — Revora is running on local storage
        </h2>
        <p className="mt-1 text-sm text-[var(--muted-foreground)]">
          {parts.length > 0
            ? `Exported ${parts.join(', ')}.`
            : 'Nothing needed to be exported; the database was already empty.'}
        </p>
        {summary.backup ? (
          <p className="mt-2 font-mono text-xs text-[var(--muted-foreground)]">
            Backup kept at {summary.backup}
          </p>
        ) : null}
      </section>
    );
  }

  return (
    <section
      className={`rounded-xl border border-[var(--warning)]/45 bg-[var(--background)] p-5 ${className}`}
      aria-labelledby="storage-migration-title"
    >
      <div className="flex items-start gap-3">
        <span
          aria-hidden="true"
          className="mt-0.5 flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-[var(--warning)]/15 text-sm font-semibold text-[var(--warning)]"
        >
          !
        </span>
        <div className="min-w-0">
          <h2
            id="storage-migration-title"
            className="text-base font-semibold text-[var(--foreground)]"
          >
            PostgreSQL → Local JSON migration required
          </h2>
          <p className="mt-1 text-sm leading-relaxed text-[var(--muted-foreground)]">
            This machine was using <span className="font-mono">{target}</span>, and
            <span className="font-mono"> DATABASE_URL</span> is no longer set. Enter the previous
            connection URL to export your data into local storage. Nothing is deleted from that
            database.
          </p>
          {localCounts.length > 0 ? (
            <p className="mt-1 text-xs text-[var(--muted-foreground)]">
              Local storage already holds {localCounts.join(', ')}; the export merges into it.
            </p>
          ) : null}
        </div>
      </div>

      <label
        htmlFor="storage-migration-url"
        className="mt-4 block text-xs font-medium uppercase tracking-wide text-[var(--muted-foreground)]"
      >
        Previous PostgreSQL connection URL
      </label>
      <input
        ref={inputRef}
        id="storage-migration-url"
        type="password"
        autoComplete="off"
        spellCheck={false}
        placeholder="postgresql://user:password@host:5432/revora"
        value={url}
        disabled={phase === 'running'}
        onChange={(event) => setUrl(event.target.value)}
        onKeyDown={(event) => {
          if (event.key === 'Enter') void submit();
        }}
        className="mt-1.5 h-10 w-full rounded-lg border border-[var(--border)] bg-[var(--input)] px-3 font-mono text-sm text-[var(--foreground)] outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)] disabled:opacity-60"
      />
      <p className="mt-1 text-xs text-[var(--muted-foreground)]">
        The URL is used once for this export. It is not stored, logged or shown again.
      </p>

      {message ? (
        <p
          role="alert"
          className="mt-3 rounded-lg border border-[var(--error)]/40 bg-[var(--error)]/10 px-3 py-2 text-sm text-[var(--error)]"
        >
          {message}
        </p>
      ) : null}

      <div className="mt-4 flex flex-wrap items-center gap-3">
        <button
          type="button"
          onClick={() => void submit()}
          disabled={!valid || phase === 'running'}
          className="inline-flex h-10 min-w-24 items-center justify-center rounded-lg bg-[var(--brand-solid)] px-4 text-sm font-semibold text-[var(--brand-foreground)] transition-opacity hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-50"
        >
          {phase === 'running' ? 'Exporting…' : 'Migrate data'}
        </button>
        {phase === 'running' ? (
          <span className="text-xs text-[var(--muted-foreground)]" aria-live="polite">
            Reading tables and writing JSON. A large database can take a minute.
          </span>
        ) : null}
      </div>
    </section>
  );
}

export default StorageMigrationPrompt;
