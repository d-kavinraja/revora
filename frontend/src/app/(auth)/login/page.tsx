'use client';

import { useEffect, useRef, useState, useSyncExternalStore } from 'react';

import Auth9 from '@/components/ui/auth-9';
import { StorageMigrationGate } from '@/components/shared/storage-migration-gate';
import { checkHealth, createLocalSession } from '@/lib/api';
import { featureState, usePlatformFeatures } from '@/lib/use-platform-features';
import { useAuthStore } from '@/store/useAuthStore';
import { isSafeInternalPath } from '@/lib/safe-redirect';
import {
  isGitHubConfigError,
  startGitHubOAuth,
} from '@/lib/github-oauth';

function subscribeToUrl(): () => void {
  // Static for the lifetime of this page; no subscription needed.
  return () => {};
}

type ServiceState = 'checking' | 'reachable' | 'unreachable';

/**
 * Sign-in page: Auth9 shell (components/ui/auth-9) wired to Revora's real
 * authentication paths — GitHub OAuth and, on self-hosted instances that
 * enable it, the local workspace. All state and hand-off handling stay here;
 * the Auth9 component is presentational.
 */
export default function LoginPage() {
  const [loadingConfig, setLoadingConfig] = useState(false);
  const [service, setService] = useState<ServiceState>('checking');
  const [showChecking, setShowChecking] = useState(false);
  const [githubError, setGithubError] = useState<string | null>(null);
  // Set when the backend reports GitHub OAuth as not configured: the notice
  // explains the situation instead of the generic failure message.
  const [githubNotice, setGithubNotice] = useState<{
    title: string;
    message: string;
    action: string;
    adminHref: string;
  } | null>(null);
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
    setGithubNotice(null);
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
      if (isGitHubConfigError(err)) {
        // The backend (authoritative) reports OAuth as not configured. Name
        // the missing settings, never their values; give administrators a
        // direct route to the Environment Manager (guarded by admin auth).
        setGithubNotice({
          title: 'GitHub sign-in is not configured',
          message:
            'GitHub authentication is currently unavailable because the required ' +
            'GitHub OAuth settings have not been configured' +
            (err.missingSettings.length
              ? ' (' + err.missingSettings.join(', ') + ')'
              : '') +
            '.',
          action:
            'Please contact your administrator to complete the GitHub configuration.',
          adminHref: '/admin/environment?tab=backend&group=' + encodeURIComponent('GitHub OAuth'),
        });
        window.requestAnimationFrame(() => githubAlertRef.current?.focus());
        return;
      }
      setGithubError(
        'GitHub sign-in could not be started. Try again, or use a local repository.',
      );
      window.requestAnimationFrame(() => githubAlertRef.current?.focus());
      setLoadingConfig(false);
    }
  };

  return (
    <Auth9
      disabledMessage={disabledMessage}
      serviceUnreachable={service === 'unreachable'}
      showChecking={showChecking && service === 'checking'}
      githubError={githubError}
      localError={localError}
      loadingGitHub={loadingConfig}
      loadingLocal={loadingLocal}
      showSwitchAccount={!showDisabledReason}
      localWorkspaceEnabled={localWorkspaceEnabled}
      githubNotice={githubNotice}
      onGitHubLogin={() => void handleGitHubLogin(showDisabledReason)}
      onSwitchAccount={() => void handleGitHubLogin(true)}
      onLocalWorkspace={() => void handleLocalWorkspace()}
      onRetryService={() => void verifyService()}
      disabledAlertRef={disabledAlertRef}
      githubAlertRef={githubAlertRef}
      localAlertRef={localAlertRef}
      storageGate={<StorageMigrationGate className="mb-4" />}
    />
  );
}
