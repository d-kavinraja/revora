'use client';

import Link from 'next/link';

import { DESKTOP_RELEASE, availableDesktopAssets } from '@/lib/desktop-downloads';

import { ASSETS } from './assets';
import { Split } from './bloom-split';

/**
 * Desktop section. Presents Revora Cloud Desktop (Available) and Revora Local
 * (Planning and development) as the two separate products they are, reusing
 * the `setup` section's grid/cards so the landing keeps one visual language.
 * Download buttons live on /desktop and in /docs/desktop-downloads: the
 * installers are GitHub Actions build artifacts with expiry, not permanent
 * release assets, so this section must not invent release URLs.
 */
const PLATFORM_CARDS = [
  {
    pill: 'Windows',
    title: 'MSI installer.',
    body: (
      <>
        A 64-bit MSI (<code>Revora.Cloud.msi</code>) with Start Menu and Desktop
        shortcuts, installed and removed from Windows Settings like any other app.
      </>
    ),
    facts: ['64-bit (x64)', 'SmartScreen steps in the guide', 'Uninstall in Settings'],
    guideHref: '/docs/desktop-windows',
    guideLabel: 'Windows guide',
  },
  {
    pill: 'macOS',
    title: 'DMG or app ZIP.',
    body: (
      <>
        A universal app (<code>Revora.Cloud.dmg</code> /{' '}
        <code>Revora.Cloud.app.zip</code>) for Apple silicon and Intel, with the
        Gatekeeper first-launch steps for this unsigned build.
      </>
    ),
    facts: ['Universal binary', 'No chmod needed for the ZIP', 'Open Anyway, never disable Gatekeeper'],
    guideHref: '/docs/desktop-macos',
    guideLabel: 'macOS guide',
  },
  {
    pill: 'Linux',
    title: 'DEB, RPM or AppImage.',
    body: (
      <>
        <code>revora-cloud.deb</code> for Debian-based systems,{' '}
        <code>revora-cloud.rpm</code> for Fedora and RPM-based systems, and a
        portable AppImage — each with its own verified guide.
      </>
    ),
    facts: ['Ubuntu 24.04 / Fedora 41 verified', 'Menu entry: revora-cloud', 'Portable AppImage option'],
    guideHref: '/docs/desktop-linux',
    guideLabel: 'Linux guides',
  },
] as const;

export function BloomDesktop() {
  const published = availableDesktopAssets().length > 0;
  const downloadHref = published ? DESKTOP_RELEASE.latestPageUrl : '/desktop';
  return (
    <section className="setup" id="desktop">
      <div className="sq-field" data-count="12" aria-hidden="true" />

      <div className="setup-cloud" aria-hidden="true">
        {/* eslint-disable-next-line @next/next/no-img-element -- remote CloudFront watercolor asset, matching bloom-setup */}
        <img className="drift-a" src={ASSETS.CLOUD_A} alt="" />
        <div className="glass" style={{ left: '22%', top: '24%', width: '13%' }} />
        <div className="glass" style={{ left: '58%', top: '52%', width: '11%' }} />
        <div className="glass" style={{ left: '76%', top: '30%', width: '12%' }} />
      </div>

      <div className="section-head">
        <span className="pill reveal">Desktop app</span>
        <Split className="h2 split">Revora Cloud, as a desktop app.</Split>
        <p className="reveal" style={{ maxWidth: '62ch' }}>
          Revora Cloud Desktop opens the deployed Revora Cloud platform in its own
          window on Windows, macOS, and Linux — same sign-in, same reviews, no
          browser tabs. It is not a local backend.
        </p>
      </div>

      <div className="models-grid">
        {PLATFORM_CARDS.map((card) => (
          <article key={card.pill} className="model-card">
            <span className="glass model-glass" aria-hidden="true" />
            <span className="pill">{card.pill}</span>
            <h3>{card.title}</h3>
            <p>{card.body}</p>
            <ul className="model-list" aria-label={`${card.pill} desktop facts`}>
              {card.facts.map((fact) => (
                <li key={fact}>{fact}</li>
              ))}
            </ul>
            <Link className="model-action" href={card.guideHref}>
              {card.guideLabel} →
            </Link>
          </article>
        ))}
      </div>

      <div className="models-actions reveal">
        <Link href={downloadHref}>
          {published ? `Download ${DESKTOP_RELEASE.tag} →` : 'Desktop downloads →'}
        </Link>
        <Link href="/docs/desktop-downloads">Verify checksums →</Link>
        {published ? (
          <a href={DESKTOP_RELEASE.pageUrl} target="_blank" rel="noopener noreferrer">
            Release notes →
          </a>
        ) : null}
        <Link href="/docs/desktop-troubleshooting">Troubleshooting →</Link>
      </div>

      <div className="desktop-local-note reveal">
        <span className="pill">Revora Local · Planning and development</span>
        <p>
          <strong>Revora Local</strong> is a separate product under planning and
          development — a future local-first experience with no download yet. It is
          not part of the Cloud desktop installers above.
        </p>
      </div>
    </section>
  );
}
