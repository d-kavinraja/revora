'use client';

import { useEffect, useState } from 'react';
import { usePathname, useRouter } from 'next/navigation';
import { Sidebar } from '@/components/layout/sidebar';
import { LocalModeGuard } from '@/components/layout/local-mode-guard';
import { LocalModeSwitchGuard } from '@/components/layout/local-mode-switch-guard';
import { DotGrid } from '@/components/ui/DotGrid';
import TargetCursor from '@/components/ui/TargetCursor';
import { useThemeStore } from '@/store/useThemeStore';
import { useAuthStore } from '@/store/useAuthStore';
import { checkHealth } from '@/lib/api';
import { claimWakeRedirect } from '@/lib/wake-guard';
import { MaintenanceBanner } from '@/components/shared/maintenance-banner';
import { StorageMigrationGate } from '@/components/shared/storage-migration-gate';
import { FeatureNoticeBanner } from '@/components/shared/feature-notice-banner';
import { usePlatformFeatures } from '@/lib/use-platform-features';
import { useOnboarding } from '@/hooks/use-onboarding';
import { useKllmSessionPresence } from '@/hooks/use-kllm-session-presence';
import { OnboardingTour, OnboardingHelpButton } from '@/components/onboarding/onboarding-tour';

export default function DashboardLayout({ children }: { children: React.ReactNode }) {
  // Advisory kLLM presence. Always mounted for authenticated dashboard tabs;
  // the backend no-ops when kLLM or session autoload is disabled.
  useKllmSessionPresence();

  const { theme } = useThemeStore();
  const isLight = theme === 'light';

  // The background dot grid is tinted from the theme tokens declared in
  // globals.css (--app-dot-base / --app-dot-active), so the light pattern stays
  // a faint texture instead of heavy specks behind the cards. Re-read whenever
  // the theme class on <html> changes.
  const [dotColors, setDotColors] = useState({
    base: 'rgba(15, 23, 42, 0.06)',
    active: 'rgba(99, 102, 241, 0.45)',
  });
  useEffect(() => {
    const read = () => {
      const styles = getComputedStyle(document.documentElement);
      setDotColors({
        base: styles.getPropertyValue('--app-dot-base').trim() || 'rgba(15, 23, 42, 0.06)',
        active:
          styles.getPropertyValue('--app-dot-active').trim() || 'rgba(99, 102, 241, 0.45)',
      });
    };
    read();
    // The class swap happens after the store change; one frame later is enough.
    const frame = window.requestAnimationFrame(read);
    return () => window.cancelAnimationFrame(frame);
  }, [isLight]);
  const router = useRouter();
  const pathname = usePathname();
  const { isAuthenticated, sessionChecked, restoreReason, logout, user } = useAuthStore();
  const onboardingReady =
    Boolean(sessionChecked) && isAuthenticated && Boolean(user);
  const { open: tourOpen, openTour, closeTour } = useOnboarding({
    autoShow: Boolean(user),
    ready: onboardingReady,
    dismissed: user?.onboarding_completed ?? false,
    userId: user?.id ?? null,
  });

  // Warm the public feature-flag query once per dashboard mount (§11.1);
  // the sidebar and gated pages share the same React Query cache entry.
  usePlatformFeatures();

  // On mount, check if the backend is alive.
  // If it's sleeping (Render free tier), send user to the wake-up splash page.
  useEffect(() => {
    checkHealth()
      .then((alive) => {
        if (!alive && claimWakeRedirect(pathname)) {
          router.replace(`/waking-up?redirect=${encodeURIComponent(pathname)}`);
        }
      })
      .catch((error) => {
        // checkHealth is fail-closed and should not reject; keep an unexpected
        // failure visible instead of creating an unhandled rejection.
        console.error('[dashboard] health check failed', error);
      });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []); // Only run once on mount

  // Client-side auth guard. Waits for the session restore to settle
  // (sessionChecked) so a valid refresh is not bounced.
  // - `unreachable` (backend asleep/down, timeout): send to the waking-up
  //   flow, which already polls with retry UX — NEVER sign out, and never
  //   revoke a session that may still be valid server-side.
  // - anything else unauthenticated: local-only clear (no revocation) so
  //   the edge gate cannot redirect back here, then leave to /login.
  useEffect(() => {
    if (!sessionChecked || isAuthenticated) return;
    if (restoreReason === 'unreachable') {
      if (claimWakeRedirect(pathname)) {
        // This result has been consumed by the recovery route. Do not let the
        // transient outage latch survive a client-side round trip.
        useAuthStore.setState({ restoreReason: null });
        router.replace(`/waking-up?redirect=${encodeURIComponent(pathname)}`);
      }
      return;
    }
    if (restoreReason === 'disabled') {
      void (async () => {
        await logout({ revoke: false });
        router.replace('/login?reason=disabled');
      })();
      return;
    }
    void (async () => {
      await logout({ revoke: false });
      // Preserve the originally requested route through the login flow.
      router.replace(`/login?redirect=${encodeURIComponent(pathname)}`);
    })();
  }, [sessionChecked, isAuthenticated, restoreReason, logout, router, pathname]);

  // The chat page has its own full-bleed background. Settings pages are quiet
  // config surfaces where the dot canvas competes with form copy, so both
  // routes skip it; every other dashboard route keeps it unchanged.
  const isChat = pathname === '/chat';
  const isSettings = pathname.startsWith('/settings');

  return (
    <div
      className={
        isChat
          ? "chat-visual-vh overscroll-none overflow-hidden p-0 m-0 bg-background text-foreground flex w-full relative"
          : "min-h-[calc(100dvh-var(--revora-announcement-height,0px))] bg-background text-foreground flex w-full relative"
      }
    >
      <TargetCursor
        spinDuration={2}
        hideDefaultCursor={true}
        parallaxOn={true}
        cursorColor={isLight ? '#6366f1' : '#a855f7'}
        cursorColorOnTarget={isLight ? '#4338ca' : '#d8b4fe'}
      />
      {/* Background DotGrid — hidden on /chat and settings routes */}
      {!isChat && !isSettings && (
        <div className="fixed inset-0 z-0 pointer-events-none">
          <DotGrid
            dotSize={8}
            gap={24}
            baseColor={dotColors.base}
            activeColor={dotColors.active}
            proximity={120}
            shockRadius={200}
            shockStrength={5}
            resistance={750}
            returnDuration={1.5}
            style={{}}
          />
        </div>
      )}

      <Sidebar />
      <main
        className={
          isChat
            ? "flex-1 min-h-0 min-w-0 flex flex-col overflow-hidden overscroll-none z-10 p-0 m-0 pt-[var(--revora-app-header-h)] md:pt-0"
            : "flex-1 min-w-0 overflow-auto z-10 pt-[var(--revora-app-header-h)] md:pt-0"
        }
      >
        {!isChat && (
          <>
            <MaintenanceBanner />
            <FeatureNoticeBanner />
          </>
        )}
        {/* Blocks /local-repositories and every other data route while a
            PostgreSQL -> JSON export is outstanding; renders nothing otherwise.
            On /chat the wrapper is `contents` so an idle gate leaves no
            padding above the full-bleed chat header. */}
        <div className={isChat ? 'contents' : 'px-4 pt-3 sm:px-6'}>
          <StorageMigrationGate />
        </div>
        <LocalModeGuard>
          <LocalModeSwitchGuard>{children}</LocalModeSwitchGuard>
        </LocalModeGuard>
      </main>
      {!isChat && <OnboardingHelpButton onClick={openTour} isChat={false} />}
      <OnboardingTour open={tourOpen} onClose={closeTour} mode="modal" />
    </div>
  );
}
