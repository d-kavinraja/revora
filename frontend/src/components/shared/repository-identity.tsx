'use client';

import { useState } from 'react';
import { VisibilityBadge } from '@/components/shared/visibility-badge';
import { safeAvatarUrl } from '@/lib/git-explorer';
import { useAuthStore } from '@/store/useAuthStore';

/**
 * One repository identity block for every surface.
 *
 * `/local-repositories`, `/local-repositories/[id]` and the analysis workspace
 * must read as the same repository, so owner, `owner / repo` heading, avatar
 * and the Local / GitHub / visibility pills all come from here instead of being
 * rebuilt per page. The avatar chain is always:
 *
 *   1. the verified GitHub owner avatar (from the repository remote)
 *   2. `https://github.com/<owner>.png` for the resolved owner login
 *   3. the signed-in user's profile image
 *
 * Each candidate is tried in order and a failed image falls through, so a
 * private or renamed remote never leaves a broken frame.
 */

/**
 * Avatar scale. `card` reads at list density, `hero` anchors the tall
 * breadcrumb + title + metadata block on the details and analysis headers.
 */
const AVATAR_SIZES = {
  card: 'h-12 w-12 text-sm',
  hero: 'h-16 w-16 text-lg sm:h-[72px] sm:w-[72px] sm:text-xl',
  md: 'h-11 w-11 text-sm',
  sm: 'h-9 w-9 text-xs',
} as const;

const AVATAR_RADIUS = {
  card: 'rounded-full',
  hero: 'rounded-2xl',
  md: 'rounded-full',
  sm: 'rounded-full',
} as const;

const AVATAR_CHROME = {
  card: 'ring-1 ring-border',
  hero: 'ring-1 ring-border shadow-sm',
  md: 'border border-border',
  sm: 'border border-border',
} as const;

export type IdentityAvatarSize = keyof typeof AVATAR_SIZES;

export function RepositoryAvatar({
  sources,
  fallback,
  label,
  size = 'md',
  className = '',
}: {
  sources: Array<string | null | undefined>;
  fallback: string;
  label: string;
  size?: IdentityAvatarSize;
  className?: string;
}) {
  const [broken, setBroken] = useState<string[]>([]);
  const candidates = sources.filter(
    (url): url is string => Boolean(url) && !broken.includes(url as string),
  );
  const src = candidates[0] ?? null;
  const frame = `${AVATAR_SIZES[size]} ${AVATAR_RADIUS[size]} ${AVATAR_CHROME[size]} shrink-0 overflow-hidden bg-surface-2`;

  if (!src) {
    return (
      <span
        aria-hidden="true"
        className={`${frame} flex select-none items-center justify-center font-bold text-muted-foreground ${className}`}
      >
        {fallback}
      </span>
    );
  }

  return (
    <span className={`${frame} ${className}`}>
      {/* eslint-disable-next-line @next/next/no-img-element -- owner/profile avatars are external URLs outside next/image remotePatterns */}
      <img
        src={src}
        alt={`${label} avatar`}
        className="h-full w-full object-cover"
        referrerPolicy="no-referrer"
        loading="lazy"
        onError={() =>
          setBroken((prev) => (prev.includes(src) ? prev : [...prev, src]))
        }
      />
    </span>
  );
}

/** GitHub logins: alphanumerics and single hyphens, no leading/trailing hyphen. */
const GITHUB_LOGIN_RE = /^[A-Za-z0-9](?:[A-Za-z0-9]|-(?=[A-Za-z0-9])){0,38}$/;

/** The avatar source chain every repository surface shares. */
export function repositoryAvatarSources({
  githubAvatarUrl,
  owner,
  userAvatarUrl,
}: {
  githubAvatarUrl?: string | null;
  owner?: string | null;
  userAvatarUrl?: string | null;
}): Array<string | null> {
  const login = (owner ?? '').trim();
  return [
    safeAvatarUrl(githubAvatarUrl),
    // 160px covers the 72px hero on 2x displays without pixelation. Only a
    // syntactically valid login is worth a request: placeholders such as
    // `local` or a root-folder label would 404 and delay the profile image.
    login && GITHUB_LOGIN_RE.test(login) && login.toLowerCase() !== 'local'
      ? `https://github.com/${login}.png?size=160`
      : null,
    safeAvatarUrl(userAvatarUrl),
  ];
}

function IdentityPill({
  children,
  className = '',
  title,
}: {
  children: React.ReactNode;
  className?: string;
  title?: string;
}) {
  return (
    <span
      title={title}
      className={`rounded border border-border/50 bg-muted/60 px-1.5 py-0.5 text-[10px] font-medium uppercase tracking-wide text-muted-foreground ${className}`}
    >
      {children}
    </span>
  );
}

export function RepositoryIdentity({
  owner,
  name,
  githubAvatarUrl,
  isLocal = false,
  hasGithub = false,
  visibility,
  isPrivate,
  fileCount,
  subtitle,
  identity,
  headingLevel = 'h2',
  titleClassName = 'text-base',
  avatarSize = 'card',
  className = '',
  children,
}: {
  /** Resolved owner login (GitHub owner, root label, or `local`). */
  owner?: string | null;
  name: string;
  githubAvatarUrl?: string | null;
  isLocal?: boolean;
  hasGithub?: boolean;
  visibility?: string | null;
  isPrivate?: boolean | null;
  fileCount?: number | null;
  subtitle?: React.ReactNode;
  /** Full label for the avatar's alt text. */
  identity?: string;
  headingLevel?: 'h1' | 'h2' | 'h3';
  titleClassName?: string;
  avatarSize?: IdentityAvatarSize;
  className?: string;
  /** Extra pills or status rows shown under the metadata pills. */
  children?: React.ReactNode;
}) {
  const userAvatarUrl = useAuthStore((state) => state.user?.image ?? null);
  const Heading = headingLevel;
  const ownerLabel = owner?.trim() || null;

  return (
    <div
      data-repository-identity
      className={`flex min-w-0 items-start ${
        avatarSize === 'hero' ? 'gap-4 sm:gap-5' : 'gap-3'
      } ${className}`}
    >
      <RepositoryAvatar
        sources={repositoryAvatarSources({
          githubAvatarUrl,
          owner: ownerLabel,
          userAvatarUrl,
        })}
        fallback={(name.charAt(0) || ownerLabel?.charAt(0) || '?').toUpperCase()}
        label={identity ?? (ownerLabel ? `${ownerLabel}/${name}` : name)}
        size={avatarSize}
      />
      <div className="min-w-0">
        <div className="flex flex-wrap items-baseline gap-x-1.5">
          {ownerLabel ? (
            <>
              <span className="font-mono text-xs font-medium text-muted-foreground">
                {ownerLabel}
              </span>
              <span aria-hidden="true" className="text-xs text-muted-foreground">
                /
              </span>
            </>
          ) : null}
          <Heading
            className={`truncate font-heading font-bold tracking-tight text-foreground ${titleClassName}`}
          >
            {name}
          </Heading>
        </div>

        {subtitle ? (
          <p className="mt-0.5 max-w-[70ch] text-xs leading-relaxed text-muted-foreground">
            {subtitle}
          </p>
        ) : null}

        <div className="mt-1.5 flex flex-wrap items-center gap-1.5">
          {isLocal ? <IdentityPill>Local</IdentityPill> : null}
          {hasGithub ? <IdentityPill>GitHub</IdentityPill> : null}
          <VisibilityBadge repo={{ visibility, is_private: isPrivate }} />
          {typeof fileCount === 'number' ? (
            <IdentityPill
              className="font-mono normal-case tracking-normal"
              title="Indexed files"
            >
              {fileCount.toLocaleString()} file{fileCount === 1 ? '' : 's'}
            </IdentityPill>
          ) : null}
        </div>

        {children}
      </div>
    </div>
  );
}
