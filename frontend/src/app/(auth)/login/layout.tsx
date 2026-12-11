import type { Metadata } from 'next';

/**
 * The sign-in route owns its browser title. Registration is disabled, so
 * "Sign in or create an account" over-promised; the auth layout keeps that
 * descriptive fallback for the register route.
 */
export const metadata: Metadata = {
  title: 'Sign in',
  robots: { index: false, follow: false },
};

/**
 * The login segment owns the #auth-main landmark (target of the skip link in
 * the shared auth layout) and deliberately renders neither the top Header
 * nor a page footer — unlike /register, whose segment layout keeps both.
 * The Auth9 panels carry the back link and the relocated
 * header controls (theme toggle, GitHub, Install GitHub App) themselves.
 */
export default function LoginLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <main
      id="auth-main"
      className="relative flex flex-1 flex-col items-center justify-center overflow-hidden"
    >
      {children}
    </main>
  );
}
