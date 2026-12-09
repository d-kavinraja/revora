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

export default function LoginLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return children;
}
