'use client';

import { useRouter } from 'next/navigation';
import { ArrowUpRight, LogIn } from 'lucide-react';

import { AuthBackdrop } from '@/components/auth/auth-stage';
import { REVORA } from '@/lib/site';

/**
 * Registration is disabled today. This route used to be a gradient card in a
 * different visual language; it now uses the same access-instrument panel as
 * the sign-in page so the two auth pages read as one shell, and it states the
 * real path instead of ending at a disabled form.
 */
export default function RegisterPage() {
  const router = useRouter();

  return (
    <div className="relative w-full">
      <AuthBackdrop />

      <div className="relative z-10 mx-auto w-full max-w-[420px] px-5 py-10 sm:px-0">
        <section
          className="auth-rise auth-panel overflow-hidden p-6 sm:p-8"
          aria-labelledby="register-title"
        >
          <p className="text-[10px] font-semibold uppercase tracking-[0.12em] text-muted-foreground">
            Registration
          </p>
          <h1
            id="register-title"
            className="mt-2 text-[1.625rem] font-semibold leading-[1.2] tracking-[-0.02em] text-foreground"
          >
            Registration is closed
          </h1>
          <p className="mt-2 text-sm leading-relaxed text-muted-foreground">
            Revora accounts are created through the GitHub App. Install{' '}
            <span className="font-medium text-foreground">Revora-PR</span> on the
            repositories you want reviewed, then sign in with the account that
            installed it.
          </p>

          <button
            type="button"
            onClick={() => router.push('/login')}
            className="mt-6 flex h-12 w-full items-center justify-center gap-2.5 rounded-lg border border-transparent bg-brand-solid text-sm font-semibold text-brand-foreground shadow-[inset_0_1px_0_rgba(255,255,255,0.14)] transition-[background-color,box-shadow,transform] duration-150 hover:bg-brand-solid-hover active:translate-y-px focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand focus-visible:ring-offset-2 focus-visible:ring-offset-[var(--card)]"
          >
            <LogIn size={16} aria-hidden="true" />
            Continue to sign in
          </button>

          <div className="mt-5 flex items-start gap-2 border-t border-border pt-4 text-xs leading-relaxed text-muted-foreground">
            <ArrowUpRight
              size={14}
              className="mt-0.5 shrink-0"
              aria-hidden="true"
            />
            <span>
              Need the app first?{' '}
              <a
                href={REVORA.github.app}
                target="_blank"
                rel="noopener noreferrer"
                className="font-medium text-foreground underline decoration-border underline-offset-4 transition-colors hover:decoration-brand"
              >
                Install the Revora-PR GitHub App
              </a>
              .
            </span>
          </div>
        </section>
      </div>
    </div>
  );
}
