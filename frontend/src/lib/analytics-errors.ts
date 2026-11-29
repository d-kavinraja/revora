/**
 * Duck-typed classification of analytics API failures.
 *
 * Dependency-free so the 401/403/404/422/503 rules stay testable without
 * axios or a DOM. `feature_disabled` is the backend's real gate response
 * (503 `{code, message}`); it must read as a feature state, not as a bug.
 */

export type ApiFailureKind =
  | 'unauthorized'
  | 'forbidden'
  | 'not_found'
  | 'invalid'
  | 'feature_disabled'
  | 'unavailable'
  | 'client'
  | 'server'
  | 'unknown';

export function apiErrorStatus(error: unknown): number | null {
  if (typeof error !== 'object' || error === null) return null;
  const response = (error as { response?: { status?: unknown } }).response;
  const status = response?.status;
  return typeof status === 'number' ? status : null;
}

export function apiErrorCode(error: unknown): string | null {
  if (typeof error !== 'object' || error === null) return null;
  const response = (error as { response?: { data?: unknown } }).response;
  const data = response?.data as { code?: unknown } | null | undefined;
  return typeof data?.code === 'string' ? data.code : null;
}

export function classifyApiFailure(error: unknown): ApiFailureKind {
  const status = apiErrorStatus(error);
  if (status === null) return 'unknown';
  if (status === 401) return 'unauthorized';
  if (status === 403) return 'forbidden';
  if (status === 404) return 'not_found';
  if (status === 422 || status === 400) return 'invalid';
  if (status === 503) {
    return apiErrorCode(error) === 'feature_disabled' ? 'feature_disabled' : 'unavailable';
  }
  if (status >= 500) return 'server';
  if (status >= 400) return 'client';
  return 'unknown';
}

/** Retrying a 4xx only repeats the same rejection; a 5xx is worth one retry. */
export function shouldRetryAnalytics(failureCount: number, error: unknown): boolean {
  const status = apiErrorStatus(error);
  if (status !== null && status >= 400 && status < 500) return false;
  return failureCount < 1;
}

export function failureMessage(kind: ApiFailureKind): string {
  switch (kind) {
    case 'unauthorized':
      return 'Your session expired. Sign in again to view analytics.';
    case 'forbidden':
      return 'This account is not allowed to view analytics.';
    case 'not_found':
      return 'The selected repository could not be found in this account.';
    case 'invalid':
      return 'The analytics request was rejected. Check the selected range and filters.';
    case 'feature_disabled':
      return 'Usage and analytics are currently disabled for this account.';
    case 'unavailable':
      return 'Analytics is temporarily unavailable. Try again in a moment.';
    case 'server':
      return 'The analytics service failed to answer. Try again.';
    case 'client':
      return 'The analytics request was rejected.';
    default:
      return 'Could not load analytics. Check the connection and try again.';
  }
}