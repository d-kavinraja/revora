'use client';

import { useState } from 'react';
import Link from 'next/link';
import { usePathname, useRouter } from 'next/navigation';
import { FolderGit2, HardDrive } from 'lucide-react';

import { useAuthStore } from '@/store/useAuthStore';
import { control } from '@/lib/control-styles';
import { createLocalSession } from '@/lib/api';
import { LoaderIcon } from '@/components/ui/loader-icon';
import { useToast } from '@/components/ui/toaster';

/**
 * Local checkouts belong to the local workspace, which is a *different session*
 * from a GitHub one (its own user row, its own repositories). A GitHub session
 * that lands on `/local-repositories` therefore gets a mode switch instead of an
 * empty list it could never fill without leaving GitHub mode.
 */
export function LocalModeSwitchGuard({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const router = useRouter();
  const { toast } = useToast();
  const isLocalMode = useAuthStore((state) => state.isLocalMode);
  const isAuthenticated = useAuthStore((state) => state.isAuthenticated);
  const setAuth = useAuthStore((state) => state.setAuth);
  const [switching, setSwitching] = useState(false);

  const onLocalRoute =
    pathname === '/local-repositories' || pathname.startsWith('/local-repositories/');

  if (!onLocalRoute || isLocalMode || !isAuthenticated) {
    return <>{children}</>;
  }

  const switchMode = async () => {
    if (switching) return;
    setSwitching(true);
    try {
      // The local-session response replaces the GitHub cookie, so the two
      // modes can never be hybridised in one browser session.
      const session = await createLocalSession();
      setAuth(
        session.access_token,
        {
          ...session.user,
          image: session.user.image ?? session.user.avatar_url ?? undefined,
          github_username: session.user.github_username ?? undefined,
          onboarding_completed: Boolean(session.user.onboarding_completed),
        },
        { isLocalMode: true },
      );
      router.replace('/local-repositories');
      router.refresh();
    } catch (err) {
      setSwitching(false);
      toast({
        title: 'Local workspace unavailable',
        description:
          err instanceof Error
            ? err.message
            : 'Enable local repositories on this host to use the local workspace.',
        type: 'error',
      });
    }
  };

  return (
    <div className="mx-auto w-full max-w-[720px] p-4 md:p-6 lg:p-8">
      <section
        data-mode-switch-card
        className="admin-frame-elevated p-6 sm:p-8"
        aria-labelledby="mode-switch-title"
      >
        <span
          aria-hidden="true"
          className="flex h-11 w-11 items-center justify-center rounded-xl border border-border bg-surface-2 text-brand"
        >
          <FolderGit2 size={20} />
        </span>

        <h1
          id="mode-switch-title"
          className="mt-4 font-heading text-xl font-bold tracking-tight text-foreground sm:text-2xl"
        >
          Local Repositories are available in Local Workspace mode
        </h1>
        <p className="mt-2 max-w-[58ch] text-sm leading-relaxed text-muted-foreground">
          You are signed in with GitHub, where Revora works on cloud
          repositories. Local checkouts run in the local workspace, a separate
          host-only session that needs no GitHub account.
        </p>

        <div className="mt-6 flex flex-wrap items-center gap-2">
          <button
            type="button"
            data-switch-local
            onClick={() => void switchMode()}
            disabled={switching}
            className={control('primary', 'md')}
          >
            {switching ? (
              <LoaderIcon size={15} animate />
            ) : (
              <HardDrive size={15} />
            )}
            {switching ? 'Switching…' : 'Switch to Local Workspace'}
          </button>
          <Link href="/repositories" className={control('outline', 'md')}>
            <FolderGit2 size={15} />
            Back to GitHub Repositories
          </Link>
        </div>

        <p className="mt-5 border-t border-border pt-4 text-xs leading-relaxed text-muted-foreground">
          Switching keeps this GitHub session intact: sign back in with GitHub
          whenever you need cloud repositories or reviews.
        </p>
      </section>
    </div>
  );
}
