import type { Metadata } from 'next';
// The instrument panel styles belong to the auth shell, not only to the page
// that happens to render the backdrop: /register uses the same panel.
import '@/components/auth/auth-stage.css';

/**
 * Sign-in and registration belong to the application flow, not to public content, so
 * they are explicitly excluded from search results (and from the sitemap). They keep a
 * descriptive title for browser tabs and shares.
 */
export const metadata: Metadata = {
  title: 'Sign in or create an account',
  robots: { index: false, follow: false },
};

/**
 * Shared auth shell. The top Header, the <main> landmark, and the compact
 * footer are owned by each segment layout (login/ and register/) instead of
 * this shell: /register renders Header + main + footer as before, while
 * /login renders only its main — its Auth9 panels carry the back link and
 * header controls (theme toggle, GitHub, Install GitHub App) themselves.
 */
export default function AuthLayout({ children }: { children: React.ReactNode }) {
  return (
    <div className="flex min-h-[calc(100dvh-var(--revora-announcement-height,0px))] flex-col bg-surface-1 dark:bg-background">
      <a
        href="#auth-main"
        className="sr-only focus:not-sr-only focus:absolute focus:left-4 focus:top-4 focus:z-[100] focus:rounded-lg focus:bg-background focus:px-4 focus:py-2 focus:text-sm focus:font-medium focus:text-foreground focus:outline-none focus:ring-2 focus:ring-brand focus:ring-offset-2 focus:ring-offset-background"
      >
        Skip to sign in
      </a>
      {children}
    </div>
  );
}
