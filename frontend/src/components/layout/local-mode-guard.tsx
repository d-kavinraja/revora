'use client';

import Link from 'next/link';
import { usePathname } from 'next/navigation';
import { FolderGit2 } from 'lucide-react';

/** Inline GitHub mark (same primitive the header uses; lucide has no mark). */
function GithubMark({ size = 15 }: { size?: number }) {
  return (
    <svg
      xmlns="http://www.w3.org/2000/svg"
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="currentColor"
      aria-hidden="true"
    >
      <path d="M12 .5C5.73.5.9 5.33.9 11.6c0 4.9 3.17 9.05 7.58 10.53.55.1.76-.24.76-.53v-1.87c-3.08.68-3.73-1.29-3.73-1.29-.51-1.29-1.24-1.63-1.24-1.63-1.01-.69.08-.68.08-.68 1.12.08 1.71 1.15 1.71 1.15 1 1.72 2.63 1.22 3.27.94.1-.73.39-1.24.71-1.52-2.46-.28-5.05-1.23-5.05-5.48 0-1.21.43-2.21 1.14-2.99-.11-.28-.49-1.41.11-2.94 0 0 .93-.3 3.05 1.15a10.5 10.5 0 0 1 5.55 0c2.12-1.45 3.05-1.15 3.05-1.15.6 1.53.22 2.66.11 2.94.71.78 1.14 1.78 1.14 2.99 0 4.26-2.6 5.19-5.07 5.47.4.35.76 1.03.76 2.08v3.09c0 .3.2.65.77.53A11.1 11.1 0 0 0 23.1 11.6C23.1 5.33 18.27.5 12 .5Z" />
    </svg>
  );
}

import { useAuthStore } from '@/store/useAuthStore';
import { control } from '@/lib/control-styles';

/**
 * Routes that work in the zero-sign-in local workspace.
 *
 * Everything else needs a GitHub account (cloud repositories, reviews, sync),
 * so a direct visit gets an explanation instead of a page that fails halfway
 * through a request. Dashboard, Usage and Analytics are allowed because local
 * mode serves them from local repository data and telemetry rather than the
 * cloud platform.
 */
export const LOCAL_MODE_ROUTES = [
  '/dashboard',
  // In-app documentation: static content, no backend data, so it works in
  // every session state.
  '/docs',
  '/local-repositories',
  '/usage',
  '/analytics',
  '/chat',
  '/guide',
  '/settings/api-keys',
  '/settings/providers',
  '/settings/kllm',
  // Retired user route: it renders a redirect (admin console for admins, kLLM
  // settings for everyone else). Allowed through the guard so a bookmark moves
  // the reader instead of refusing with a GitHub message.
  '/settings/kllm-cloud',
  '/settings/health',
] as const;

export function isAllowedInLocalMode(pathname: string): boolean {
  if (LOCAL_MODE_ROUTES.some((route) => pathname === route || pathname.startsWith(`${route}/`))) {
    return true;
  }
  // Reviews are a GitHub surface, but a review started from a local checkout
  // opens the normal review page. A local session may read its own review, so
  // the canonical review route stays reachable while the list stays closed.
  return /^\/reviews\/[^/]+\/?$/.test(pathname);
}

/**
 * Refuses GitHub-only surfaces to a local-only session.
 *
 * Rendered once by the dashboard layout so every route is covered, including
 * deep links and bookmarks a local user could never have reached by clicking.
 */
export function LocalModeGuard({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const isLocalMode = useAuthStore((state) => state.isLocalMode);
  const isAuthenticated = useAuthStore((state) => state.isAuthenticated);

  if (!isLocalMode || !isAuthenticated || isAllowedInLocalMode(pathname)) {
    return <>{children}</>;
  }
  return (
    <div className="mx-auto w-full max-w-[720px] p-4 md:p-6 lg:p-8">
      <section className="admin-frame-elevated p-6 sm:p-8">
        <span
          aria-hidden="true"
          className="flex h-11 w-11 items-center justify-center rounded-xl border border-border bg-surface-2 text-brand"
        >
          <FolderGit2 size={20} />
        </span>

        <h1 className="mt-4 font-heading text-xl font-bold tracking-tight text-foreground sm:text-2xl">
          This section requires GitHub sign-in
        </h1>
        <p className="mt-2 max-w-[58ch] text-sm leading-relaxed text-muted-foreground">
          You are in the local workspace, which only sees checkouts on this
          machine. Repositories, reviews and sync need a GitHub account connect
          to the Revora GitHub App.
        </p>

        <div className="mt-6 flex flex-wrap items-center gap-2">
          <Link href="/login" className={control('primary', 'md')}>
            <GithubMark />
            Sign in with GitHub
          </Link>
          <Link href="/local-repositories" className={control('outline', 'md')}>
            <FolderGit2 size={15} />
            Back to Local Repositories
          </Link>
        </div>

        <p className="mt-5 border-t border-border pt-4 text-xs leading-relaxed text-muted-foreground">
          Your local repositories, review history and provider keys stay
          attached to this host, whether or not you sign in.
        </p>
      </section>
    </div>
  );
}
