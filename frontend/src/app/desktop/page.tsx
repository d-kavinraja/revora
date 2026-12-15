import type { Metadata } from 'next';
import Image from 'next/image';
import Link from 'next/link';
import { ArrowRight, Cloud, Download, HardDrive, ShieldCheck } from 'lucide-react';
import { FaApple, FaLinux, FaWindows } from 'react-icons/fa6';

import { ThemeToggle } from '@/components/ui/theme-toggle';
import { DotBackground } from '@/components/layout/dot-background';
import {
  DESKTOP_CHECKSUM_URL,
  DESKTOP_RELEASE,
  availableDesktopAssets,
  desktopAssets,
  type DesktopPlatform,
} from '@/lib/desktop-downloads';
import { REVORA } from '@/lib/site';

const description =
  'Download Revora Cloud Desktop for Windows (MSI), macOS (DMG and app ZIP, universal), and Linux (DEB, RPM, AppImage), with per-platform installation guides and checksum verification.';

export const metadata: Metadata = {
  title: 'Revora Cloud Desktop for Windows, macOS and Linux',
  description,
  keywords: [
    'Revora Cloud Desktop',
    'desktop app',
    'Windows MSI installer',
    'macOS DMG',
    'Linux DEB',
    'Linux RPM',
    'AppImage',
    'AI code review desktop',
  ],
  alternates: { canonical: '/desktop' },
  openGraph: {
    type: 'website',
    url: '/desktop',
    siteName: REVORA.systemName,
    title: 'Revora Cloud Desktop for Windows, macOS and Linux',
    description,
    locale: 'en_US',
  },
  twitter: {
    card: 'summary_large_image',
    title: 'Revora Cloud Desktop for Windows, macOS and Linux',
    description,
  },
};

/**
 * Public presentation page for the Revora Cloud Desktop installers.
 *
 * Download buttons come from `@/lib/desktop-downloads`: stable GitHub Release
 * asset URLs, rendered only while the release is published. Never hardcode a
 * download URL or an installer filename here.
 */
const PLATFORMS: ReadonlyArray<{
  name: string;
  platform: DesktopPlatform;
  icon: typeof FaWindows;
  facts: readonly string[];
  guideHref: string;
  guideLabel: string;
}> = [
  {
    name: 'Windows',
    platform: 'Windows',
    icon: FaWindows,
    facts: ['64-bit (x64) MSI installer', 'Start Menu and Desktop shortcuts', 'Uninstall from Windows Settings'],
    guideHref: '/docs/desktop-windows',
    guideLabel: 'Windows installation guide',
  },
  {
    name: 'macOS',
    platform: 'macOS',
    icon: FaApple,
    facts: ['Universal: Apple silicon + Intel', 'DMG or app ZIP install', 'Unsigned build — Gatekeeper steps included'],
    guideHref: '/docs/desktop-macos',
    guideLabel: 'macOS installation guide',
  },
  {
    name: 'Linux',
    platform: 'Linux',
    icon: FaLinux,
    facts: ['DEB for Debian, Ubuntu, Mint, Pop!_OS', 'RPM for Fedora and RPM-based systems', 'AppImage portable option'],
    guideHref: '/docs/desktop-linux',
    guideLabel: 'Linux installation guides',
  },
];

const PRIMARY_LINK =
  'inline-flex min-h-11 w-full items-center justify-center gap-2 rounded-full bg-brand-solid px-5 text-sm font-semibold text-brand-foreground shadow-sm transition-all hover:bg-brand-solid-hover hover:shadow-md active:translate-y-px focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand/60 focus-visible:ring-offset-2 focus-visible:ring-offset-background';
const SECONDARY_LINK =
  'inline-flex min-h-9 w-full items-center justify-center gap-2 rounded-full border border-border bg-card px-4 text-[13px] font-semibold text-foreground transition-colors hover:border-brand/40 hover:bg-muted focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand/60 dark:border-[#90caf9]/35 dark:bg-white/[0.06]';

export default function DesktopPage() {
  const published = availableDesktopAssets().length > 0;
  return (
    <div className="relative min-h-dvh bg-background text-foreground">
      {/* Same dotted survey canvas as the signed-in app, so the public
          desktop page reads as part of Revora rather than a detached sheet. */}
      <DotBackground />
      <header className="relative z-10 border-b border-border">
        <div className="mx-auto flex h-16 max-w-6xl items-center justify-between gap-4 px-5 sm:px-8">
          <Link href="/" className="inline-flex items-center gap-2.5 font-heading text-base font-semibold tracking-tight focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand/60">
            {/* The logo PNG carries transparent padding: nudge the box so the
                visible mark, not the file edge, lines up with #desktop-title. */}
            <Image src="/revora-logo.png" alt="" width={28} height={28} className="ml-[-4.8px]" />
            Revora
          </Link>
          <nav aria-label="Desktop page" className="flex items-center gap-4 text-sm font-medium">
            <Link href="/docs/desktop-overview" className="hidden text-muted-foreground transition-colors hover:text-foreground sm:inline">
              Documentation
            </Link>
            <Link href="/desktop" aria-current="page" className="text-brand-solid dark:text-[#90caf9]">
              Desktop
            </Link>
            <ThemeToggle />
          </nav>
        </div>
      </header>

      <main className="relative z-10 mx-auto max-w-6xl px-5 pb-20 sm:px-8">
        <section aria-labelledby="desktop-title" className="pt-12 sm:pt-16">
          <div className="flex flex-wrap items-center gap-3">
            <Image src="/revora-logo.png" alt="Revora logo" width={52} height={52} />
            <span className="inline-flex items-center gap-1.5 rounded-full bg-emerald-500/10 px-3 py-1 text-xs font-semibold text-emerald-700 ring-1 ring-emerald-500/30 dark:text-emerald-300">
              <Cloud size={13} aria-hidden="true" />
              Available · {DESKTOP_RELEASE.tag}
            </span>
            {published ? (
              <a
                href={DESKTOP_RELEASE.pageUrl}
                target="_blank"
                rel="noopener noreferrer"
                className="text-xs font-semibold text-brand-solid underline-offset-4 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand/60 dark:text-[#90caf9]"
              >
                Release notes ({DESKTOP_RELEASE.tag})
              </a>
            ) : null}
          </div>
          <h1 id="desktop-title" className="mt-6 max-w-3xl font-heading text-4xl font-semibold leading-tight tracking-tight text-[#0d47a1] sm:text-5xl dark:text-[#e3f2fd]">
            Revora Cloud Desktop
          </h1>
          <p className="mt-4 max-w-[68ch] text-pretty text-[17px] leading-relaxed text-muted-foreground">
            The deployed Revora Cloud platform in a dedicated desktop window — for
            Windows, macOS, and Linux. It opens{' '}
            <span className="font-medium text-foreground">https://revora-pr.vercel.app/</span>{' '}
            and you sign in with your usual Revora account. It is not a standalone
            local backend: reviews still run on the Revora Cloud instance.
          </p>
        </section>

        <section aria-labelledby="desktop-platforms" className="mt-12">
          <h2 id="desktop-platforms" className="font-heading text-xl font-semibold tracking-tight">
            Choose your platform
          </h2>
          <ul className="mt-5 grid list-none gap-4 p-0 md:grid-cols-3">
            {PLATFORMS.map((platform) => (
              <li key={platform.name} className="m-0">
                <article className="flex h-full flex-col rounded-2xl border border-border bg-card p-6 dark:border-[#90caf9]/25 dark:bg-white/[0.04]">
                  <platform.icon size={30} aria-hidden="true" className="text-brand dark:text-[#90caf9]" />
                  <h3 className="mt-4 font-heading text-lg font-semibold tracking-tight">{platform.name}</h3>
                  <ul className="mt-3 space-y-1.5 text-sm leading-relaxed text-muted-foreground">
                    {desktopAssets(platform.platform).map((asset) => (
                      <li key={asset.id}>
                        <code className="rounded bg-muted px-1.5 py-0.5 font-mono text-[13px] text-foreground">{asset.file}</code>
                      </li>
                    ))}
                  </ul>
                  <ul className="mt-4 flex-1 space-y-2 text-sm leading-relaxed text-muted-foreground">
                    {platform.facts.map((fact) => (
                      <li key={fact} className="flex gap-2">
                        <span aria-hidden="true" className="mt-2 h-1.5 w-1.5 shrink-0 rounded-full bg-brand/70" />
                        {fact}
                      </li>
                    ))}
                  </ul>
                  <div className="mt-6 space-y-3">
                    {published ? (
                      <>
                        {desktopAssets(platform.platform).map((asset, index) => (
                          <a
                            key={asset.id}
                            href={asset.url}
                            className={index === 0 ? PRIMARY_LINK : SECONDARY_LINK}
                          >
                            <Download size={15} aria-hidden="true" />
                            {index === 0 ? `Download for ${platform.name}` : asset.label}
                          </a>
                        ))}
                        <p className="text-xs leading-relaxed text-muted-foreground">
                          GitHub Release {DESKTOP_RELEASE.tag} · verify against{' '}
                          <code className="font-mono">SHA256SUMS.txt</code>.
                        </p>
                      </>
                    ) : (
                      <p className="text-xs leading-relaxed text-muted-foreground">
                        The installer release is not published yet. The installation guide
                        describes the packages that will be published.
                      </p>
                    )}
                    <Link
                      href={platform.guideHref}
                      className="group inline-flex min-h-11 items-center gap-1.5 text-sm font-semibold text-brand-solid focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand/60 dark:text-[#90caf9]"
                    >
                      {platform.guideLabel}
                      <ArrowRight size={15} aria-hidden="true" className="transition-transform group-hover:translate-x-0.5" />
                    </Link>
                  </div>
                </article>
              </li>
            ))}
          </ul>
        </section>

        <section aria-labelledby="desktop-verify" className="mt-10 rounded-2xl border border-border bg-card p-6 sm:p-8 dark:border-[#90caf9]/25 dark:bg-white/[0.04]">
          <h2 id="desktop-verify" className="flex items-center gap-2.5 font-heading text-lg font-semibold tracking-tight">
            <ShieldCheck size={20} aria-hidden="true" className="text-brand dark:text-[#90caf9]" />
            Verify before you install
          </h2>
          <p className="mt-3 max-w-[56ch] text-sm leading-relaxed text-muted-foreground">
            Every artifact ZIP contains its installers in an{' '}
            <code className="rounded bg-muted px-1.5 py-0.5 font-mono text-[13px] text-foreground">installers/</code>{' '}
            folder with a <code className="rounded bg-muted px-1.5 py-0.5 font-mono text-[13px] text-foreground">SHA256SUMS.txt</code>{' '}
            manifest. Compare your file&apos;s SHA-256 hash with the manifest before
            installing — the guides include the exact Windows, macOS, and Linux
            commands. The current installers are unsigned, so Windows SmartScreen
            and macOS Gatekeeper warnings are expected; each guide covers the safe
            per-app approval steps without disabling those protections globally.
          </p>
          <div className="mt-4 flex flex-wrap items-center gap-x-6 gap-y-2">
            <Link
              href="/docs/desktop-downloads"
              className="group inline-flex min-h-11 items-center gap-1.5 text-sm font-semibold text-brand-solid focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand/60 dark:text-[#90caf9]"
            >
              Downloads &amp; checksum verification
              <ArrowRight size={15} aria-hidden="true" className="transition-transform group-hover:translate-x-0.5" />
            </Link>
            {published ? (
              <a
                href={DESKTOP_CHECKSUM_URL}
                className="inline-flex min-h-11 items-center gap-1.5 text-sm font-semibold text-brand-solid underline-offset-4 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand/60 dark:text-[#90caf9]"
              >
                SHA256SUMS.txt
              </a>
            ) : null}
          </div>
        </section>

        <section aria-labelledby="revora-local" className="mt-10 rounded-2xl border border-amber-500/40 bg-amber-500/[0.06] p-6 sm:p-8">
          <div className="flex flex-wrap items-center gap-3">
            <HardDrive size={20} aria-hidden="true" className="text-amber-600 dark:text-amber-300" />
            <h2 id="revora-local" className="font-heading text-lg font-semibold tracking-tight">
              Revora Local
            </h2>
            <span className="rounded-full bg-amber-500/15 px-3 py-1 text-xs font-semibold text-amber-800 ring-1 ring-amber-500/35 dark:text-amber-200">
              Planning and development
            </span>
          </div>
          <p className="mt-3 max-w-[56ch] text-sm leading-relaxed text-muted-foreground">
            Revora Local is a separate, future local-first application experience
            for local execution and local repository workflows. It is under
            planning and development: there is <strong className="text-foreground">no Revora Local download</strong>{' '}
            yet, and it is not bundled into the Revora Cloud Desktop installers
            above. This section will gain download options only when Revora Local
            is actually released.
          </p>
        </section>

        <footer className="mt-12 border-t border-border pt-8 text-sm text-muted-foreground">
          <p>
            New to the desktop app? Start with the{' '}
            <Link href="/docs/desktop-overview" className="font-medium text-brand-solid underline-offset-4 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand/60 dark:text-[#90caf9]">
              Revora Cloud Desktop overview
            </Link>{' '}
            or jump straight to{' '}
            <Link href="/docs/desktop-troubleshooting" className="font-medium text-brand-solid underline-offset-4 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand/60 dark:text-[#90caf9]">
              desktop troubleshooting
            </Link>
            .
          </p>
        </footer>
      </main>
    </div>
  );
}
