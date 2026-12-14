import type { MetadataRoute } from 'next';
import { getSiteUrl } from '@/lib/site';

/**
 * `/sitemap.xml`
 *
 * Only genuinely public, indexable pages are listed: the landing page and the
 * Revora Cloud Desktop presentation page (/desktop). The in-app documentation
 * under /docs/* is reachable above and linked from the landing page, but it is
 * served inside the application shell, so it stays discoverable via links to
 * those public pages rather than listed as separate sitemap entries.
 *
 * Deliberately excluded (they are authentication-gated or transient and carry
 * `X-Robots-Tag: noindex` via `src/proxy.ts`):
 *   /dashboard, /repositories, /reviews/*, /settings/*, /profile, /guide,
 *   /login, /register, /auth/callback, /waking-up and every /api/ route.
 */
export default function sitemap(): MetadataRoute.Sitemap {
  const siteUrl = getSiteUrl();

  return [
    {
      url: `${siteUrl}/`,
      lastModified: new Date(),
      changeFrequency: 'weekly',
      priority: 1,
    },
    {
      url: `${siteUrl}/desktop`,
      lastModified: new Date(),
      changeFrequency: 'monthly',
      priority: 0.8,
    },
  ];
}
