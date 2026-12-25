'use client';

import type { ReactNode, RefObject } from 'react';
import Link from 'next/link';
import { motion, type Variants } from 'motion/react';
import { HugeiconsIcon } from '@hugeicons/react';
import { ArrowLeft01Icon } from '@hugeicons/core-free-icons';
import { FaBug, FaGithub, FaHardDrive, FaRotateRight, FaShieldHalved } from 'react-icons/fa6';

import { LoaderIcon } from './loader-icon';
import { ThemeToggle } from './theme-toggle';
import { cn } from '@/lib/utils';
import { DOCS_URL, REVORA } from '@/lib/site';

/**
 * Auth9 split-screen shell (supplied component), adapted to Revora's real
 * sign-in paths. Revora has no email/password, Google, or self-serve
 * registration backend (see the register page: accounts are created by
 * installing the Revora-PR GitHub App), so the supplied Name / Email /
 * Password form and Google button are replaced by the controls the login
 * page actually honours — GitHub OAuth, plus the optional local workspace
 * on self-hosted instances. The Auth9 layout, imagery, and motion are kept,
 * but every control is wired to the handlers passed in — nothing here is a
 * decorative form. On desktop the split fills the viewport height (minus
 * any global announcement banner, via the shared calc convention) with no
 * page scrollbar; below `lg` the panels stack and the page scrolls.
 *
 * /login renders no top Header or page footer (see (auth)/login/layout.tsx),
 * so this component also carries the relocated header chrome: the Back to
 * Website link sits in the blue panel, and
 * the theme toggle, GitHub repository link, and Install GitHub App button
 * sit in a utility bar above the form in the right panel. The blue panel
 * stays visible at every viewport — stacked as a compact hero banner first
 * on mobile/tablet, full-height half on desktop.
 */
export interface Auth9Props {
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
  /** Shown instead of githubError when the admin has not configured OAuth. */
  githubNotice?: {
    title: string;
    message: string;
    action: string;
    adminHref: string;
  } | null;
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
  'flex w-full items-center justify-center gap-3 rounded-lg bg-blue-600 px-4 py-3.5 text-sm font-medium text-white shadow-sm transition-all hover:bg-blue-700 active:scale-[0.98] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-600 focus-visible:ring-offset-2 focus-visible:ring-offset-white disabled:cursor-wait disabled:opacity-70 dark:focus-visible:ring-offset-neutral-950';

const outlineButtonClass =
  'flex w-full items-center justify-center gap-3 rounded-lg border border-neutral-200 bg-white px-4 py-3 text-sm font-medium text-neutral-700 transition-colors hover:bg-neutral-50 active:bg-neutral-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-600 focus-visible:ring-offset-2 focus-visible:ring-offset-white disabled:cursor-wait disabled:opacity-50 dark:border-neutral-800 dark:bg-neutral-900 dark:text-neutral-200 dark:hover:bg-neutral-800 dark:focus-visible:ring-offset-neutral-950';

const quietButtonClass =
  'flex w-full items-center justify-center gap-2 rounded-lg px-4 py-2.5 text-sm font-medium text-neutral-500 transition-colors hover:bg-neutral-50 hover:text-neutral-900 active:scale-[0.99] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-600 focus-visible:ring-offset-2 focus-visible:ring-offset-white disabled:cursor-wait disabled:opacity-50 dark:text-neutral-400 dark:hover:bg-neutral-900 dark:hover:text-neutral-50 dark:focus-visible:ring-offset-neutral-950';

const alertClass =
  'border-l-2 pl-3.5 focus:outline-none focus-visible:ring-2 focus-visible:ring-blue-600/70';

/** Footer links preserved from the compact page footer /login no longer renders. */
const footerLinks = [
  { label: 'Documentation', href: DOCS_URL },
  { label: 'License', href: REVORA.github.license },
  { label: 'GitHub Repository', href: REVORA.github.repo },
  { label: 'Report an Issue', href: REVORA.github.issues },
] as const;

const utilityLinkClass =
  'inline-flex min-h-11 min-w-11 items-center justify-center rounded-lg text-neutral-500 transition-colors hover:bg-neutral-100 hover:text-neutral-900 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-600/70 active:translate-y-px dark:text-neutral-400 dark:hover:bg-neutral-900 dark:hover:text-neutral-50';

export default function Auth9({
  disabledMessage,
  serviceUnreachable,
  showChecking,
  githubError,
  localError,
  loadingGitHub,
  loadingLocal,
  showSwitchAccount,
  localWorkspaceEnabled,
  githubNotice = null,
  onGitHubLogin,
  onSwitchAccount,
  onLocalWorkspace,
  onRetryService,
  disabledAlertRef,
  githubAlertRef,
  localAlertRef,
  storageGate,
}: Auth9Props) {
  const busy = loadingGitHub || loadingLocal;

  return (
    <div className="relative flex w-full flex-1 self-stretch flex-col bg-white font-sans text-neutral-950 antialiased selection:bg-blue-500/30 selection:text-neutral-900 lg:h-[calc(100dvh-var(--revora-announcement-height,0px))] lg:flex-row lg:overflow-hidden dark:bg-neutral-950 dark:text-neutral-50 dark:selection:bg-blue-500/40 dark:selection:text-white">
      {/* Left Panel: full-height half on desktop; a compact hero banner
          above the form on mobile/tablet (never hidden). The backdrop is a
          local CSS gradient so sign-in never depends on (or leaks to) a
          third-party asset host. */}
      <div
        className="relative flex w-full flex-col justify-between overflow-hidden p-5 sm:p-8 lg:min-h-0 lg:w-1/2 lg:p-12"
        style={{
          background:
            'radial-gradient(900px 520px at 12% 8%, rgba(59,130,246,0.55) 0%, rgba(59,130,246,0) 60%), radial-gradient(760px 620px at 92% 92%, rgba(6,182,212,0.38) 0%, rgba(6,182,212,0) 62%), linear-gradient(135deg, #0b1e4d 0%, #07112b 55%, #0a2a4a 100%)',
        }}
      >
        <div
          aria-hidden="true"
          className="pointer-events-none absolute inset-0 opacity-40"
          style={{
            backgroundImage:
              'linear-gradient(rgba(255,255,255,0.08) 1px, transparent 1px), linear-gradient(90deg, rgba(255,255,255,0.08) 1px, transparent 1px)',
            backgroundSize: '48px 48px',
            maskImage:
              'linear-gradient(to bottom, black 0%, transparent 75%)',
            WebkitMaskImage:
              'linear-gradient(to bottom, black 0%, transparent 75%)',
          }}
        />

        {/* Top row relocated from the removed /login Header: Back to Website
            link, anchored top-right of the blue panel. */}
        <div className="relative z-10 flex items-center justify-end gap-3">
          <Link
            href="/"
            className="flex min-h-11 shrink-0 items-center gap-2 whitespace-nowrap rounded-md px-1 text-xs font-medium text-white/90 transition-colors hover:text-white focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-white/80 focus-visible:ring-offset-2 focus-visible:ring-offset-transparent sm:text-sm lg:text-base"
          >
            <HugeiconsIcon icon={ArrowLeft01Icon} className="size-4" />
            Back to Website
          </Link>
        </div>

        {/* Bottom Content: compact on mobile/tablet so the stacked hero
            banner stays a banner, full display size on desktop. */}
        <div className="relative z-10 mt-6 sm:mt-8 lg:mt-0">
          <p className="mb-3 max-w-xl text-[1.75rem] font-medium leading-[1.12] tracking-tight text-white drop-shadow-sm sm:mb-4 sm:text-4xl sm:leading-[1.1] lg:text-5xl xl:text-6xl">
            Repository-aware reviews,
            <br />
            verified before they land.
          </p>
          <p className="max-w-md text-sm leading-relaxed text-white/90 drop-shadow-sm sm:text-lg">
            Revora indexes your whole repository, retrieves the context that
            matters for the diff, and checks findings against the code before
            anything is posted to GitHub.
          </p>
        </div>
      </div>

      {/* Right Form Panel */}
      <div className="flex w-full flex-col lg:min-h-0 lg:w-1/2">
        {/* Utility bar relocated from the removed /login Header: theme
            toggle, GitHub repository link, and Install GitHub App, pinned
            to the top-right above the form at every viewport. All targets
            are at least 44px tall/wide for touch. */}
        <div className="flex shrink-0 items-center justify-end gap-1.5 px-4 pt-3 sm:px-8 sm:pt-5 lg:px-12 lg:pt-6">
          <ThemeToggle className="min-h-11 min-w-11" />
          <a
            href={REVORA.github.repo}
            target="_blank"
            rel="noopener noreferrer"
            aria-label="Revora source code on GitHub"
            title="Revora source code on GitHub"
            className={utilityLinkClass}
          >
            <FaGithub className="text-lg" aria-hidden="true" />
          </a>
          <a
            href={REVORA.github.app}
            target="_blank"
            rel="noopener noreferrer"
            className="inline-flex min-h-11 items-center rounded-lg border border-neutral-200 bg-white px-3.5 text-[13px] font-medium text-neutral-700 transition-colors hover:bg-neutral-50 hover:text-neutral-900 active:translate-y-px focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-600/70 dark:border-neutral-800 dark:bg-neutral-900 dark:text-neutral-200 dark:hover:bg-neutral-800 dark:hover:text-neutral-50"
          >
            Install GitHub App
          </a>
        </div>

        {/* Form column, centered in the height remaining between the
            utility bar and the footer links; scrolls within the panel on
            short desktop viewports instead of clipping. `my-auto` (not
            items-center) keeps the top reachable when it scrolls. */}
        <div className="flex min-h-0 flex-1 justify-center overflow-y-auto px-6 pb-6 pt-4 sm:px-12 sm:pb-8 lg:pt-2">
        <motion.div
          variants={containerVariants}
          initial="hidden"
          animate="visible"
          className="my-auto w-full max-w-md md:max-w-lg xl:max-w-xl"
        >
          {storageGate}

          {/* Titles */}
          <motion.div variants={itemVariants} className="mb-6">
            <h1
              id="signin-title"
              className="mb-2 text-3xl font-medium tracking-tight text-neutral-900 dark:text-neutral-50"
            >
              Sign in to Revora
            </h1>
            <p className="text-[15px] text-neutral-500 dark:text-neutral-400">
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
              className={cn(alertClass, 'mb-6 border-red-500/60')}
            >
              <p className="text-[10px] font-semibold uppercase tracking-[0.09em] text-red-600 dark:text-red-400">
                Account disabled
              </p>
              <p className="mt-1.5 text-xs leading-relaxed text-neutral-800 dark:text-neutral-200">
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
              <p className="text-xs leading-relaxed text-neutral-800 dark:text-neutral-200">
                GitHub sign-in is unavailable right now. Try again
                {localWorkspaceEnabled
                  ? ', or use a local repository below.'
                  : ' in a moment.'}
              </p>
              <button
                type="button"
                onClick={onRetryService}
                className="mt-2 inline-flex min-h-8 items-center gap-1.5 rounded-full text-[11px] font-medium text-blue-700 transition-colors hover:text-blue-600 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-600/70 dark:text-blue-300 dark:hover:text-blue-200"
              >
                <FaRotateRight size={12} aria-hidden="true" />
                Check again
              </button>
            </motion.div>
          )}

          {githubNotice && (
            <motion.div
              variants={itemVariants}
              ref={githubAlertRef}
              tabIndex={-1}
              role="alert"
              className={cn(alertClass, 'mb-6 border-amber-500/60')}
            >
              <p className="text-xs font-semibold leading-relaxed text-neutral-900 dark:text-neutral-100">
                {githubNotice.title}
              </p>
              <p className="mt-1 text-xs leading-relaxed text-neutral-800 dark:text-neutral-200">
                {githubNotice.message}
              </p>
              <p className="mt-1 text-xs leading-relaxed text-neutral-800 dark:text-neutral-200">
                {githubNotice.action}
              </p>
              <Link
                href={githubNotice.adminHref}
                className="mt-2 inline-flex min-h-8 items-center rounded-full text-[11px] font-medium text-blue-700 transition-colors hover:text-blue-600 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-600/70 dark:text-blue-300 dark:hover:text-blue-200"
              >
                Administrator? Open Admin Portal → Environment
              </Link>
            </motion.div>
          )}

          {!githubNotice && githubError && (
            <motion.div
              variants={itemVariants}
              ref={githubAlertRef}
              tabIndex={-1}
              role="alert"
              className={cn(alertClass, 'mb-6 border-red-500/60')}
            >
              <p className="text-xs leading-relaxed text-neutral-800 dark:text-neutral-200">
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
              className="mb-2 flex items-center justify-center gap-2 text-[11px] leading-relaxed text-neutral-500 dark:text-neutral-400"
            >
              <span
                className="h-1.5 w-1.5 shrink-0 rounded-full bg-blue-500"
                aria-hidden="true"
              />
              Checking sign-in service…
            </motion.p>
          )}

          <motion.div
            variants={itemVariants}
            id="github-trust"
            className="mb-6 flex items-start gap-2 text-xs leading-relaxed text-neutral-500 dark:text-neutral-400"
          >
            <FaShieldHalved
              size={14}
              className="mt-0.5 shrink-0 text-blue-600 dark:text-blue-400"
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
                <div
                  aria-hidden="true"
                  className="grow border-t border-neutral-200 dark:border-neutral-800"
                />
                <span
                  aria-hidden="true"
                  className="px-4 text-[13px] text-neutral-400 dark:text-neutral-500"
                >
                  or
                </span>
                <div
                  aria-hidden="true"
                  className="grow border-t border-neutral-200 dark:border-neutral-800"
                />
              </motion.div>

              <motion.div variants={itemVariants} className="mb-4">
                <p
                  id="local-workspace-note"
                  className="text-sm font-medium text-neutral-900 dark:text-neutral-100"
                >
                  Working locally?
                </p>
                <p className="mb-4 mt-1.5 text-sm leading-relaxed text-neutral-500 dark:text-neutral-400">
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
                    'mb-6 border-red-500/60 text-xs leading-relaxed text-neutral-800 dark:text-neutral-200',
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
            className="mt-6 text-[13px] leading-relaxed text-neutral-600 dark:text-neutral-400"
          >
            New to Revora? Accounts are created by installing the Revora-PR
            GitHub App, then signing in with the GitHub account that installed
            it.
          </motion.div>
        </motion.div>
        </div>

        {/* Footer links preserved from the compact page footer (Documentation,
            License, GitHub Repository, Report an Issue), pinned to the bottom
            of the right panel on desktop and flowing after the form on
            mobile/tablet. */}
        <nav
          aria-label="Footer"
          className="flex shrink-0 flex-wrap items-center justify-center gap-x-1 px-4 pb-4 sm:px-8 lg:pb-6"
        >
          {footerLinks.map((link) => (
            <a
              key={link.label}
              href={link.href}
              {...(link.href.startsWith('http')
                ? { target: '_blank', rel: 'noopener noreferrer' }
                : {})}
              className="inline-flex min-h-11 items-center gap-1.5 rounded-md px-2 text-xs text-neutral-500 transition-colors hover:text-neutral-900 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-600/70 dark:text-neutral-400 dark:hover:text-neutral-50"
            >
              {link.label === 'GitHub Repository' && (
                <FaGithub size={13} aria-hidden="true" />
              )}
              {link.label === 'Report an Issue' && (
                <FaBug size={13} aria-hidden="true" />
              )}
              {link.label}
            </a>
          ))}
        </nav>
      </div>
    </div>
  );
}
