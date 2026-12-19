'use client';

import { useState } from 'react';
import Link from 'next/link';
import { usePathname } from 'next/navigation';
import {
  AppWindow,
  BookOpen,
  Boxes,
  ChevronRight,
  Database,
  Download,
  FileCode2,
  FolderGit2,
  HeartPulse,
  History,
  KeyRound,
  LifeBuoy,
  Monitor,
  Rocket,
  Settings2,
  ShieldCheck,
  SlidersHorizontal,
  Terminal,
  UserRoundPlus,
  Wrench,
} from 'lucide-react';
import { FaApple, FaGithub, FaLinux, FaWindows } from 'react-icons/fa6';

import { DOC_BY_SLUG, DOC_SECTIONS } from '@/lib/docs-content';
import { ModKbd } from './mod-kbd';

const SLUG_ICONS: Record<string, typeof BookOpen> = {
  intro: BookOpen,
  quickstart: Rocket,
  'environment-setup': Settings2,
  'first-run-setup': UserRoundPlus,
  'local-repositories': FolderGit2,
  'providers-and-kllm': Boxes,
  'review-lifecycle': History,
  'admin-portal': SlidersHorizontal,
  'storage-and-migrations': Database,
  'environment-variables': KeyRound,
  'verification-architecture': ShieldCheck,
  'launcher-reference': Terminal,
  'api-and-health': HeartPulse,
  troubleshooting: LifeBuoy,
  'desktop-overview': Monitor,
  'desktop-downloads': Download,
  'desktop-linux': AppWindow,
  'desktop-troubleshooting': Wrench,
};

/**
 * Documentation sidebar navigation: quiet section heads with a chevron,
 * muted items, and a filled indigo-tinted row plus a 3px accent bar for the
 * active page (see `.docs-link` in globals.css).
 *
 * The search field renders only where `showSearch` is set (the mobile
 * drawer); on desktop the header's 252px search pill is the single trigger.
 */
export function DocsNav({
  onNavigate,
  onSearchOpen,
  showSearch = false,
}: {
  onNavigate?: () => void;
  onSearchOpen?: () => void;
  showSearch?: boolean;
}) {
  const pathname = usePathname();
  const [closed, setClosed] = useState<Set<string>>(new Set());

  const activeSection = DOC_SECTIONS.find((section) =>
    section.slugs.some((slug) =>
      slug === 'intro' ? pathname === '/docs' : pathname === `/docs/${slug}`,
    ),
  )?.title;

  const toggle = (title: string) =>
    setClosed((previous) => {
      const next = new Set(previous);
      if (next.has(title)) next.delete(title);
      else next.add(title);
      return next;
    });

  return (
    <div>
      {showSearch ? (
        <button
          type="button"
          onClick={onSearchOpen}
          className="docs-focus mb-5 flex h-11 w-full items-center gap-2 rounded-lg border border-[var(--docs-border-strong)] bg-card px-3 text-sm text-muted-foreground transition-colors duration-150 hover:border-brand hover:text-foreground active:bg-[var(--docs-accent-soft)]"
          aria-haspopup="dialog"
        >
          <span className="flex-1 text-left">Search</span>
          <ModKbd className="rounded border border-border bg-muted px-1.5 py-0.5 font-mono text-[11px] text-muted-foreground" />
        </button>
      ) : null}

      <nav aria-label="Documentation">
        {DOC_SECTIONS.map((section) => {
          const isOpen = section.title === activeSection || !closed.has(section.title);
          return (
            <div key={section.title} className="mb-4 last:mb-0">
              <button
                type="button"
                onClick={() => toggle(section.title)}
                aria-expanded={isOpen}
                className="docs-focus flex min-h-11 w-full items-center justify-between rounded-md px-2 py-1.5 text-left text-[13px] font-semibold text-foreground transition-colors duration-150 hover:bg-[var(--docs-hover)] active:bg-[var(--docs-accent-soft)] lg:min-h-0"
              >
                {section.title}
                <ChevronRight
                  size={13}
                  aria-hidden="true"
                  className={`shrink-0 text-muted-foreground transition-transform duration-150 ${isOpen ? 'rotate-90' : ''}`}
                />
              </button>
              {isOpen ? (
                <ul className="mt-1 space-y-0.5 pl-2">
                  {section.slugs.map((slug) => {
                    const doc = DOC_BY_SLUG[slug];
                    const href = slug === 'intro' ? '/docs' : `/docs/${slug}`;
                    const active = pathname === href;
                    const Icon =
                      slug === 'github-app-setup'
                        ? FaGithub
                        : slug === 'desktop-windows'
                          ? FaWindows
                          : slug === 'desktop-macos'
                            ? FaApple
                            : slug.startsWith('desktop-linux-')
                              ? FaLinux
                              : (SLUG_ICONS[slug] ?? FileCode2);
                    return (
                      <li key={slug}>
                        <Link
                          href={href}
                          onClick={onNavigate}
                          aria-current={active ? 'page' : undefined}
                          className="docs-focus docs-link flex min-h-11 items-start gap-2 px-2.5 py-2 text-[13px] leading-snug lg:min-h-0"
                        >
                          <Icon size={14} aria-hidden="true" className="mt-0.5 shrink-0" />
                          <span className="min-w-0 break-words">{doc.title}</span>
                        </Link>
                      </li>
                    );
                  })}
                </ul>
              ) : null}
            </div>
          );
        })}
      </nav>
    </div>
  );
}
