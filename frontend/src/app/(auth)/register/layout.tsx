import type { Metadata } from 'next';

/**
 * The register route is kept as an honest description of the install path, so
 * the browser title should say what the page is rather than promise account
 * creation the product does not offer.
 */
export const metadata: Metadata = {
  title: 'Registration closed',
  robots: { index: false, follow: false },
};

export default function RegisterLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return children;
}
