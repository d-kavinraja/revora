'use client';

/**
 * Mounts the storage migration prompt wherever a blocked app must explain itself.
 *
 * Used by:
 * - `/login` — covers both "Sign in with GitHub" and "Continue with Local
 *   Repository", because neither can work while storage is blocked.
 * - the dashboard layout — covers `/local-repositories` and every authenticated
 *   route, including a hard refresh straight into one of them.
 *
 * When storage is healthy this renders nothing at all.
 */

import { useEffect } from 'react';
import { usePathname, useRouter } from 'next/navigation';
import { StorageMigrationPrompt } from '@/components/shared/storage-migration-prompt';
import { useStorageStatus } from '@/hooks/use-storage-status';
import type { MigrationSummary } from '@/lib/storage-migration';

interface Props {
  /** Re-render the host page after a successful migration. */
  onMigrated?: (summary: MigrationSummary) => void;
  className?: string;
}

export function StorageMigrationGate({ onMigrated, className = '' }: Props) {
  const { status, migrationRequired, refresh } = useStorageStatus();
  const router = useRouter();
  const pathname = usePathname();

  useEffect(() => {
    if (!migrationRequired) return;
    // The shell is blocked: say so in the document title so a user with several
    // tabs knows which one needs attention.
    const previous = document.title;
    document.title = 'Migration required — Revora';
    return () => {
      document.title = previous;
    };
  }, [migrationRequired]);

  if (!migrationRequired || !status) return null;

  return (
    <div className={`mx-auto w-full max-w-2xl ${className}`}>
      <StorageMigrationPrompt
        status={status}
        onMigrated={(summary) => {
          onMigrated?.(summary);
          // Re-read the mode from the backend so guards stop blocking, then let
          // the host page (sign-in or dashboard) decide what to show next.
          void refresh().then(() => router.refresh());
        }}
      />
      {pathname?.startsWith('/local-repositories') ? (
        <p className="mt-3 text-center text-xs text-[var(--muted-foreground)]">
          Local Repositories stays unavailable until the export finishes.
        </p>
      ) : null}
    </div>
  );
}

export default StorageMigrationGate;
