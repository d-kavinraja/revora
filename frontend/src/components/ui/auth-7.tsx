'use client';

import type { ReactNode, RefObject } from 'react';
import Link from 'next/link';
import { motion, type Variants } from 'motion/react';
import { FaArrowLeft, FaGithub, FaHardDrive, FaRotateRight, FaShieldHalved } from 'react-icons/fa6';

import { LoaderIcon } from './loader-icon';
import { cn } from '@/lib/utils';

/**
 * Auth7 split-screen shell (supplied component), adapted to Revora's real
 * sign-in paths. Revora has no email/password or Google account backend:
 * sign-in is GitHub OAuth (via the Revora-PR GitHub App) plus an optional
 * local workspace on self-hosted instances. The Auth7 layout, motion, and
 * pill styling are kept, but every control is wired to the handlers the
 * login page passes in — nothing here is a decorative form.
 */
export interface Auth7Props {
  /** One-shot message shown when the user arrives with ?reason=disabled. */
  disabledMessage: string | null;
  /** True while the sign-in service probe has failed. */
  serviceUnreachable: boolean;
  /** True when the reachability probe is slow enough to be worth showing. */
  showChecking: boolean;
  githubError: string | null;
  localError: string | null;
  loadingGitHub: boolean;
  loadingLocal: boolean;
  /** Hidden after a disabled-account redirect: the primary button switches. */
  showSwitchAccount: boolean;
  /** Local workspace is offered only where the backend can honour it. */
  localWorkspaceEnabled: boolean;
  onGitHubLogin: () => void;
  onSwitchAccount: () => void;
  onLocalWorkspace: () => void;
  onRetryService: () => void;
  disabledAlertRef: RefObject<HTMLDivElement | null>;
  githubAlertRef: RefObject<HTMLDivElement | null>;
  localAlertRef: RefObject<HTMLDivElement | null>;
  /** Storage migration prompt, rendered by the page above the form column. */
  storageGate?: ReactNode;
}

const containerVariants: Variants = {
  hidden: { opacity: 0 },
  visible: {
    opacity: 1,
    transition: {
      staggerChildren: 0.1,
      delayChildren: 0.2,
    },
  },
};

const itemVariants: Variants = {
  hidden: { opacity: 0, y: 15 },
  visible: {
    opacity: 1,
    y: 0,
    transition: {
      type: 'spring',
      stiffness: 300,
      damping: 24,
    },
  },
};

const primaryButtonClass =
  'flex w-full items-center justify-center gap-3 rounded-full bg-linear-to-b from-[#2563eb] to-[#1e3a8a] px-6 py-3.5 text-sm font-medium text-white shadow-[0_10px_24px_-10px_rgba(37,99,235,0.6)] transition-all hover:-translate-y-0.5 hover:from-[#1d4ed8] hover:to-[#1b327a] hover:shadow-[0_14px_28px_-10px_rgba(37,99,235,0.65)] active:translate-y-px focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/70 focus-visible:ring-offset-2 focus-visible:ring-offset-[#f7fbff] disabled:cursor-wait disabled:opacity-70 dark:from-[#3b82f6] dark:to-[#1d4ed8] dark:shadow-[0_10px_24px_-10px_rgba(0,0,0,0.8)] dark:hover:from-[#60a5fa] dark:hover:to-[#2563eb] dark:focus-visible:ring-offset-[#0f1728]';

const outlineButtonClass =
  'flex w-full items-center justify-center gap-3 rounded-full border border-sky-200 bg-white/80 px-6 py-3 text-sm font-medium text-[#1e3a5f] transition-all hover:border-sky-400 hover:bg-sky-50 hover:text-sky-950 active:translate-y-px focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/70 focus-visible:ring-offset-2 focus-visible:ring-offset-[#f7fbff] disabled:cursor-wait disabled:opacity-50 dark:border-sky-400/25 dark:bg-[#132238] dark:text-sky-100 dark:hover:border-sky-400/50 dark:hover:bg-[#172b46] dark:focus-visible:ring-offset-[#0f1728]';

const quietButtonClass =
  'flex w-full items-center justify-center gap-2 rounded-full px-6 py-2.5 text-sm font-medium text-slate-500 transition-colors hover:bg-sky-50 hover:text-[#1e3a8a] active:translate-y-px focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/70 focus-visible:ring-offset-2 focus-visible:ring-offset-[#f7fbff] disabled:cursor-wait disabled:opacity-50 dark:text-slate-400 dark:hover:bg-[#16263d] dark:hover:text-sky-100 dark:focus-visible:ring-offset-[#0f1728]';

const alertClass =
  'border-l-2 pl-3.5 focus:outline-none focus-visible:ring-2 focus-visible:ring-ring/70 focus-visible:ring-offset-2 focus-visible:ring-offset-[#f7fbff] dark:focus-visible:ring-offset-[#0f1728]';

export default function Auth7({
  disabledMessage,
  serviceUnreachable,
  showChecking,
  githubError,
  localError,
  loadingGitHub,
  loadingLocal,
  showSwitchAccount,
  localWorkspaceEnabled,
  onGitHubLogin,
  onSwitchAccount,
  onLocalWorkspace,
  onRetryService,
  disabledAlertRef,
  githubAlertRef,
  localAlertRef,
  storageGate,
}: Auth7Props) {
  const busy = loadingGitHub || loadingLocal;

  return (
    <div className="relative flex w-full flex-1 self-stretch bg-[#f3f8ff] font-sans text-slate-950 antialiased selection:bg-sky-200 selection:text-sky-950 lg:grid lg:min-h-0 lg:grid-cols-2 lg:items-stretch lg:content-center lg:gap-10 lg:overflow-hidden lg:px-10 lg:py-3 dark:bg-[#0b1220] dark:text-slate-50 dark:selection:bg-[#1d4ed8] dark:selection:text-white">
      {/* Left Form Section */}
      <div className="relative flex w-full flex-col lg:min-h-0 lg:w-auto">
        {/* Soft ice-blue glow behind the sign-in card. */}
        <div
          aria-hidden="true"
          className="pointer-events-none absolute inset-0 bg-[radial-gradient(58%_46%_at_50%_44%,rgba(186,220,255,0.55),transparent_72%)] dark:bg-[radial-gradient(58%_46%_at_50%_44%,rgba(37,99,235,0.28),transparent_72%)]"
        />
        {/* Form Container */}
        <div className="relative mt-4 flex flex-1 items-center justify-center p-6 md:mt-8 md:p-10 lg:mt-0 lg:flex-none lg:p-0">
          <motion.div
            variants={containerVariants}
            initial="hidden"
            animate="visible"
            className="w-full max-w-[420px] rounded-[2rem] border border-sky-200/70 bg-white/90 p-6 shadow-[var(--shadow-2)] backdrop-blur-sm sm:p-8 lg:p-6 dark:border-sky-400/15 dark:bg-[#0f1728]/95"
          >
            {storageGate}

            {/* Titles */}
            <motion.div variants={itemVariants} className="mb-7 text-center lg:mb-5">
              <h1
                id="signin-title"
                className="mb-1 text-3xl font-semibold tracking-tight text-[#0b1a33] md:text-4xl dark:text-[#f0f6ff]"
              >
                Sign in to Revora
              </h1>
              <p className="text-sm text-[#4a5d78] dark:text-[#9fb3cd]">
                {disabledMessage
                  ? 'Choose a different account to continue.'
                  : 'Continue with the GitHub account that installed Revora-PR.'}
              </p>
            </motion.div>

            {disabledMessage && (
              <motion.div
                variants={itemVariants}
                ref={disabledAlertRef}
                tabIndex={-1}
                role="alert"
                className={cn(alertClass, 'mb-6 border-error/50')}
              >
                <p className="text-[10px] font-semibold uppercase tracking-[0.09em] text-error">
                  Account disabled
                </p>
                <p className="mt-1.5 text-xs leading-relaxed text-slate-800 dark:text-slate-200">
                  {disabledMessage}
                </p>
              </motion.div>
            )}

            {serviceUnreachable && (
              <motion.div
                variants={itemVariants}
                role="alert"
                className={cn(alertClass, 'mb-6 border-amber-500/60')}
              >
                <p className="text-xs leading-relaxed text-slate-800 dark:text-slate-200">
                  GitHub sign-in is unavailable right now. Try again
                  {localWorkspaceEnabled
                    ? ', or use a local repository below.'
                    : ' in a moment.'}
                </p>
                <button
                  type="button"
                  onClick={onRetryService}
                  className="mt-2 inline-flex min-h-8 items-center gap-1.5 rounded-full text-[11px] font-medium text-[#1e3a8a] transition-colors hover:text-[#2563eb] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/70 focus-visible:ring-offset-2 focus-visible:ring-offset-[#f7fbff] dark:text-sky-200 dark:hover:text-sky-100 dark:focus-visible:ring-offset-[#0f1728]"
                >
                  <FaRotateRight size={12} aria-hidden="true" />
                  Check again
                </button>
              </motion.div>
            )}

            {githubError && (
              <motion.div
                variants={itemVariants}
                ref={githubAlertRef}
                tabIndex={-1}
                role="alert"
                className={cn(alertClass, 'mb-6 border-error/50')}
              >
                <p className="text-xs leading-relaxed text-slate-800 dark:text-slate-200">
                  {githubError}
                </p>
              </motion.div>
            )}

            {/* GitHub Login Button */}
            <motion.div variants={itemVariants} className="mb-2">
              <button
                type="button"
                onClick={onGitHubLogin}
                aria-busy={loadingGitHub}
                aria-describedby="github-trust"
                disabled={busy}
                className={primaryButtonClass}
              >
                {loadingGitHub ? (
                  <LoaderIcon size={16} animate />
                ) : (
                  <FaGithub className="text-lg" aria-hidden="true" />
                )}
                {loadingGitHub
                  ? 'Connecting to GitHub…'
                  : disabledMessage
                    ? 'Sign in with another account'
                    : 'Continue with GitHub'}
              </button>
            </motion.div>

            {showSwitchAccount && (
              <motion.div variants={itemVariants} className="mb-2">
                <button
                  type="button"
                  onClick={onSwitchAccount}
                  aria-busy={loadingGitHub}
                  disabled={busy}
                  className={quietButtonClass}
                >
                  Use a different account
                </button>
              </motion.div>
            )}

            {showChecking && (
              <motion.p
                variants={itemVariants}
                role="status"
                className="mb-2 flex items-center justify-center gap-2 text-[11px] leading-relaxed text-slate-500 dark:text-slate-400"
              >
                <span
                  className="h-1.5 w-1.5 shrink-0 rounded-full bg-sky-500"
                  aria-hidden="true"
                />
                Checking sign-in service…
              </motion.p>
            )}

            <motion.div
              variants={itemVariants}
              id="github-trust"
              className="mb-7 flex items-start justify-center gap-2 text-center text-xs leading-relaxed text-slate-500 lg:mb-5 dark:text-slate-400"
            >
              <FaShieldHalved
                size={14}
                className="mt-0.5 shrink-0 text-[#2563eb] dark:text-sky-300"
                aria-hidden="true"
              />
              <span>Revora never sees your GitHub password.</span>
            </motion.div>

            {localWorkspaceEnabled && (
              <>
                {/* Divider */}
                <motion.div
                  variants={itemVariants}
                  className="mb-6 flex items-center"
                >
                  <div aria-hidden="true" className="grow border-t border-sky-200/80 dark:border-sky-400/20" />
                  <span aria-hidden="true" className="px-4 text-sm text-sky-900/50 dark:text-sky-200/50">
                    or
                  </span>
                  <div aria-hidden="true" className="grow border-t border-sky-200/80 dark:border-sky-400/20" />
                </motion.div>

                <motion.div variants={itemVariants} className="mb-4">
                  <p
                    id="local-workspace-note"
                    className="text-center text-sm font-medium text-[#0b1a33] dark:text-sky-100"
                  >
                    Working locally?
                  </p>
                  <p className="mb-4 mt-1.5 text-center text-sm leading-relaxed text-slate-500 dark:text-slate-400">
                    Open a repository on this machine. GitHub features stay
                    off until you sign in.
                  </p>
                  <button
                    type="button"
                    data-continue-local
                    onClick={onLocalWorkspace}
                    aria-busy={loadingLocal}
                    aria-describedby="local-workspace-note"
                    disabled={busy}
                    className={outlineButtonClass}
                  >
                    {loadingLocal ? (
                      <LoaderIcon size={15} animate />
                    ) : (
                      <FaHardDrive aria-hidden="true" />
                    )}
                    {loadingLocal
                      ? 'Opening workspace…'
                      : 'Use a local repository'}
                  </button>
                </motion.div>

                {localError && (
                  <motion.div
                    variants={itemVariants}
                    ref={localAlertRef}
                    tabIndex={-1}
                    role="alert"
                    className={cn(
                      alertClass,
                      'mb-6 border-error/50 text-xs leading-relaxed text-slate-800 dark:text-slate-200',
                    )}
                  >
                    {localError}
                  </motion.div>
                )}
              </>
            )}

            {/* Footer */}
            <motion.div
              variants={itemVariants}
              className="mt-6 text-center text-sm text-slate-500 lg:mt-4 dark:text-slate-400"
            >
              <Link
                href="/"
                className="inline-flex items-center gap-1.5 rounded-full font-semibold text-[#1e3a8a] decoration-sky-300 transition-transform hover:underline active:translate-y-px focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/70 focus-visible:ring-offset-2 focus-visible:ring-offset-[#f7fbff] dark:text-sky-200 dark:focus-visible:ring-offset-[#0f1728]"
              >
                <FaArrowLeft size={12} aria-hidden="true" />
                Back to main page
              </Link>
            </motion.div>
          </motion.div>
        </div>
      </div>

      {/* Right Image Section - blue-grade over the grayscale halftone
          artwork: sepia + positive hue-rotate drives the warm sepia neutrals
          into cerulean/azure, ice-blue and cobalt overlays shape the
          highlights and shadows, and luminance (the halftone dots) is
          preserved throughout. The panel is inset and centered so it is
          never clipped at the top or bottom. */}
      <div className="hidden min-h-0 p-4 lg:flex lg:w-auto lg:items-stretch lg:p-0">
        <div className="relative h-full max-h-full w-full min-h-0 overflow-hidden rounded-[2rem] shadow-[0_18px_45px_-18px_rgba(30,64,120,0.5)] ring-1 ring-sky-200/60 dark:shadow-[0_18px_45px_-18px_rgba(0,0,16,0.75)] dark:ring-sky-400/20">
          {/* eslint-disable-next-line @next/next/no-img-element -- remote Auth7 artwork is outside next/image remotePatterns; login-only scope forbids config changes */}
          <img
            src="https://assets.watermelon.sh/auth-7.avif"
            alt="Cloudscape background"
            loading="eager"
            decoding="async"
            className="absolute inset-0 h-full w-full object-cover [filter:sepia(0.55)_hue-rotate(175deg)_saturate(1.45)_brightness(1.03)_contrast(1.05)]"
          />
          {/* Ice-blue highlight (top-left) into deep cobalt shade. */}
          <div
            aria-hidden="true"
            className="pointer-events-none absolute inset-0 bg-gradient-to-br from-[#dff1ff]/35 via-transparent to-[#0b2a6b]/45 dark:from-[#bfe3ff]/25 dark:to-[#071633]/60"
          />
          {/* Soft-light blue tint: keeps the dot matrix crisp and glare-free. */}
          <div
            aria-hidden="true"
            className="pointer-events-none absolute inset-0 bg-gradient-to-br from-sky-300/50 via-sky-200/10 to-[#1e3a8a]/55 mix-blend-soft-light dark:from-sky-400/40 dark:via-transparent dark:to-[#0b2a6b]/60"
          />
        </div>
      </div>
    </div>
  );
}
