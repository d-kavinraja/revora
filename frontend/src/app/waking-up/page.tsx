'use client';

import { Suspense, useEffect, useRef, useState } from 'react';
import Image from 'next/image';
import Link from 'next/link';
import { useRouter, useSearchParams } from 'next/navigation';
import { ArrowLeft, BookOpen } from 'lucide-react';
import { checkHealth, restoreSession } from '@/lib/api';
import { DOCS_URL } from '@/lib/site';
import { isSafeInternalPath } from '@/lib/safe-redirect';
import { resetWakeRedirect } from '@/lib/wake-guard';
import { useAuthStore } from '@/store/useAuthStore';
import MeadowRiseFooter from '@/components/ui/meadow-rise-footer';

const POLL_INTERVAL_MS = 3000;
const MAX_ATTEMPTS = 40; // ~2 minutes

type Status = 'waking' | 'alive' | 'timeout';

function WakingUpContent() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const redirectParam = searchParams.get('redirect');
  // Never navigate to an attacker-supplied external URL after wake-up.
  const redirect = isSafeInternalPath(redirectParam) ? redirectParam : '/dashboard';
  const [attempt, setAttempt] = useState(0);
  const [status, setStatus] = useState<Status>('waking');
  const intervalRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const recoveryInFlightRef = useRef(false);

  // Poll health until both the backend and cookie-backed session are ready.
  useEffect(() => {
    let cancelled = false;

    const stopPolling = () => {
      if (intervalRef.current) {
        clearInterval(intervalRef.current);
        intervalRef.current = null;
      }
    };

    const confirmRecovery = async () => {
      if (cancelled || recoveryInFlightRef.current) return;

      recoveryInFlightRef.current = true;
      // Discard the outage result that brought us here before asking the BFF
      // for a post-recovery session confirmation.
      useAuthStore.setState({ restoreReason: null });

      try {
        const outcome = await restoreSession({ force: true });
        if (cancelled) return;

        if (outcome.ok) {
          resetWakeRedirect();
          stopPolling();
          setStatus('alive');
          return;
        }

        if (outcome.reason === 'unreachable') {
          // Health may recover before the auth BFF/upstream is ready. Keep
          // polling instead of navigating into another redirect cycle.
          setStatus('waking');
          return;
        }

        resetWakeRedirect();
        stopPolling();
        router.replace(`/login?reason=${encodeURIComponent(outcome.reason)}`);
      } finally {
        recoveryInFlightRef.current = false;
      }
    };

    const pollHealth = async (countAttempt: boolean) => {
      const alive = await checkHealth();
      if (cancelled) return;

      if (alive) {
        await confirmRecovery();
        return;
      }

      if (!countAttempt) return;
      setAttempt((current) => {
        const next = current + 1;
        if (next >= MAX_ATTEMPTS) {
          setStatus('timeout');
          stopPolling();
        }
        return next;
      });
    };

    // Immediately check once on mount.
    void pollHealth(false);

    intervalRef.current = setInterval(() => {
      void pollHealth(true);
    }, POLL_INTERVAL_MS);

    return () => {
      cancelled = true;
      stopPolling();
    };
  }, [router]);

  // Redirect once server is alive
  useEffect(() => {
    if (status === 'alive') {
      const t = setTimeout(() => router.replace(redirect), 1600);
      return () => clearTimeout(t);
    }
  }, [status, redirect, router]);

  // The headline: the maintenance notice, with the italic accent the scene
  // writes in by hand.
  const heading =
    status === 'alive'
      ? 'Revora is *awake again*\nback to the fields.'
      : 'Revora is in *planned maintenance*\nback in a moment.';

  // The supporting line carries the live status so the scene stays useful.
  const subheading =
    status === 'alive'
      ? 'All systems are back online. Taking you to where you left off…'
      : status === 'timeout'
        ? 'Maintenance is taking a little longer than expected. Give it a moment, then try again.'
        : `We're working on things and checking the service every ${POLL_INTERVAL_MS / 1000} seconds — attempt ${Math.min(attempt + 1, MAX_ATTEMPTS)} of ${MAX_ATTEMPTS}.`;

  // Only offer the pill when there is an action to take.
  const cta =
    status === 'timeout'
      ? { label: 'Try again', href: '/waking-up' }
      : status === 'waking'
        ? { label: 'Attempt ' + Math.min(attempt + 1, MAX_ATTEMPTS) + ' of ' + MAX_ATTEMPTS, href: '#' }
        : null;

  return (
    <main className="w-full">
      {/* On laptop/desktop the default scene headline (up to 92px) crowds the
          viewport edges; cap it so the notice sits centred with air around it.
          Mobile keeps the component's own scale. */}
      <style>{`
        @media (min-width: 900px) {
          .waking-meadow .mrf-h {
            font-size: clamp(40px, 4.4vw, 60px);
            max-width: 24ch;
          }
        }
      `}</style>
      <MeadowRiseFooter
        className="waking-meadow"
        name="Revora"
        brandHref="/"
        logo={
          // The real Revora mark, recoloured to a white silhouette so it reads
          // on the dark footer ground (brightness(0) kills the blue gradient,
          // invert(1) turns it pure white; transparency is preserved).
          <Image
            src="/revora-logo.png"
            alt=""
            width={30}
            height={30}
            priority
            className="mrf-mark"
            style={{ width: 30, height: 30, objectFit: 'contain', filter: 'brightness(0) invert(1)' }}
          />
        }
        tagline="The Open-Source AI Code Review Platform."
        heading={heading}
        subheading={subheading}
        cta={cta}
        heroActions={
          // Escape hatches while the backend is down, centered directly
          // beneath the Attempt pill: the landing page and the docs stay
          // reachable (the server overlay exempts them), so offer them
          // here instead of trapping the user until recovery.
          <nav
            aria-label="Waking-up page"
            className="mt-5 flex flex-wrap items-center justify-center gap-2.5 sm:mt-6 sm:gap-3"
          >
            <Link
              href="/"
              className="inline-flex h-10 items-center gap-2 rounded-full border border-stone-900/12 bg-white/80 px-4 text-xs font-medium text-stone-800 shadow-xs backdrop-blur-md transition-all duration-150 hover:border-stone-900/25 hover:bg-white focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-stone-900/70 focus-visible:ring-offset-2 focus-visible:ring-offset-[#f7eee2] sm:h-11 sm:px-5 sm:text-sm"
            >
              <ArrowLeft size={16} aria-hidden="true" />
              Back to Website
            </Link>
            <a
              href={DOCS_URL}
              {...(DOCS_URL.startsWith('http')
                ? { target: '_blank', rel: 'noopener noreferrer' }
                : {})}
              className="inline-flex h-10 items-center gap-2 rounded-full border border-[#24261b] bg-[#24261b] px-4 text-xs font-medium text-stone-50 shadow-xs transition-all duration-150 hover:bg-[#191b12] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-stone-900/70 focus-visible:ring-offset-2 focus-visible:ring-offset-[#f7eee2] sm:h-11 sm:px-5 sm:text-sm"
            >
              <BookOpen size={16} aria-hidden="true" />
              Documentation
            </a>
          </nav>
        }
        preset="golden"
        seed={7}
        mist={0.6}
        newsletter={false}
        height="calc(100dvh - var(--revora-announcement-height, 0px))"
        heroHeight="clamp(500px, 74svh, 700px)"
        maxWidth="1080px"
        columns={[
          {
            title: 'Platform',
            links: [
              { label: 'Home', href: '/' },
              { label: 'Sign in', href: '/login' },
              { label: 'Create account', href: '/register' },
            ],
          },
          {
            title: 'Project',
            links: [
              { label: 'GitHub', href: 'https://github.com/d-kavinraja/revora' },
              { label: 'Releases', href: 'https://github.com/d-kavinraja/revora/releases' },
              { label: 'Contributing', href: 'https://github.com/d-kavinraja/revora/blob/main/CONTRIBUTING.md' },
            ],
          },
        ]}
        socials={[]}
        copyright={'© ' + new Date().getFullYear() + ' Revora. All rights reserved.'}
        legal={[{ label: 'License', href: 'https://github.com/d-kavinraja/revora/blob/main/LICENSE' }]}
      />
    </main>
  );
}

export default function WakingUpPage() {
  return (
    <Suspense
      fallback={
        <div className="min-h-[calc(100dvh-var(--revora-announcement-height,0px))] flex items-center justify-center bg-background">
          <div className="w-8 h-8 border-2 border-brand/30 border-t-brand rounded-full animate-spin" />
        </div>
      }
    >
      <WakingUpContent />
    </Suspense>
  );
}
