/**
 * Shared, dependency-free normalization of API failures for user display
 * and console diagnostics.
 *
 * Why this exists: an axios error's useful fields (`message`, `response`)
 * are non-enumerable, so logging the raw error object prints `{}` in the
 * console — the "[reviews] lifecycle action failed {}" report. Callers must
 * log/toast the extracted fields from {@link extractApiError} instead.
 *
 * Safety: only `response.status`, `response.data.detail/message/code` and
 * `error.message` are read. Request headers (authorization, cookies) and
 * config are never touched, so nothing secret-bearing can leak into a toast
 * or a log line through this helper.
 */

export interface ApiErrorInfo {
  /** Human-readable message, always non-empty. */
  message: string;
  /** HTTP status when the failure came from a response, else null. */
  status: number | null;
  /** Backend error code (`{code}`) when present, else null. */
  code: string | null;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null;
}

function nonEmptyString(value: unknown): string | null {
  return typeof value === 'string' && value.trim().length > 0 ? value : null;
}

function detailMessage(data: unknown): string | null {
  if (!isRecord(data)) return null;
  const detail = data.detail;
  const fromDetail = nonEmptyString(detail);
  if (fromDetail) return fromDetail;
  if (isRecord(detail)) {
    const nested = nonEmptyString(detail.message);
    if (nested) return nested;
  }
  return nonEmptyString(data.message);
}

export function extractApiError(error: unknown, fallback = 'An unexpected error occurred.'): ApiErrorInfo {
  let status: number | null = null;
  let code: string | null = null;
  let message: string | null = null;

  if (isRecord(error)) {
    const response = error.response;
    if (isRecord(response)) {
      if (typeof response.status === 'number') status = response.status;
      message = detailMessage(response.data);
      if (isRecord(response.data)) {
        code = nonEmptyString(response.data.code);
      }
    }
    if (!message) message = nonEmptyString(error.message);
  } else if (typeof error === 'string') {
    message = nonEmptyString(error);
  }

  return { message: message ?? fallback, status, code };
}

/** The one-line message to show in a toast/banner for any caught failure. */
export function apiErrorMessage(error: unknown, fallback?: string): string {
  return extractApiError(error, fallback).message;
}

/**
 * Log-safe projection for `console.error('[reviews] lifecycle action failed', …)`:
 * a plain enumerable object with the action, the real backend message and
 * the HTTP status — never the raw error (which stringifies to `{}` and may
 * carry request headers).
 */
export function lifecycleFailureLog(action: string, error: unknown): { action: string; message: string; status: number | null; code: string | null } {
  const { message, status, code } = extractApiError(error, `Review ${action} failed.`);
  return { action, message, status, code };
}
