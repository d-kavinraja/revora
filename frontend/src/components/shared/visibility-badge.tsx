'use client';

import {
  repositoryVisibility,
  visibilityLabel,
  visibilityTooltip,
  type RepositoryVisibility,
} from '@/lib/repository-visibility';

/**
 * Visibility chip for a repository card.
 *
 * Neutral theme tokens only, so it reads correctly in both themes. `unknown`
 * is shown explicitly (with the reason) rather than silently omitted: a reader
 * must be able to tell "we did not verify this" from "this is public".
 */
export function VisibilityBadge({
  repo,
  className = '',
}: {
  repo: { visibility?: string | null; is_private?: boolean | null };
  className?: string;
}) {
  const visibility: RepositoryVisibility = repositoryVisibility(repo);
  return (
    <span
      title={visibilityTooltip(visibility)}
      data-visibility={visibility}
      className={`px-1.5 py-0.5 rounded text-[11px] font-medium bg-muted/60 text-muted-foreground border border-border/50 ${className}`}
    >
      {visibilityLabel(visibility)}
    </span>
  );
}
