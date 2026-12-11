'use client';

import Link from 'next/link';
import { useEffect, useRef, useState } from 'react';
import { usePathname } from 'next/navigation';
import { ArrowUpRight, Menu, PanelLeft, Search, X } from 'lucide-react';

import { DocsNav } from '@/components/docs/docs-nav';
import { DocsSearch } from '@/components/docs/docs-search';
import { ModKbd } from '@/components/docs/mod-kbd';
import { useFocusTrap } from '@/components/docs/use-focus-trap';
import { ThemeToggle } from '@/components/ui/theme-toggle';
import { DOC_BY_SLUG, DOC_SECTIONS } from '@/lib/docs-content';
import { REVORA } from '@/lib/site';

const GithubIcon = ({ size = 18 }: { size?: number }) => (
  <svg viewBox="0 0 24 24" width={size} height={size} fill="currentColor" aria-hidden="true">
    <path d="M12 .5C5.73.5.9 5.33.9 11.6c0 4.9 3.17 9.05 7.58 10.53.55.1.76-.24.76-.53v-1.87c-3.08.68-3.73-1.29-3.73-1.29-.51-1.29-1.24-1.63-1.24-1.63-1.01-.69.08-.68.08-.68 1.12.08 1.71 1.15 1.71 1.15 1 1.72 2.63 1.22 3.27.94.1-.73.39-1.24.71-1.52-2.46-.28-5.05-1.23-5.05-5.48 0-1.21.43-2.21 1.14-2.99-.11-.28-.49-1.41.11-2.94 0 0 .93-.3 3.05 1.15a10.5 10.5 0 0 1 5.55 0c2.12-1.45 3.05-1.15 3.05-1.15.6 1.53.22 2.66.11 2.94.71.78 1.78 1.78 1.14 2.99 0 4.26-2.6 5.19-5.07 5.47.4.35.76 1.03.76 2.08v3.09c0 .3.2.65.77.53A11.1 11.1 0 0 0 23.1 11.6C23.1 5.33 18.27.5 12 .5Z" />
  </svg>
);

function slugHref(slug: string): string {
  return slug === 'intro' ? '/docs' : `/docs/${slug}`;
}

/** Bottom-anchored sidebar utilities, shared by desktop and the drawer. */
function DocsSidebarFooter() {
  const linkClass =
    'flex min-h-9 items-center gap-2 rounded-md px-2 text-[12.5px] font-medium text-muted-foreground transition-colors duration-150 hover:bg-[#0f172a]/[0.045] hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand/60 dark:hover:bg-white/[0.06]';
  return (
    <div className="mt-auto border-t border-border px-3.5 py-3">
      <ul className="m-0 list-none space-y-0.5 p-0">
        <li>
          <a
            href={REVORA.github.repo}
            target="_blank"
            rel="noopener noreferrer"
            className={linkClass}
          >
            <GithubIcon size={13} />
            GitHub Repository
            <ArrowUpRight size={12} className="ml-auto" aria-hidden="true" />
          </a>
        </li>
      </ul>
      <p className="mt-2 flex items-center gap-1.5 px-2 font-mono text-[11px] text-muted-foreground">
        <span aria-hidden="true" className="h-1.5 w-1.5 rounded-full bg-brand" />
        v1 · {Object.keys(DOC_BY_SLUG).length} guides
      </p>
    </div>
  );
}

/**
 * Documentation shell inside the Revora app, modelled on docs.observal.io:
 * a split 64px header (brand over the sidebar, 252px search pill in the main
 * column), a section tabs row, a 288px collapsible sidebar, and a mobile
 * drawer. Observal tokens (teal primary, hairlines, canvases) are scoped to
 * this wrapper via CSS variables; content and slugs are unchanged.
 */
export default function DocsLayout({ children }: { children: React.ReactNode }) {
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [searchOpen, setSearchOpen] = useState(false);
  const [sidebarOpen, setSidebarOpen] = useState(true);
  const menuButtonRef = useRef<HTMLButtonElement>(null);
  const drawerRef = useRef<HTMLDivElement>(null);
  const drawerCloseRef = useRef<HTMLButtonElement>(null);
  const searchTriggerRef = useRef<HTMLButtonElement>(null);
  useFocusTrap(drawerRef, drawerOpen, {
    initialFocus: drawerCloseRef,
    returnFocus: menuButtonRef,
  });
  const closeDrawer = () => setDrawerOpen(false);  const openSearch = () => {
    setDrawerOpen(false);
    setSearchOpen(true);
  };

  const pathname = usePathname() ?? '/docs';
  const [lastPath, setLastPath] = useState(pathname);
  if (lastPath !== pathname) {
    // Adjust state during render (not an effect): any navigation - including
    // browser back - closes the mobile drawer immediately.
    setLastPath(pathname);
    setDrawerOpen(false);
  }
  const activeSection =
    DOC_SECTIONS.find((section) =>
      section.slugs.some((slug) => {
        const href = slugHref(slug);
        return href === '/docs' ? pathname === '/docs' : pathname.startsWith(href);
      }),
    ) ?? DOC_SECTIONS[0];

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement | null;
      const editing =
        !!target &&
        (target.tagName === 'INPUT' ||
          target.tagName === 'TEXTAREA' ||
          target.isContentEditable);
      if (event.metaKey || event.ctrlKey) {
        if (event.key.toLowerCase() === 'k') {
          event.preventDefault();
          setDrawerOpen(false);
          setSearchOpen((open) => !open);
        }
      } else if (event.key === '/' && !editing) {
        event.preventDefault();
        setDrawerOpen(false);
        setSearchOpen(true);
      } else if (event.key === 'Escape') {
        setDrawerOpen(false);
      }
    };
    document.addEventListener('keydown', onKeyDown);
    return () => document.removeEventListener('keydown', onKeyDown);
  }, []);

  useEffect(() => {
    if (!drawerOpen) return;
    const previous = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    return () => {
      document.body.style.overflow = previous;
    };
  }, [drawerOpen]);

  return (
    <div className="min-h-dvh bg-[#e3f2fd] font-sans text-foreground [--background:#e3f2fd] [--border:#90caf9] [--brand:#1565c0] [--brand-solid:#0d47a1] [--brand-solid-hover:#1565c0] [--brand-foreground:#ffffff] [--card:#ffffff] [--muted-foreground:#1565c0] [--ring:#1976d2] dark:bg-[#061a3a] dark:[--background:#061a3a] dark:[--border:#1d4673] dark:[--brand:#90caf9] dark:[--brand-solid:#90caf9] dark:[--brand-solid-hover:#bbdefb] dark:[--brand-foreground:#082a4f] dark:[--card:#0b2447] dark:[--muted-foreground:#bbdefb] dark:[--ring:#64b5f6]">
      <a
        href="#docs-main"
        className="sr-only focus:not-sr-only focus:absolute focus:left-3 focus:top-3 focus:z-[80] focus:rounded-lg focus:bg-card focus:px-3 focus:py-2 focus:text-sm focus:font-medium focus:outline-none focus:ring-2 focus:ring-brand/60"
      >
        Skip to content
      </a>

      <header className="sticky top-0 z-50 border-b border-border bg-background/85 backdrop-blur-md">
        <div className="flex h-16">
          {/* Brand segment sits over the sidebar column, like the reference. */}
          <div className="flex w-16 shrink-0 items-center gap-2 border-r border-border px-3 lg:w-72 lg:px-4">
            <button
              ref={menuButtonRef}
              type="button"
              onClick={() => setDrawerOpen(true)}
              aria-expanded={drawerOpen}
              aria-label="Open documentation menu"
              className="inline-flex h-11 w-11 shrink-0 items-center justify-center rounded-lg text-muted-foreground transition-colors hover:bg-muted hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand/60 lg:hidden"
            >
              <Menu size={18} aria-hidden="true" />
            </button>
            <Link
              href="/"
              className="hidden items-center gap-2 rounded-md focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand/60 focus-visible:ring-offset-2 focus-visible:ring-offset-background lg:flex"
            >
              {/* eslint-disable-next-line @next/next/no-img-element -- brand asset served from /public */}
              <img src="/revora-logo.png" alt="" width={24} height={24} className="rounded-md" />
              <span className="font-heading text-[15px] font-semibold tracking-tight">Revora</span>
              <span className="text-sm text-muted-foreground">Docs</span>
            </Link>
            <button
              type="button"
              onClick={() => setSidebarOpen((open) => !open)}
              aria-expanded={sidebarOpen}
              aria-label={sidebarOpen ? 'Collapse documentation sidebar' : 'Expand documentation sidebar'}
              className="ml-auto hidden h-8 w-8 items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-muted hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand/60 lg:inline-flex"
            >
              <PanelLeft size={16} aria-hidden="true" />
            </button>
          </div>

          {/* Main header segment: 252px search pill, then utilities. */}
          <div className="flex min-w-0 flex-1 items-center gap-2 px-3 sm:px-5">
            <button
              type="button"
              onClick={() => setSearchOpen(true)}
              aria-haspopup="dialog"
              className="hidden h-9 w-[252px] shrink-0 items-center gap-2 rounded-lg border border-border bg-muted/40 px-3 text-sm text-muted-foreground transition-colors duration-150 hover:border-brand/50 hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand/60 md:flex"
            >
              <Search size={14} aria-hidden="true" className="shrink-0" />
              <span className="flex-1 truncate text-left">Search</span>
              <ModKbd className="rounded border border-border bg-background px-1.5 py-0.5 font-mono text-[11px]" />
            </button>

            <div className="ml-auto flex shrink-0 items-center gap-1">
              <button
                ref={searchTriggerRef}
                type="button"
                onClick={() => setSearchOpen(true)}
                aria-label="Search documentation"
                className="inline-flex h-11 w-11 items-center justify-center rounded-lg text-muted-foreground transition-colors hover:bg-muted hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand/60 md:hidden"
              >
                <Search size={16} aria-hidden="true" />
              </button>
              <ThemeToggle />
              <a
                href={REVORA.github.repo}
                target="_blank"
                rel="noopener noreferrer"
                aria-label="Revora repository on GitHub"
                title="Revora repository on GitHub"
                className="inline-flex h-10 w-10 items-center justify-center rounded-lg text-muted-foreground transition-colors hover:bg-muted hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand/60 focus-visible:ring-offset-2 focus-visible:ring-offset-background sm:h-9 sm:w-9"
              >
                <GithubIcon />
              </a>
              <Link
                href="/"
                className="ml-1 hidden rounded-full bg-brand-solid px-3.5 py-1.5 text-[13px] font-semibold text-brand-foreground shadow-sm transition-[background-color,box-shadow,transform] duration-150 hover:bg-brand-solid-hover hover:shadow-md active:translate-y-px focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand/60 focus-visible:ring-offset-2 focus-visible:ring-offset-background sm:inline-flex"
              >
                Open Revora App
              </Link>
            </div>
          </div>
        </div>
      </header>

      {drawerOpen ? (
        <div className="fixed inset-0 z-[60] lg:hidden" role="dialog" aria-modal="true" aria-label="Documentation menu">
          <button
            type="button"
            aria-label="Close documentation menu"
            onClick={closeDrawer}
            className="absolute inset-0 cursor-default bg-foreground/40 backdrop-blur-[2px]"
          />
          <div
            ref={drawerRef}
            tabIndex={-1}
            className="absolute inset-y-0 left-0 flex w-[86%] max-w-sm flex-col overflow-hidden overscroll-contain border-r border-border bg-background shadow-xl focus:outline-none"
          >
            <div className="flex items-center justify-between border-b border-border p-4">
              <span className="flex items-center gap-2">
                {/* eslint-disable-next-line @next/next/no-img-element -- brand asset served from /public */}
                <img src="/revora-logo.png" alt="" width={22} height={22} className="rounded-md" />
                <span className="text-sm font-semibold">Revora Docs</span>
              </span>
              <button
                ref={drawerCloseRef}
                type="button"
                onClick={closeDrawer}
                aria-label="Close documentation menu"
                className="inline-flex h-11 w-11 items-center justify-center rounded-lg text-muted-foreground transition-colors hover:bg-muted hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand/60"
              >
                <X size={16} aria-hidden="true" />
              </button>
            </div>
            <div className="flex-1 overflow-y-auto px-3.5 py-4">
              <DocsNav onNavigate={closeDrawer} onSearchOpen={openSearch} />
            </div>
            <DocsSidebarFooter />
          </div>
        </div>
      ) : null}

      <div className="flex w-full">
        {sidebarOpen ? (
          <aside className="sticky top-16 hidden h-[calc(100dvh-4rem)] w-72 shrink-0 flex-col justify-between border-r border-border lg:flex">
            <div className="flex-1 overflow-y-auto px-3.5 py-4 [scrollbar-width:thin]">
              <DocsNav onSearchOpen={() => setSearchOpen(true)} />
            </div>
            <DocsSidebarFooter />
          </aside>
        ) : null}

        <div className="min-w-0 flex-1">
          <nav
            aria-label="Documentation sections"
            className="sticky top-16 z-40 overflow-x-auto border-b border-border bg-background/85 backdrop-blur-md [-ms-overflow-style:none] [scrollbar-width:none] [&::-webkit-scrollbar]:hidden"
          >
            <div className="flex items-center gap-1 px-4 sm:px-6">
              {DOC_SECTIONS.map((section) => {
                const first = section.slugs[0];
                const active = activeSection.title === section.title;
                return (
                  <Link
                    key={section.title}
                    href={slugHref(first)}
                    aria-current={active ? 'page' : undefined}
                    className={`relative whitespace-nowrap px-2.5 py-3 text-sm transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand/60 focus-visible:ring-inset ${
                      active
                        ? 'font-medium text-foreground after:absolute after:inset-x-2 after:bottom-0 after:h-0.5 after:rounded-full after:bg-brand'
                        : 'text-muted-foreground hover:text-foreground'
                    }`}
                  >
                    {section.title}
                  </Link>
                );
              })}
              <span className="ml-auto hidden shrink-0 pl-4 font-mono text-[11px] text-muted-foreground xl:block">
                {Object.keys(DOC_BY_SLUG).length} guides · v1
              </span>
            </div>
          </nav>

          <main id="docs-main" className="mx-auto w-full max-w-[1080px] px-4 py-8 sm:px-6 lg:py-10">
            {children}
          </main>
        </div>
      </div>

      {/* Remount on each open so the query/index always start clean. */}
      <DocsSearch
        key={searchOpen ? 'open' : 'closed'}
        open={searchOpen}
        onClose={() => setSearchOpen(false)}
        returnFocus={searchTriggerRef}
      />
    </div>
  );
}
