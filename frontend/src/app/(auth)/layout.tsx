import type { Metadata } from 'next';
import { Header } from '@/components/layout/header';
import { Footer } from '@/components/ui/footer';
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

export default function AuthLayout({ children }: { children: React.ReactNode }) {
  return (
    <div className="flex min-h-[calc(100dvh-var(--revora-announcement-height,0px))] flex-col bg-surface-1 dark:bg-background">
      <a
        href="#auth-main"
        className="sr-only focus:not-sr-only focus:absolute focus:left-4 focus:top-4 focus:z-[100] focus:rounded-lg focus:bg-background focus:px-4 focus:py-2 focus:text-sm focus:font-medium focus:text-foreground focus:outline-none focus:ring-2 focus:ring-brand focus:ring-offset-2 focus:ring-offset-background"
      >
        Skip to sign in
      </a>
      <Header variant="auth" />
      <main
        id="auth-main"
        className="relative flex flex-1 flex-col items-center justify-center overflow-hidden"
      >
        {children}
      </main>
      <Footer compact logoSrc="/revora-logo.png" className="relative z-20" />
    </div>
  );
}
