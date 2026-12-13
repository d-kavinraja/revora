'use client';

import { TriangleAlertIcon } from '@animateicons/react/lucide';

/**
 * A whole-section load failure.
 *
 * Different from `ErrorBanner`: a banner sits above content that is still
 * usable, while this replaces a section that has nothing truthful to show. It
 * exists so a failed request never has to borrow the empty state's copy —
 * "Nothing here yet" and "We could not read this" call for different actions
 * from the user.
 */
export function ErrorState({
  title,
  message,
  onRetry,
  retryLabel = 'Retry',
}: {
  title: string;
  message: string;
  onRetry?: () => void;
  retryLabel?: string;
}) {
  return (
    <div
      role="alert"
      className="rounded-xl border border-error/30 bg-error/[0.06] p-6 text-center"
    >
      <TriangleAlertIcon size={26} className="mx-auto mb-3 text-error" />
      <h2 className="font-heading text-base font-bold text-foreground">{title}</h2>
      <p className="mx-auto mt-1.5 max-w-md text-sm text-muted-foreground">{message}</p>
      {onRetry && (
        <button
          type="button"
          onClick={onRetry}
          className="mt-4 rounded-lg border border-error/30 px-3.5 py-2 text-xs font-semibold text-error transition-colors hover:bg-error/10"
        >
          {retryLabel}
        </button>
      )}
    </div>
  );
}
