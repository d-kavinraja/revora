import { QueryError } from '@/components/admin/states';
import { apiErrorMessage } from '@/lib/api-transport';
import { classifyApiFailure, failureMessage } from '@/lib/analytics-errors';

/** True only for the backend's real feature gate, never for a generic 503. */
export function isFeatureDisabled(error: unknown): boolean {
  return classifyApiFailure(error) === 'feature_disabled';
}

/**
 * One error surface for the analytics pages: the classification explains what
 * the viewer can do, the backend detail is appended when it adds specificity,
 * and transport failures stay reported as transport failures.
 */
export function AnalyticsErrorState({
  error,
  onRetry,
  className,
}: {
  error: unknown;
  onRetry: () => void;
  className?: string;
}) {
  const kind = classifyApiFailure(error);
  const summary = failureMessage(kind);
  const detail = apiErrorMessage(error);
  const message =
    detail && detail !== summary && !detail.startsWith('Something went wrong')
      ? summary + ' ' + detail
      : summary;
  return <QueryError message={message} onRetry={onRetry} className={className} />;
}
