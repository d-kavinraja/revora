/**
 * Repository visibility helpers.
 *
 * `visibility` is the single source of truth on the backend
 * (`public` | `private` | `internal` | `unknown`); `is_private` is only ever a
 * derived boolean and is `null` while nothing verified it. A missing value is
 * therefore *unknown*, never "Private" and never "Public".
 */

export type RepositoryVisibility = 'public' | 'private' | 'internal' | 'unknown';

export const VISIBILITY_UNKNOWN_TOOLTIP =
  'Visibility could not be verified from the GitHub remote';

const KNOWN: ReadonlyArray<RepositoryVisibility> = ['public', 'private', 'internal'];

export function normalizeVisibility(value: string | null | undefined): RepositoryVisibility {
  if (typeof value === 'string') {
    const lowered = value.trim().toLowerCase();
    if ((KNOWN as ReadonlyArray<string>).includes(lowered)) {
      return lowered as RepositoryVisibility;
    }
  }
  return 'unknown';
}

/** Best-known visibility for any repository-shaped object. */
export function repositoryVisibility(repo: {
  visibility?: string | null;
  is_private?: boolean | null;
}): RepositoryVisibility {
  const explicit = normalizeVisibility(repo.visibility);
  if (explicit !== 'unknown') return explicit;
  // Only fall back to the boolean when it was actually reported.
  if (repo.is_private === true) return 'private';
  if (repo.is_private === false) return 'public';
  return 'unknown';
}

export function visibilityLabel(visibility: RepositoryVisibility): string {
  if (visibility === 'public') return 'Public';
  if (visibility === 'private') return 'Private';
  if (visibility === 'internal') return 'Internal';
  return 'Unknown';
}

export function visibilityTooltip(visibility: RepositoryVisibility): string {
  if (visibility === 'unknown') return VISIBILITY_UNKNOWN_TOOLTIP;
  if (visibility === 'public') return 'Public repository (verified from the GitHub remote)';
  if (visibility === 'internal') return 'Internal repository (visible to the organisation)';
  return 'Private repository (verified from the GitHub remote)';
}
