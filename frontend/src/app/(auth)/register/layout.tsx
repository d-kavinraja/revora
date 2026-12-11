import type { Metadata } from 'next';

import { Header } from '@/components/layout/header';
import { Footer } from '@/components/ui/footer';

/**
 * The register route is kept as an honest description of the install path, so
 * the browser title should say what the page is rather than promise account
 * creation the product does not offer.
 */
export const metadata: Metadata = {
  title: 'Registration closed',
  robots: { index: false, follow: false },
};

/**
 * The register segment owns the full auth chrome: the Header (kept from the
 * shared (auth) layout so /login can drop it), the #auth-main landmark, and
 * the compact page footer after it. /login omits both header and footer in
 * its own segment layout.
 */
export default function RegisterLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <>
      <Header variant="auth" />
      <main
        id="auth-main"
        className="relative flex flex-1 flex-col items-center justify-center overflow-hidden"
      >
        {children}
      </main>
      <Footer compact logoSrc="/revora-logo.png" className="relative z-20" />
    </>
  );
}
