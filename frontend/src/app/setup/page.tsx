'use client';

import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react';
import { useRouter } from 'next/navigation';
import Image from 'next/image';
import Link from 'next/link';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { motion, useReducedMotion } from 'framer-motion';
import {
  AlertTriangle,
  CheckCircle2,
  Eye,
  EyeOff,
  Lock,
  ShieldCheck,
  Terminal,
} from 'lucide-react';
import { adminApi } from '@/lib/api';
import {
  fetchSetupStatus,
  submitSetup,
  validateSetupCredentials,
  hasFieldErrors,
  setupStateMessage,
  SETUP_PASSWORD_MIN,
  SETUP_USERNAME_MAX,
  type FieldErrors,
  type SetupStatus,
} from '@/lib/setup';
import { LoaderIcon } from '@/components/ui/loader-icon';
import { ThemeToggle } from '@/components/ui/theme-toggle';
import { DotBackground } from '@/components/layout/dot-background';
import { ADMIN_INPUT_CLASS } from '@/components/admin/controls';
import { useAdminThemeStore } from '@/store/useAdminThemeStore';
import { isDefinitiveSessionRejection } from '@/lib/auth-session';

type ViewState =
  | { kind: 'loading' }
  | { kind: 'ready'; status: SetupStatus }
  | { kind: 'error'; message: string };

type Phase = 'form' | 'creating' | 'confirming' | 'already-signed-in';

const FIELD_CLASS = `${ADMIN_INPUT_CLASS} pr-11`;

/**
 * First-run setup.
 *
 * The page never decides on its own whether setup is needed: it asks the
 * backend, which answers from the database (an administrator row or the
 * completion marker), never from the presence of an `.env` file. The form is
 * rendered only for `state === "required"`; every other state shows the
 * accurate next step instead of a control that would fail.
 */
export default function SetupPage() {
  const router = useRouter();
  const queryClient = useQueryClient();
  const reducedMotion = useReducedMotion();
  const adminTheme = useAdminThemeStore((s) => s.theme);
  const toggleAdminTheme = useAdminThemeStore((s) => s.toggleTheme);

  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [confirmation, setConfirmation] = useState('');
  const [showPassword, setShowPassword] = useState(false);
  const [showConfirmation, setShowConfirmation] = useState(false);
  const [fieldErrors, setFieldErrors] = useState<FieldErrors>({});
  const [touched, setTouched] = useState<Record<keyof FieldErrors, boolean>>({
    username: false,
    password: false,
    confirmation: false,
  });
  const [phase, setPhase] = useState<Phase>('form');
  const [formError, setFormError] = useState<string | null>(null);
  const submittedRef = useRef(false);

  // The authoritative state comes from the backend on every load; the query
  // cache also lets a 409 (setup finished elsewhere) re-read it without a
  // manual state machine.
  const {
    data: status,
    error: statusError,
    isPending,
    refetch: refetchStatus,
  } = useQuery({
    queryKey: ['setup', 'status'],
    queryFn: ({ signal }) => fetchSetupStatus(signal),
    retry: 1,
    staleTime: 0,
    gcTime: 0,
  });

  const view: ViewState = isPending
    ? { kind: 'loading' }
    : statusError || !status
      ? {
          kind: 'error',
          message:
            'The backend did not answer. Make sure Revora is running, then retry.',
        }
      : { kind: 'ready', status };

  // Live field validation, but only after a field is submitted once or has been
  // visited: an error under an empty box the user has not reached is noise.
  useEffect(() => {
    if (phase !== 'form') return;
    const errors = validateSetupCredentials({
      username,
      password,
      confirmation,
    });
    setFieldErrors(
      submittedRef.current
        ? errors
        : {
            username: touched.username ? errors.username : undefined,
            password: touched.password ? errors.password : undefined,
            confirmation: touched.confirmation
              ? errors.confirmation
              : undefined,
          },
    );
  }, [username, password, confirmation, touched, phase]);

  const finishSignIn = useCallback(async () => {
    setPhase('confirming');
    try {
      // Never trust the create response alone: prove the first-party cookie
      // resolves to the persisted admin session before leaving the page.
      const session = await adminApi.session();
      queryClient.setQueryData(['admin', 'session'], session);
      router.replace('/admin/environment?welcome=1');
    } catch (err) {
      if (isDefinitiveSessionRejection(err)) {
        setPhase('form');
        setFormError(
          'The administrator account was created, but the session could not be confirmed. Sign in with the credentials you just chose.',
        );
        router.replace('/admin/login');
        return;
      }
      setPhase('already-signed-in');
      setFormError(
        'The administrator account was created, but the authentication service is temporarily unreachable. Your session has not been discarded.',
      );
    }
  }, [queryClient, router]);

  const handleSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (phase !== 'form') return;

    submittedRef.current = true;
    const errors = validateSetupCredentials({
      username,
      password,
      confirmation,
    });
    setFieldErrors(errors);
    if (hasFieldErrors(errors)) {
      const first = document.querySelector<HTMLInputElement>(
        '[aria-invalid="true"]',
      );
      first?.focus();
      return;
    }

    setFormError(null);
    setPhase('creating');
    try {
      await submitSetup({ username, password, confirmation });
      // The password is no longer needed in page memory.
      setPassword('');
      setConfirmation('');
      await finishSignIn();
    } catch (err) {
      const status = (err as { status?: number }).status;
      setPhase('form');
      if (status === 409) {
        // Setup was completed elsewhere (another tab, or a recovery CLI run).
        // Re-read the authoritative state; the complete state itself explains
        // the next step, so no duplicate banner is added here.
        await refetchStatus();
        return;
      }
      if (status === 429) {
        setFormError('Too many attempts. Wait a minute, then try again.');
        return;
      }
      setFormError(
        err instanceof Error && err.message
          ? err.message
          : 'The administrator account could not be created. Please try again.',
      );
    }
  };

  const busy = phase === 'creating' || phase === 'confirming';
  const buttonLabel =
    phase === 'creating'
      ? 'Creating administrator…'
      : phase === 'confirming'
        ? 'Signing in…'
        : 'Create administrator';

  const handleContinue = () => {
    if (phase !== 'already-signed-in') return;
    router.replace('/admin/login');
  };

  return (
    <div className="relative flex min-h-screen w-full items-center justify-center overflow-hidden bg-background px-4 py-10">
      <DotBackground />
      <div className="absolute right-4 top-4 z-10">
        <ThemeToggle
          theme={adminTheme}
          onToggle={toggleAdminTheme}
          className="h-9 w-9"
        />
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
          <p className="admin-eyebrow">First run</p>
          <h1 className="mt-1.5 font-heading text-xl font-bold text-foreground">
            Create the administrator account
          </h1>
          <p className="mt-1.5 text-sm text-muted-foreground">
            {view.kind === 'ready'
              ? setupStateMessage(view.status.state)
              : 'Checking this installation…'}
          </p>
        </div>

        {view.kind === 'loading' && (
          <div className="flex items-center justify-center py-8">
            <LoaderIcon size={22} className="text-brand" animate />
            <span className="sr-only">Checking setup state</span>
          </div>
        )}

        {view.kind === 'error' && (
          <div role="alert" className="space-y-4">
            <p className="rounded-lg border border-error/30 bg-error/10 px-3 py-2 text-sm text-error">
              {view.message}
            </p>
            <button
              type="button"
              onClick={() => void refetchStatus()}
              className="h-11 w-full cursor-pointer rounded-lg border border-border text-sm font-medium text-foreground transition-colors hover:bg-surface-2 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand"
            >
              Retry
            </button>
          </div>
        )}

        {view.kind === 'ready' && view.status.state === 'required' && (
          <form onSubmit={handleSubmit} className="space-y-4" noValidate>
            <div>
              <label
                htmlFor="setup-username"
                className="mb-1.5 block text-sm font-medium text-foreground"
              >
                Username
              </label>
              <input
                id="setup-username"
                name="username"
                type="text"
                autoComplete="username"
                autoCapitalize="none"
                autoCorrect="off"
                spellCheck={false}
                maxLength={SETUP_USERNAME_MAX}
                required
                value={username}
                onChange={(event) => setUsername(event.target.value)}
                onBlur={() => setTouched((t) => ({ ...t, username: true }))}
                disabled={busy}
                aria-invalid={Boolean(fieldErrors.username)}
                aria-describedby="setup-username-hint"
                className={ADMIN_INPUT_CLASS}
                placeholder="owner"
              />
              <p
                id="setup-username-hint"
                className="mt-1 text-xs text-muted-foreground"
              >
                3–{SETUP_USERNAME_MAX} characters. Letters, digits, dot, dash or
                underscore.
              </p>
              {fieldErrors.username && (
                <p role="alert" className="mt-1 text-xs text-error">
                  {fieldErrors.username}
                </p>
              )}
            </div>

            <PasswordField
              id="setup-password"
              label="Password"
              autoComplete="new-password"
              value={password}
              onChange={setPassword}
              visible={showPassword}
              onToggleVisible={() => setShowPassword((v) => !v)}
              disabled={busy}
              error={fieldErrors.password}
              onBlur={() => setTouched((t) => ({ ...t, password: true }))}
              hint={`At least ${SETUP_PASSWORD_MIN} characters. Stored as a bcrypt hash.`}
            />

            <PasswordField
              id="setup-confirmation"
              label="Confirm password"
              autoComplete="new-password"
              value={confirmation}
              onChange={setConfirmation}
              visible={showConfirmation}
              onToggleVisible={() => setShowConfirmation((v) => !v)}
              disabled={busy}
              error={fieldErrors.confirmation}
              onBlur={() => setTouched((t) => ({ ...t, confirmation: true }))}
            />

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
              disabled={busy}
              className="flex h-11 w-full cursor-pointer items-center justify-center gap-2 rounded-lg bg-brand-solid text-sm font-semibold text-brand-foreground transition-colors hover:bg-brand-solid-hover focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand focus-visible:ring-offset-2 focus-visible:ring-offset-surface-1 disabled:cursor-not-allowed disabled:opacity-50"
            >
              {busy ? (
                <>
                  <LoaderIcon size={16} animate />
                  {buttonLabel}
                </>
              ) : (
                <>
                  <ShieldCheck size={16} aria-hidden="true" />
                  {buttonLabel}
                </>
              )}
            </button>

            <p className="flex items-start gap-2 text-xs leading-relaxed text-muted-foreground">
              <Lock size={13} aria-hidden="true" className="mt-0.5 shrink-0" />
              <span>
                This runs once and only on this machine. Nobody can claim the
                account after this step.
              </span>
            </p>

            <p className="text-xs leading-relaxed text-muted-foreground">
              GitHub, AI provider keys, kLLM, PostgreSQL and Redis are{' '}
              <strong className="font-medium text-foreground">not</strong>{' '}
              required to finish. Add them later in Settings.
            </p>
          </form>
        )}

        {view.kind === 'ready' && view.status.state === 'complete' && (
          <CompleteState detail={view.status.detail} />
        )}

        {view.kind === 'ready' && view.status.state === 'locked' && (
          <LockedState detail={view.status.detail} />
        )}

        {view.kind === 'ready' &&
          view.status.state === 'unavailable' && (
            <div role="alert" className="space-y-4">
              <p className="rounded-lg border border-warning/30 bg-warning/10 px-3 py-2 text-sm text-foreground">
                {view.status.detail ??
                  'The setup state could not be read from the database.'}
              </p>
              <button
                type="button"
                onClick={() => void refetchStatus()}
                className="h-11 w-full cursor-pointer rounded-lg border border-border text-sm font-medium text-foreground transition-colors hover:bg-surface-2 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand"
              >
                Retry
              </button>
            </div>
          )}

        {phase === 'already-signed-in' && (
          <div className="mt-4 space-y-3">
            {formError && (
              <p
                role="alert"
                className="rounded-lg border border-warning/30 bg-warning/10 px-3 py-2 text-sm text-foreground"
              >
                {formError}
              </p>
            )}
            <button
              type="button"
              onClick={handleContinue}
              className="h-11 w-full cursor-pointer rounded-lg bg-brand-solid text-sm font-semibold text-brand-foreground transition-colors hover:bg-brand-solid-hover focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand"
            >
              Go to sign in
            </button>
          </div>
        )}
      </motion.div>
    </div>
  );
}

function CompleteState({ detail }: { detail: string | null }) {
  return (
    <div className="space-y-4 text-center">
      <CheckCircle2
        size={28}
        aria-hidden="true"
        className="mx-auto text-success"
      />
      <p className="text-sm text-foreground">
        {detail ?? 'This installation already has an administrator account.'}
      </p>
      <Link
        href="/admin/login"
        className="flex h-11 w-full items-center justify-center rounded-lg bg-brand-solid text-sm font-semibold text-brand-foreground transition-colors hover:bg-brand-solid-hover focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand"
      >
        Sign in to the admin console
      </Link>
    </div>
  );
}

function LockedState({ detail }: { detail: string | null }) {
  return (
    <div className="space-y-4">
      <div className="flex items-start gap-2 rounded-lg border border-warning/30 bg-warning/10 px-3 py-2 text-sm text-foreground">
        <AlertTriangle
          size={16}
          aria-hidden="true"
          className="mt-0.5 shrink-0 text-warning"
        />
        <span>
          {detail ??
            'Setup was completed, but no administrator account exists. Public setup stays disabled.'}
        </span>
      </div>
      <p className="text-sm text-muted-foreground">
        Recover access from the terminal where the backend runs. New
        administrators cannot be created from the browser.
      </p>
      <pre className="overflow-x-auto rounded-lg border border-border bg-surface-2 p-3 text-xs text-foreground">
        <code>
          {'cd backend\n'}
          {'python scripts/admin_cli.py create\n'}
          {'python scripts/admin_cli.py list'}
        </code>
      </pre>
      <p className="flex items-center gap-2 text-xs text-muted-foreground">
        <Terminal size={13} aria-hidden="true" />
        Full recovery steps: docs/operations/troubleshooting.md
      </p>
      <Link
        href="/admin/login"
        className="flex h-11 w-full items-center justify-center rounded-lg border border-border text-sm font-medium text-foreground transition-colors hover:bg-surface-2 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand"
      >
        Go to sign in
      </Link>
    </div>
  );
}

function PasswordField({
  id,
  label,
  value,
  onChange,
  visible,
  onToggleVisible,
  disabled,
  error,
  onBlur,
  hint,
  autoComplete,
}: {
  id: string;
  label: string;
  value: string;
  onChange: (value: string) => void;
  visible: boolean;
  onToggleVisible: () => void;
  disabled: boolean;
  error?: string;
  onBlur: () => void;
  hint?: string;
  autoComplete: string;
}) {
  return (
    <div>
      <label
        htmlFor={id}
        className="mb-1.5 block text-sm font-medium text-foreground"
      >
        {label}
      </label>
      <div className="relative">
        <input
          id={id}
          name={id}
          type={visible ? 'text' : 'password'}
          autoComplete={autoComplete}
          required
          value={value}
          onChange={(event) => onChange(event.target.value)}
          onBlur={onBlur}
          disabled={disabled}
          aria-invalid={Boolean(error)}
          aria-describedby={hint ? `${id}-hint` : undefined}
          className={FIELD_CLASS}
          placeholder="••••••••••••"
        />
        <button
          type="button"
          onClick={onToggleVisible}
          aria-label={visible ? 'Hide password' : 'Show password'}
          aria-pressed={visible}
          disabled={disabled}
          className="absolute right-1 top-1/2 flex h-9 w-9 -translate-y-1/2 cursor-pointer items-center justify-center rounded-md text-muted-foreground transition-colors hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand disabled:cursor-not-allowed disabled:opacity-50"
        >
          {visible ? <EyeOff size={16} /> : <Eye size={16} />}
        </button>
      </div>
      {hint && !error && (
        <p id={`${id}-hint`} className="mt-1 text-xs text-muted-foreground">
          {hint}
        </p>
      )}
      {error && (
        <p role="alert" className="mt-1 text-xs text-error">
          {error}
        </p>
      )}
    </div>
  );
}
