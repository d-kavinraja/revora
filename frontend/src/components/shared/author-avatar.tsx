'use client';

import { useState } from 'react';
import type { Commit, CommitDetail } from '@/lib/api';
import {
  commitAvatarSources,
  initialsFor,
  type CommitOwnerIdentity,
  type CommitViewerIdentity,
} from '@/lib/git-explorer';

/**
 * Commit author identity chip.
 *
 * Tries the backend avatar, then a GitHub noreply identity, then the signed-in
 * account or repository owner when the commit identity matches them, and only
 * shows initials when every candidate image fails to load.
 */
export function AuthorAvatar({
  author,
  viewer,
  owner,
  size = 24,
  className,
}: {
  author: Pick<Commit | CommitDetail, 'author_name' | 'author_email' | 'author_avatar'>;
  viewer?: CommitViewerIdentity | null;
  owner?: CommitOwnerIdentity | null;
  size?: number;
  className?: string;
}) {
  const [broken, setBroken] = useState<string[]>([]);
  const sources = commitAvatarSources(author, { viewer, owner });
  const src = sources.find((candidate) => !broken.includes(candidate)) ?? null;
  const label = author.author_name ?? 'Unknown author';

  if (!src) {
    return (
      <span
        aria-hidden="true"
        title={label}
        style={{ width: size, height: size }}
        className={`flex shrink-0 select-none items-center justify-center rounded-full border border-border bg-surface-3 font-semibold text-muted-foreground ${
          size >= 40 ? 'text-sm' : 'text-[10px]'
        } ${className ?? ''}`}
      >
        {initialsFor(author.author_name)}
      </span>
    );
  }

  return (
    // eslint-disable-next-line @next/next/no-img-element -- avatar URLs are resolved at runtime and fall through candidates on error
    <img
      src={src}
      alt={`${label} avatar`}
      title={label}
      width={size}
      height={size}
      loading="lazy"
      referrerPolicy="no-referrer"
      style={{ width: size, height: size }}
      className={`shrink-0 rounded-full border border-border bg-surface-3 object-cover ${className ?? ''}`}
      onError={() =>
        setBroken((prev) => (prev.includes(src) ? prev : [...prev, src]))
      }
    />
  );
}
