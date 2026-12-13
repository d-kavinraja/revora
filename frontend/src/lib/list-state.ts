/**
 * The decision every data-backed section has to make, in one place.
 *
 * A failed request and an empty result are different facts, and rendering them
 * the same way is how a broken database used to look like an empty workspace:
 * "Failed to load reviews" appeared *above* "No reviews found — pull request
 * reviews will appear here once your repositories are active". The first tells
 * the user to retry; the second tells them to go do some work. Showing both is
 * worse than showing neither.
 *
 * Kept dependency-free and pure so it can be unit-tested with Node's runner
 * (`list-state.test.mjs`) and reused by every section.
 */

export type ListState = 'loading' | 'error' | 'empty' | 'ready';

export interface ListStateInput {
  isLoading: boolean;
  /** The query's error value (anything thrown). */
  error: unknown;
  /** Number of rows currently available for display. */
  count: number;
  /**
   * Rows from the last successful fetch, when the client kept them.
   * A refresh failure must not blank a section that has data.
   */
  retainedCount?: number;
}

/**
 * Decide what a list section should show.
 *
 * Order matters:
 * 1. an error wins over everything except…
 * 2. …already-rendered data, which is kept: a failed *refresh* must not destroy
 *    what the user is looking at (``ready`` with ``stale: true``);
 * 3. loading;
 * 4. empty vs ready.
 */
export function describeListState(input: ListStateInput): {
  state: ListState;
  stale: boolean;
} {
  const retained = Math.max(input.retainedCount ?? 0, 0);
  if (input.error) {
    if (retained > 0) return { state: 'ready', stale: true };
    return { state: 'error', stale: false };
  }
  if (input.isLoading) return { state: 'loading', stale: false };
  if (input.count <= 0) return { state: 'empty', stale: false };
  return { state: 'ready', stale: false };
}

/** Whether a section may render its legitimate "nothing here yet" state. */
export function showsEmptyState(input: ListStateInput): boolean {
  return describeListState(input).state === 'empty';
}

/**
 * Whether a section failed in a way the user can act on.
 *
 * A 401 is not "this section is broken": the session is over, and the shared
 * axios interceptor already routes to sign-in. Treating it as a section error
 * produced a flash of "Failed to load reviews" on the way to the login page.
 */
export function isSectionFailure(input: ListStateInput, status?: number | null): boolean {
  const { state } = describeListState(input);
  if (state !== 'error') return false;
  return !isAuthenticationFailure(status);
}

/** Statuses that mean "please sign in again", not "the backend is broken". */
export function isAuthenticationFailure(status?: number | null): boolean {
  return status === 401 || status === 403;
}
