'use client';

import { useEffect, useState, type FormEvent } from 'react';
import { useRouter } from 'next/navigation';
import Image from 'next/image';
import Link from 'next/link';
import { useQuery } from '@tanstack/react-query';
import { motion, useReducedMotion } from 'framer-motion';
import { CheckCircle2, Eye, EyeOff, KeyRound, ShieldCheck, Terminal } from 'lucide-react';
import { fetchSetupStatus } from '@/lib/setup';
import {
  hasRecoveryErrors,
  recoveryDestination,
  submitRecoveryReset,
  validateRecoveryForm,
  type RecoveryFieldErrors,
} from '@/lib/recovery';
import { LoaderIcon } from '@/components/ui/loader-icon';
import { ThemeToggle } from '@/components/ui/theme-toggle';
import { DotBackground } from '@/components/layout/dot-background';
import { ADMIN_INPUT_CLASS } from '@/components/admin/controls';
import { useAdminThemeStore } from '@/store/useAdminThemeStore';

/**
 * Administrator credential recovery.
 *
 * This page is informative by design: it never reveals usernames and cannot
 * reset a password on its own. A reset requires a short-lived, single-use
 * code minted by the local operator with
 * `python scripts/admin_cli.py recovery-token`, or the CLI's interactive
 * `reset-password` command. With no administrator account at all, the
 * authoritative setup status sends the visitor to first-run setup instead.
 */
export default function AdminRecoveryPage() {
  const router = useRouter();
  const reducedMotion = useReducedMotion();
  const adminTheme = useAdminThemeStore((s) => s.theme);
  const toggleAdminTheme = useAdminThemeStore((s) => s.toggleTheme);

  const [token, setToken] = useState('');
  const [password, setPassword] = useState('');
  const [confirmation, setConfirmation] = useState('');
  const [showPassword, setShowPassword] = useState(false);
  const [fieldErrors, setFieldErrors] = useState<RecoveryFieldErrors>({});
  const [formError, setFormError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [done, setDone] = useState(false);

  const { data: status, error: statusError, isPending, refetch } = useQuery({
    queryKey: ['setup', 'status'],
    queryFn: ({ signal }) => fetchSetupStatus(signal),
    retry: 1,
    staleTime: 0,
    gcTime: 0,
  });

  // No administrator row -> first-run setup owns this installation, whatever
  // stale cookie or marker the browser still holds.
  useEffect(() => {
    if (!status) return;
    const destination = recoveryDestination(status.state);
    if (destination) router.replace(destination);
  }, [status, router]);

  const handleSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (submitting || done) return;
    const errors = validateRecoveryForm({ token, password, confirmation });
    setFieldErrors(errors);
    if (hasRecoveryErrors(errors)) {
      document.querySelector<HTMLInputElement>('[aria-invalid="true"]')?.focus();
      return;
    }
    setFormError(null);
    setSubmitting(true);
    try {
      await submitRecoveryReset({ token, password, confirmation });
      setToken('');
      setPassword('');
      setConfirmation('');
      setDone(true);
    } catch (err) {
      setFormError(
        err instanceof Error && err.message
          ? err.message
          : 'The password could not be reset. Please try again.',
      );
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="relative flex min-h-screen w-full items-center justify-center overflow-hidden bg-background px-4 py-10">
      <DotBackground />
      <div className="absolute right-4 top-4 z-10">
        <ThemeToggle theme={adminTheme} onToggle={toggleAdminTheme} className="h-9 w-9" />
      </div>

      <motion.div
        initial={reducedMotion ? false : { opacity: 0, y: 12 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: reducedMotion ? 0 : 0.4, ease: 'easeOut' }}
        className="admin-tick admin-frame-elevated relative z-10 w-full max-w-md p-6 sm:p-8"
      >
        <div className="mb-7 flex flex-col items-center text-center">
          <Image
            src="/revora-logo.png"
            alt="Revora"
            width={44}
            height={44}
            style={{ width: 44, height: 44 }}
            className="mb-4 rounded-xl object-contain"
          />
          <p className="admin-eyebrow">Account recovery</p>
          <h1 className="mt-1.5 font-heading text-xl font-bold text-foreground">
            Forgot administrator credentials?
          </h1>
          <p className="mt-1.5 text-pretty text-sm text-muted-foreground">
            Recovery starts from the terminal on this machine, so nobody can
            take over the account from the browser alone.
          </p>
        </div>

        {isPending && (
          <div className="flex items-center justify-center py-8">
            <LoaderIcon size={22} className="text-brand" animate />
            <span className="sr-only">Checking setup state</span>
          </div>
        )}

        {!isPending && (statusError || !status) && (
          <div role="alert" className="space-y-4">
            <p className="rounded-lg border border-error/30 bg-error/10 px-3 py-2 text-sm text-error">
              The backend did not answer, so the account state could not be
              checked. Make sure Revora is running, then retry.
            </p>
            <button
              type="button"
              onClick={() => void refetch()}
              className="h-11 w-full cursor-pointer rounded-lg border border-border text-sm font-medium text-foreground transition-colors hover:bg-surface-2 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand"
            >
              Retry
            </button>
          </div>
        )}

        {status?.state === 'unavailable' && (
          <div role="alert" className="space-y-4">
            <p className="rounded-lg border border-warning/30 bg-warning/10 px-3 py-2 text-sm text-foreground">
              {status.detail ??
                'The setup state could not be read from the database. Check that the database is reachable, then retry.'}
            </p>
            <button
              type="button"
              onClick={() => void refetch()}
              className="h-11 w-full cursor-pointer rounded-lg border border-border text-sm font-medium text-foreground transition-colors hover:bg-surface-2 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand"
            >
              Retry
            </button>
          </div>
        )}

        {status?.state === 'complete' && !done && (
          <div className="space-y-5">
            <section className="space-y-2 text-sm text-muted-foreground">
              <h2 className="flex items-center gap-2 font-medium text-foreground">
                <Terminal size={15} aria-hidden="true" /> If you forgot the username
              </h2>
              <p>
                Usernames are never shown to signed-out visitors. On the
                machine running Revora, list them locally:
              </p>
              <pre className="overflow-x-auto rounded-lg border border-border bg-surface-2 p-3 text-xs text-foreground">
                <code>{'cd backend\npython scripts/admin_cli.py list'}</code>
              </pre>
            </section>

            <section className="space-y-2 text-sm text-muted-foreground">
              <h2 className="flex items-center gap-2 font-medium text-foreground">
                <KeyRound size={15} aria-hidden="true" /> If you forgot the password
              </h2>
              <p>
                Either reset it interactively in the terminal, or mint a
                one-time code there and redeem it below. Both revoke every
                existing admin session.
              </p>
              <pre className="overflow-x-auto rounded-lg border border-border bg-surface-2 p-3 text-xs text-foreground">
                <code>
                  {
                    'python scripts/admin_cli.py reset-password\npython scripts/admin_cli.py recovery-token'
                  }
                </code>
              </pre>
            </section>

            <form onSubmit={handleSubmit} className="space-y-4 border-t border-border pt-5" noValidate>
              <div>
                <label htmlFor="recovery-token" className="mb-1.5 block text-sm font-medium text-foreground">
                  Recovery code
                </label>
                <input
                  id="recovery-token"
                  name="token"
                  type="text"
                  autoComplete="off"
                  autoCapitalize="none"
                  autoCorrect="off"
                  spellCheck={false}
                  required
                  value={token}
                  onChange={(event) => setToken(event.target.value)}
                  disabled={submitting}
                  aria-invalid={Boolean(fieldErrors.token)}
                  className={ADMIN_INPUT_CLASS}
                  placeholder="Code printed by the terminal CLI"
                />
                {fieldErrors.token && (
                  <p role="alert" className="mt-1 text-xs text-error">{fieldErrors.token}</p>
                )}
              </div>

              <div>
                <label htmlFor="recovery-password" className="mb-1.5 block text-sm font-medium text-foreground">
                  New password
                </label>
                <div className="relative">
                  <input
                    id="recovery-password"
                    name="password"
                    type={showPassword ? 'text' : 'password'}
                    autoComplete="new-password"
                    required
                    value={password}
                    onChange={(event) => setPassword(event.target.value)}
                    disabled={submitting}
                    aria-invalid={Boolean(fieldErrors.password)}
                    className={`${ADMIN_INPUT_CLASS} pr-11`}
                    placeholder="••••••••••••"
                  />
                  <button
                    type="button"
                    onClick={() => setShowPassword((v) => !v)}
                    aria-label={showPassword ? 'Hide password' : 'Show password'}
                    aria-pressed={showPassword}
                    className="absolute right-1 top-1/2 flex h-9 w-9 -translate-y-1/2 cursor-pointer items-center justify-center rounded-md text-muted-foreground transition-colors hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand"
                  >
                    {showPassword ? <EyeOff size={16} /> : <Eye size={16} />}
                  </button>
                </div>
                {fieldErrors.password && (
                  <p role="alert" className="mt-1 text-xs text-error">{fieldErrors.password}</p>
                )}
              </div>

              <div>
                <label htmlFor="recovery-confirmation" className="mb-1.5 block text-sm font-medium text-foreground">
                  Confirm new password
                </label>
                <input
                  id="recovery-confirmation"
                  name="confirmation"
                  type={showPassword ? 'text' : 'password'}
                  autoComplete="new-password"
                  required
                  value={confirmation}
                  onChange={(event) => setConfirmation(event.target.value)}
                  disabled={submitting}
                  aria-invalid={Boolean(fieldErrors.confirmation)}
                  className={ADMIN_INPUT_CLASS}
                  placeholder="••••••••••••"
                />
                {fieldErrors.confirmation && (
                  <p role="alert" className="mt-1 text-xs text-error">{fieldErrors.confirmation}</p>
                )}
              </div>

              {formError && (
                <p
                  role="alert"
                  aria-live="polite"
                  className="rounded-lg border border-error/30 bg-error/10 px-3 py-2 text-sm text-error"
                >
                  {formError}
                </p>
              )}

              <button
                type="submit"
                disabled={submitting}
                className="flex h-11 w-full cursor-pointer items-center justify-center gap-2 rounded-lg bg-brand-solid text-sm font-semibold text-brand-foreground transition-colors hover:bg-brand-solid-hover focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand focus-visible:ring-offset-2 focus-visible:ring-offset-surface-1 disabled:cursor-not-allowed disabled:opacity-50"
              >
                {submitting ? (
                  <>
                    <LoaderIcon size={16} animate /> Resetting password…
                  </>
                ) : (
                  <>
                    <ShieldCheck size={16} aria-hidden="true" /> Reset password
                  </>
                )}
              </button>
              <p className="text-xs leading-relaxed text-muted-foreground">
                The code works once and expires after 15 minutes. Existing
                administrator sessions are revoked when it is used.
              </p>
            </form>
          </div>
        )}

        {done && (
          <div className="space-y-4 text-center">
            <CheckCircle2 size={28} aria-hidden="true" className="mx-auto text-success" />
            <p className="text-sm text-foreground">
              Password updated. Every existing admin session was revoked —
              sign in with the new password.
            </p>
            <Link
              href="/admin/login"
              className="flex h-11 w-full items-center justify-center rounded-lg bg-brand-solid text-sm font-semibold text-brand-foreground transition-colors hover:bg-brand-solid-hover focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand"
            >
              Go to sign in
            </Link>
          </div>
        )}

        <p className="mt-6 text-center text-xs text-muted-foreground">
          <Link href="/admin/login" className="underline underline-offset-2 hover:text-foreground">
            Back to sign in
          </Link>
        </p>
      </motion.div>
    </div>
  );
}
