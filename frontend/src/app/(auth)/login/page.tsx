'use client';

import {
  useEffect,
  useRef,
  useState,
  useSyncExternalStore,
  type CSSProperties,
} from 'react';
import Link from 'next/link';
import {
  ArrowLeft,
  ArrowLeftRight,
  CircleAlert,
  HardDrive,
  RefreshCw,
  ShieldCheck,
  TriangleAlert,
} from 'lucide-react';

import { AuthBackdrop } from '@/components/auth/auth-stage';
import { StorageMigrationGate } from '@/components/shared/storage-migration-gate';
import { LoaderIcon } from '@/components/ui/loader-icon';
import { checkHealth, createLocalSession } from '@/lib/api';
import { featureState, usePlatformFeatures } from '@/lib/use-platform-features';
import { useAuthStore } from '@/store/useAuthStore';
import { isSafeInternalPath } from '@/lib/safe-redirect';
import { startGitHubOAuth } from '@/lib/github-oauth';
import { cn } from '@/lib/utils';

function subscribeToUrl(): () => void {
  // Static for the lifetime of this page; no subscription needed.
  return () => {};
}

type ServiceState = 'checking' | 'reachable' | 'unreachable';

const GITHUB_MARK_PATH =
  'M12 .5C5.73.5.9 5.33.9 11.6c0 4.9 3.17 9.05 7.58 10.53.55.1.76-.24.76-.53v-1.87c-3.08.68-3.73-1.29-3.73-1.29-.51-1.29-1.24-1.63-1.24-1.63-1.01-.69.08-.68.08-.68 1.12.08 1.71 1.15 1.71 1.15 1 1.72 2.63 1.22 3.27.94.1-.73.39-1.24.71-1.52-2.46-.28-5.05-1.23-5.05-5.48 0-1.21.43-2.21 1.14-2.99-.11-.28-.49-1.41.11-2.94 0 0 .93-.3 3.05 1.15a10.5 10.5 0 0 1 5.55 0c2.12-1.45 3.05-1.15 3.05-1.15.6 1.53.22 2.66.11 2.94.71.78 1.14 1.78 1.14 2.99 0 4.26-2.6 5.19-5.07 5.47.4.35.76 1.03.76 2.08v3.09c0 .3.2.65.77.53A11.1 11.1 0 0 0 23.1 11.6C23.1 5.33 18.27.5 12 .5Z';

function GithubMark({ className }: { className?: string }) {
  return (
    <svg
      viewBox="0 0 24 24"
      fill="currentColor"
      aria-hidden="true"
      className={className}
    >
      <path d={GITHUB_MARK_PATH} />
    </svg>
  );
}

// The filled button uses the solid brand pair: near-white labels stay above
// 4.5:1 in both themes, unlike the lighter `--brand` accent.
const PRIMARY_BUTTON = [
  'flex h-12 w-full items-center justify-center gap-2.5 rounded-lg',
  'border border-transparent bg-brand-solid text-sm font-semibold text-brand-foreground',
  'shadow-[inset_0_1px_0_rgba(255,255,255,0.14)]',
  'transition-[background-color,box-shadow,transform] duration-150',
  'hover:bg-brand-solid-hover',
  'active:translate-y-px',
  'focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand',
  'focus-visible:ring-offset-2 focus-visible:ring-offset-[var(--card)]',
  'disabled:cursor-wait disabled:opacity-70',
].join(' ');

const QUIET_BUTTON = [
  'flex min-h-11 w-full items-center justify-center gap-2 rounded-lg',
  'border border-transparent text-[13px] font-medium text-muted-foreground',
  'transition-colors duration-150',
  'hover:bg-surface-2 hover:text-foreground',
  'focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand/60',
  'focus-visible:ring-offset-2 focus-visible:ring-offset-[var(--card)]',
  'disabled:cursor-wait disabled:opacity-50',
].join(' ');

const OUTLINE_BUTTON = [
  'flex h-11 w-full items-center justify-center gap-2 rounded-lg',
  'border border-border bg-transparent text-[13px] font-semibold text-foreground',
  'transition-colors duration-150',
  'hover:border-brand/40 hover:bg-surface-2',
  'focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand/60',
  'focus-visible:ring-offset-2 focus-visible:ring-offset-[var(--card)]',
  'disabled:cursor-wait disabled:opacity-50',
].join(' ');

export default function LoginPage() {
  const [loadingConfig, setLoadingConfig] = useState(false);
  const [service, setService] = useState<ServiceState>('checking');
  const [showChecking, setShowChecking] = useState(false);
  const [githubError, setGithubError] = useState<string | null>(null);
  const [localError, setLocalError] = useState<string | null>(null);
  const serviceTimerRef = useRef<number | null>(null);
  const disabledReasonRef = useRef<boolean | null>(null);
  const githubAlertRef = useRef<HTMLDivElement>(null);
  const localAlertRef = useRef<HTMLDivElement>(null);
  const disabledAlertRef = useRef<HTMLDivElement>(null);

  // The ?reason=disabled flag is one-shot: it is read once per mount (the effect
  // below rewrites the URL immediately afterwards), and the ref keeps that
  // snapshot stable across renders. Scoping it to the mount - rather than the
  // module - means a client-side navigation back to /login cannot inherit a
  // stale banner from an earlier disabled-account attempt.
  const getDisabledReason = () => {
    if (disabledReasonRef.current === null) {
      disabledReasonRef.current =
        typeof window !== 'undefined' &&
        new URLSearchParams(window.location.search).get('reason') === 'disabled';
    }
    return disabledReasonRef.current;
  };
  // The SSR snapshot is false, so React flips the banner on after hydration
  // without a mismatch; no effect sets state.
  const showDisabledReason = useSyncExternalStore(
    subscribeToUrl,
    getDisabledReason,
    () => false,
  );
  const disabledMessage = showDisabledReason
    ? 'Your account has been disabled. Please contact the administrator for assistance.'
    : null;
  const { setAuth } = useAuthStore();
  const { data: features } = usePlatformFeatures();
  // The workspace is offered only where the backend can honour it (self-hosted,
  // local repositories enabled and LOCAL_NO_AUTH_MODE on).
  const localWorkspaceEnabled =
    featureState(features, 'local_workspace').status === 'enabled';
  const [loadingLocal, setLoadingLocal] = useState(false);
  // True once we have handed the browser off to GitHub. Used to tell an
  // in-flight start apart from a stale spinner after the user comes back.
  const redirectingRef = useRef(false);
  const resetTimerRef = useRef<number | null>(null);

  const releaseRedirect = () => {
    if (resetTimerRef.current !== null) {
      window.clearTimeout(resetTimerRef.current);
      resetTimerRef.current = null;
    }
    if (!redirectingRef.current) return;
    redirectingRef.current = false;
    setLoadingConfig(false);
  };

  /**
   * `startGitHubOAuth` ends with a full-page `location.href` navigation. If the
   * user cancels on GitHub and returns with the browser Back button, the page is
   * restored from the back/forward cache: the JS heap survives, so this
   * component's `loadingConfig` state survives too and the button would stay
   * permanently disabled. Reset on bfcache restore, on returning to the tab,
   * and via a timer as a final safety net.
   */
  useEffect(() => {
    const onPageShow = (event: PageTransitionEvent) => {
      if (event.persisted) releaseRedirect();
    };
    const onVisibilityChange = () => {
      if (document.visibilityState === 'visible') releaseRedirect();
    };

    window.addEventListener('pageshow', onPageShow);
    document.addEventListener('visibilitychange', onVisibilityChange);
    return () => {
      window.removeEventListener('pageshow', onPageShow);
      document.removeEventListener('visibilitychange', onVisibilityChange);
      if (resetTimerRef.current !== null) {
        window.clearTimeout(resetTimerRef.current);
        resetTimerRef.current = null;
      }
    };
  }, []);

  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    if (params.get('reason') === 'disabled') {
      params.delete('reason');
      const qs = params.toString();
      window.history.replaceState(
        {},
        '',
        window.location.pathname + (qs ? '?' + qs : ''),
      );
    }
  }, []);

  // A disabled account is a terminal state the user did not choose: move focus
  // to the explanation once it appears (after hydration reads the one-shot
  // query flag) instead of leaving focus on the document body.
  useEffect(() => {
    if (!showDisabledReason) return;
    const frame = window.requestAnimationFrame(() => {
      // Never pull focus away from something the user already reached.
      const active = document.activeElement;
      if (active && active !== document.body) return;
      disabledAlertRef.current?.focus();
    });
    return () => window.cancelAnimationFrame(frame);
  }, [showDisabledReason]);

  // A quiet reachability readout: it stays invisible unless the probe is slow or
  // the API is asleep, so the default page carries no engineering status noise.
  useEffect(() => {
    let cancelled = false;
    serviceTimerRef.current = window.setTimeout(() => {
      if (!cancelled) setShowChecking(true);
    }, 2500);

    void checkHealth().then((alive) => {
      if (cancelled) return;
      if (serviceTimerRef.current !== null) {
        window.clearTimeout(serviceTimerRef.current);
        serviceTimerRef.current = null;
      }
      setService(alive ? 'reachable' : 'unreachable');
      setShowChecking(false);
    });

    return () => {
      cancelled = true;
      if (serviceTimerRef.current !== null) {
        window.clearTimeout(serviceTimerRef.current);
        serviceTimerRef.current = null;
      }
    };
  }, []);

  const verifyService = async () => {
    setService('checking');
    setShowChecking(false);
    const alive = await checkHealth();
    setService(alive ? 'reachable' : 'unreachable');
  };

  const handleLocalWorkspace = async () => {
    // Same synchronous double-submit guard as the GitHub hand-off.
    if (loadingLocal || loadingConfig) return;
    setLocalError(null);
    setLoadingLocal(true);
    try {
      const session = await createLocalSession();
      setAuth(
        session.access_token,
        {
          ...session.user,
          image:
            session.user.image ?? session.user.avatar_url ?? undefined,
          github_username: session.user.github_username ?? undefined,
          onboarding_completed: Boolean(session.user.onboarding_completed),
        },
        { isLocalMode: true },
      );
      // Land straight in the workspace: no dashboard detour, no dead ends.
      window.location.href = '/local-repositories';
    } catch (err) {
      setLoadingLocal(false);
      setLocalError(
        err instanceof Error
          ? err.message
          : 'Enable local repositories on this host to use the local workspace.',
      );
      window.requestAnimationFrame(() => localAlertRef.current?.focus());
    }
  };

  const handleGitHubLogin = async (switchAccount = false) => {
    // Synchronous guard: a fast second click can land before React applies the
    // button's disabled attribute, and two concurrent OAuth starts would mint
    // two states - the second invalidating the first.
    if (redirectingRef.current || loadingLocal) return;
    setGithubError(null);
    setLoadingConfig(true);
    redirectingRef.current = true;
    // Safety net: if the hand-off to GitHub never happens (navigation blocked,
    // popup stripped, network stalls), release the spinner so the button can
    // never stay disabled.
    if (resetTimerRef.current !== null) {
      window.clearTimeout(resetTimerRef.current);
    }
    resetTimerRef.current = window.setTimeout(releaseRedirect, 10_000);
    try {
      // Remember where the user was headed (guards append ?redirect=) so the
      // OAuth round-trip can return them there instead of always going to the
      // dashboard. Only safe internal paths are kept; anything else is cleared.
      const intended = new URLSearchParams(window.location.search).get(
        'redirect',
      );
      if (isSafeInternalPath(intended)) {
        sessionStorage.setItem('revora_post_login_redirect', intended);
      } else {
        sessionStorage.removeItem('revora_post_login_redirect');
      }
      await startGitHubOAuth({ switchAccount });
    } catch (err) {
      console.error('Failed to start GitHub sign-in', err);
      releaseRedirect();
      setGithubError(
        'GitHub sign-in could not be started. Try again, or use a local repository.',
      );
      window.requestAnimationFrame(() => githubAlertRef.current?.focus());
      setLoadingConfig(false);
    }
  };

  return (
    <div className="relative w-full">
      <AuthBackdrop />

      <div className="relative z-10 mx-auto grid w-full max-w-[1080px] items-center gap-10 px-5 py-9 sm:px-8 sm:py-12 lg:grid-cols-[minmax(0,1fr)_420px] lg:gap-16 xl:gap-20">
        {/* Sign-in control. First in the DOM so the task is reachable without
            scrolling past the product statement on small screens. */}
        <section
          className="auth-rise order-1 mx-auto w-full max-w-[420px] lg:order-2 lg:mx-0 lg:max-w-none"
          style={{ '--auth-delay': '60ms' } as CSSProperties}
          aria-labelledby="signin-title"
        >
          {/* Both entry paths - GitHub sign-in and local workspace - are blocked
              while a PostgreSQL -> JSON export is outstanding, so the prompt sits
              above the card rather than inside either button. */}
          <StorageMigrationGate className="mb-4" />

          <div className="auth-panel overflow-hidden p-6 sm:p-8">
            <h1
              id="signin-title"
              className="text-[1.625rem] font-semibold leading-[1.2] tracking-[-0.02em] text-foreground"
            >
              Sign in to Revora
            </h1>
            <p className="mt-2 max-w-[34ch] text-sm leading-relaxed text-muted-foreground">
              {disabledMessage
                ? 'Choose a different account to continue.'
                : 'Continue with the GitHub account that installed Revora-PR.'}
            </p>

            {disabledMessage && (
              <div
                ref={disabledAlertRef}
                tabIndex={-1}
                role="alert"
                className="mt-5 border-l-2 border-error/50 pl-3.5 focus:outline-none focus-visible:ring-2 focus-visible:ring-brand/60 focus-visible:ring-offset-2 focus-visible:ring-offset-[var(--card)]"
              >
                <p className="text-[10px] font-semibold uppercase tracking-[0.09em] text-error">
                  Account disabled
                </p>
                <p className="mt-1.5 text-xs leading-relaxed text-foreground/85">
                  {disabledMessage}
                </p>
              </div>
            )}

            {service === 'unreachable' && (
              <div role="alert" className="mt-5 border-l-2 border-warning/60 pl-3.5">
                <p className="flex items-start gap-2 text-xs leading-relaxed text-foreground/90">
                  <TriangleAlert
                    size={14}
                    className="mt-0.5 shrink-0 text-warning"
                    aria-hidden="true"
                  />
                  <span>
                    GitHub sign-in is unavailable right now. Try again
                    {localWorkspaceEnabled
                      ? ', or use a local repository below.'
                      : ' in a moment.'}
                  </span>
                </p>
                <button
                  type="button"
                  onClick={() => void verifyService()}
                  className="mt-2 inline-flex min-h-8 items-center gap-1.5 rounded-md text-[11px] font-medium text-brand transition-colors hover:text-brand-hover focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand/60 focus-visible:ring-offset-2 focus-visible:ring-offset-[var(--card)]"
                >
                  <RefreshCw size={12} aria-hidden="true" />
                  Check again
                </button>
              </div>
            )}

            {githubError && (
              <div
                ref={githubAlertRef}
                tabIndex={-1}
                role="alert"
                className="mt-5 border-l-2 border-error/50 pl-3.5 focus:outline-none focus-visible:ring-2 focus-visible:ring-brand/60 focus-visible:ring-offset-2 focus-visible:ring-offset-[var(--card)]"
              >
                <p className="flex items-start gap-2 text-xs leading-relaxed text-foreground/90">
                  <CircleAlert
                    size={14}
                    className="mt-0.5 shrink-0 text-error"
                    aria-hidden="true"
                  />
                  <span>{githubError}</span>
                </p>
              </div>
            )}

            <div className="mt-6 space-y-1.5">
              <button
                type="button"
                onClick={() => void handleGitHubLogin(showDisabledReason)}
                aria-busy={loadingConfig}
                aria-describedby="github-trust"
                disabled={loadingConfig || loadingLocal}
                className={PRIMARY_BUTTON}
              >
                <span className="flex h-[18px] w-[18px] items-center justify-center">
                  {loadingConfig ? (
                    <LoaderIcon size={16} animate />
                  ) : (
                    <GithubMark className="h-[18px] w-[18px]" />
                  )}
                </span>
                {loadingConfig
                  ? 'Connecting to GitHub'
                  : showDisabledReason
                    ? 'Sign in with another account'
                    : 'Continue with GitHub'}
              </button>

              {!showDisabledReason && (
                <button
                  type="button"
                  onClick={() => void handleGitHubLogin(true)}
                  aria-busy={loadingConfig}
                  disabled={loadingConfig || loadingLocal}
                  className={QUIET_BUTTON}
                >
                  <ArrowLeftRight size={14} aria-hidden="true" />
                  Use a different account
                </button>
              )}
            </div>

            {showChecking && service === 'checking' && (
              <p
                role="status"
                className="mt-3 flex items-center gap-2 text-[11px] leading-relaxed text-muted-foreground"
              >
                <span
                  className="h-1.5 w-1.5 shrink-0 rounded-full bg-muted-foreground/50"
                  aria-hidden="true"
                />
                Checking sign-in service…
              </p>
            )}

            <div
              id="github-trust"
              className="mt-5 flex items-start gap-2 border-t border-border pt-4 text-xs leading-relaxed text-muted-foreground"
            >
              <ShieldCheck
                size={14}
                className="mt-0.5 shrink-0 text-success"
                aria-hidden="true"
              />
              <span>Revora never sees your GitHub password.</span>
            </div>

            {localWorkspaceEnabled ? (
              <div
                data-local-workspace-card
                className="mt-6 border-t border-border pt-5"
              >
                <p
                  id="local-workspace-note"
                  className="text-xs font-medium text-foreground"
                >
                  Working locally?
                </p>
                <p className="mt-1.5 text-xs leading-relaxed text-muted-foreground">
                  Open a repository on this machine. GitHub features stay off
                  until you sign in.
                </p>

                <button
                  type="button"
                  data-continue-local
                  onClick={() => void handleLocalWorkspace()}
                  aria-busy={loadingLocal}
                  aria-describedby="local-workspace-note"
                  disabled={loadingLocal || loadingConfig}
                  className={cn(OUTLINE_BUTTON, 'mt-3')}
                >
                  <span className="flex h-4 w-4 items-center justify-center">
                    {loadingLocal ? (
                      <LoaderIcon size={15} animate />
                    ) : (
                      <HardDrive size={15} aria-hidden="true" />
                    )}
                  </span>
                  {loadingLocal
                    ? 'Opening workspace'
                    : 'Use a local repository'}
                </button>

                {localError && (
                  <div
                    ref={localAlertRef}
                    tabIndex={-1}
                    role="alert"
                    className="mt-3 border-l-2 border-error/50 pl-3.5 text-xs leading-relaxed text-foreground/85 focus:outline-none focus-visible:ring-2 focus-visible:ring-brand/60 focus-visible:ring-offset-2 focus-visible:ring-offset-[var(--card)]"
                  >
                    {localError}
                  </div>
                )}
              </div>
            ) : null}
          </div>

          <div className="mt-4 flex justify-center">
            <Link
              href="/"
              className="inline-flex min-h-11 items-center gap-1.5 rounded-lg px-3 text-xs font-medium text-muted-foreground transition-colors hover:bg-surface-2 hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand/60 focus-visible:ring-offset-2 focus-visible:ring-offset-[var(--background)]"
            >
              <ArrowLeft size={14} aria-hidden="true" />
              Back to main page
            </Link>
          </div>
        </section>

        <section
          className="auth-rise order-2 mx-auto max-w-[420px] lg:order-1 lg:mx-0 lg:max-w-xl lg:self-center"
          style={{ '--auth-delay': '160ms' } as CSSProperties}
          aria-labelledby="signin-headline"
        >
          <h2
            id="signin-headline"
            className="font-heading text-[1.625rem] font-semibold leading-[1.08] tracking-[-0.02em] text-balance text-foreground sm:text-[2rem] lg:text-[clamp(2rem,3vw,2.5rem)]"
          >
            Reviews that read the whole repository.
          </h2>
          <p className="mt-4 hidden max-w-[44ch] text-[15px] leading-relaxed text-muted-foreground lg:block">
            Full-repository context, then every finding checked against the
            source before it posts.
          </p>

          <figure className="auth-receipt mt-8 hidden lg:block">
            <figcaption className="font-mono text-[10px] font-medium uppercase tracking-[0.12em] text-muted-foreground">
              Verification receipt
            </figcaption>
            <div className="mt-3 flex items-center justify-between gap-4 font-mono text-[11px] text-muted-foreground">
              <span>pull/4812</span>
              <span className="truncate text-right">src/auth/session.ts</span>
            </div>
            <p className="mt-3 text-[15px] leading-snug text-foreground">
              Token refresh can race the request interceptor.
            </p>
            <div className="mt-4 flex items-center gap-2 text-[11px] text-muted-foreground">
              <span
                className="auth-verified h-1.5 w-1.5 rounded-full bg-success"
                aria-hidden="true"
              />
              <span>Verified against source</span>
              <span className="ml-auto font-mono tabular-nums text-foreground">
                96%
              </span>
            </div>
          </figure>

          <div className="mt-8 hidden items-start gap-3 border-t border-border pt-5 lg:flex">
            <GithubMark className="mt-0.5 h-4 w-4 shrink-0 text-foreground/50" />
            <p className="max-w-[44ch] text-xs leading-relaxed text-muted-foreground">
              Access is managed by the{' '}
              <span className="font-medium text-foreground">Revora-PR</span>{' '}
              GitHub App. You choose which repositories it can read.
            </p>
          </div>
        </section>
      </div>
    </div>
  );
}
