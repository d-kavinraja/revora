'use client';

/**
 * Fetches the storage status once per mount and remembers it for the session.
 *
 * Deliberately non-blocking: a failed request (backend asleep, offline) must
 * never prevent the sign-in page from rendering. The prompt simply does not
 * appear and the app behaves exactly as before.
 *
 * The cache is read during render (never assigned inside an effect body), so a
 * second component mounting on the same page costs no request and no cascading
 * render.
 */

import { useCallback, useEffect, useState } from 'react';
import { fetchStorageStatus } from '@/lib/storage-api';
import { shouldPromptMigration, type StorageStatus } from '@/lib/storage-migration';

const CACHE_TTL_MS = 15_000;

let cached: { at: number; status: StorageStatus } | null = null;

function readCache(): StorageStatus | null {
  if (cached && Date.now() - cached.at < CACHE_TTL_MS) return cached.status;
  return null;
}

export function useStorageStatus(enabled = true) {
  const [status, setStatus] = useState<StorageStatus | null>(() => readCache());
  const [checked, setChecked] = useState<boolean>(
    () => !enabled || readCache() !== null,
  );

  const refresh = useCallback(async () => {
    try {
      const next = await fetchStorageStatus();
      cached = { at: Date.now(), status: next };
      setStatus(next);
    } catch {
      // Offline or mid-restart: keep whatever was already known.
    } finally {
      setChecked(true);
    }
  }, []);

  useEffect(() => {
    if (!enabled) return;
    // A fresh cached answer is enough; only an empty cache needs the round trip.
    if (readCache()) return;
    // State is only written from the promise callbacks, never synchronously in
    // the effect body, so mounting cannot cascade an extra render.
    let cancelled = false;
    fetchStorageStatus()
      .then((next) => {
        if (cancelled) return;
        cached = { at: Date.now(), status: next };
        setStatus(next);
      })
      .catch(() => {
        // Offline or mid-restart: keep whatever was already known.
      })
      .finally(() => {
        if (!cancelled) setChecked(true);
      });
    return () => {
      cancelled = true;
    };
  }, [enabled]);

  return {
    status,
    checked,
    refresh,
    migrationRequired: shouldPromptMigration(status),
  };
}

/** Test seam: drop the cache between test cases. */
export function __resetStorageStatusCache() {
  cached = null;
}
