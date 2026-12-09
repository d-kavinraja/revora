/**
 * Storage transition transport.
 *
 * Kept out of `lib/api.ts` because these three calls are the only ones that may
 * run before a session exists (the migration prompt appears on the sign-in page,
 * where there is nothing to authenticate against yet).
 */

import { apiClient } from '@/lib/api';
import type { MigrationSummary, StorageStatus } from '@/lib/storage-migration';
import { parseStorageStatus } from '@/lib/storage-migration';

export async function fetchStorageStatus(): Promise<StorageStatus> {
  const response = await apiClient.get('/storage/status', { timeout: 8_000 });
  return parseStorageStatus(response.data);
}

export async function migrateFromPostgres(databaseUrl: string): Promise<MigrationSummary> {
  // A migration of a real database can outlast a normal request: the export
  // streams table by table and validates at the end.
  const response = await apiClient.post(
    '/storage/migrate-from-postgres',
    { database_url: databaseUrl },
    { timeout: 180_000 },
  );
  const data = (response.data ?? {}) as Record<string, unknown>;
  return {
    direction: String(data.direction ?? 'none'),
    counts: (data.counts ?? {}) as Record<string, number>,
    backup: data.backup ? String(data.backup) : null,
    resumed: Boolean(data.resumed),
    warnings: Array.isArray(data.warnings) ? data.warnings.map(String) : [],
  };
}

export async function migrateToPostgres(): Promise<MigrationSummary> {
  const response = await apiClient.post('/storage/migrate-to-postgres', {}, { timeout: 120_000 });
  const data = (response.data ?? {}) as Record<string, unknown>;
  return {
    direction: String(data.direction ?? 'none'),
    counts: (data.counts ?? {}) as Record<string, number>,
    backup: data.backup ? String(data.backup) : null,
    resumed: Boolean(data.resumed),
    warnings: Array.isArray(data.warnings) ? data.warnings.map(String) : [],
  };
}

/** True when the failure is the storage gate blocking the app (not an auth error). */
export function isStorageGateError(error: unknown): boolean {
  const candidate = error as { response?: { status?: number; data?: { code?: string } } };
  return (
    candidate?.response?.status === 503 &&
    candidate?.response?.data?.code === 'MIGRATION_REQUIRED'
  );
}
