'use client';

import { useAuthStore } from '@/store/useAuthStore';

/**
 * True when the session is the zero-sign-in local workspace.
 *
 * The flag is restored from the persisted auth store, so a page can decide
 * between local telemetry and cloud analytics before its first request instead
 * of firing a call that is guaranteed to be refused.
 */
export function useLocalMode(): boolean {
  return useAuthStore((state) => state.isLocalMode);
}
