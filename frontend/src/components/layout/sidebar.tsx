'use client';

import Link from 'next/link';
import Image from 'next/image';
import { usePathname } from 'next/navigation';
import { useAuthStore } from '@/store/useAuthStore';
import { useRouter } from 'next/navigation';
import { LayoutGridIcon, FolderIcon, ClipboardIcon, KeyIcon, GlobeIcon, ChartBarIcon, ActivityIcon, GitBranchIcon, LogoutIcon, MenuIcon, XIcon, TrendingUpIcon, BookOpenIcon, SettingsIcon, ZapIcon, MessageCircleIcon, ShieldCheckIcon, BoxIcon } from '@animateicons/react/lucide';
import { ArrowRight, HardDrive } from 'lucide-react';
import { ThemeToggle } from '@/components/ui/theme-toggle';
import { useEffect, useRef, useState } from 'react';
import { useChatModes } from '@/lib/use-chat-modes';
import { LOCAL_MODE_ROUTES } from '@/components/layout/local-mode-guard';
import { usePlatformFeatures, isFeatureEnabled } from '@/lib/use-platform-features';
import { DOCS_URL } from '@/lib/site';

// `feature` links a nav entry to a platform flag (§11.1); entries without one
// are always shown. Hiding is cosmetic — the server still enforces 503.
type NavLink = {
  href: string;
  label: string;
  icon: typeof LayoutGridIcon;
  feature?: string;
};

const navLinks: NavLink[] = [
  { href: '/dashboard', label: 'Dashboard', icon: LayoutGridIcon },
  { href: '/repositories', label: 'Repositories', icon: FolderIcon },
  { href: '/local-repositories', label: 'Local Repositories', icon: BoxIcon },
  { href: '/reviews', label: 'Reviews', icon: ClipboardIcon },
  { href: '/usage', label: 'Usage', icon: ChartBarIcon, feature: 'usage' },
  { href: '/analytics', label: 'Analytics', icon: TrendingUpIcon, feature: 'analytics' },
  { href: '/chat', label: 'Chat', icon: MessageCircleIcon, feature: 'chat' },
  { href: '/guide', label: 'Setup guide', icon: SettingsIcon, feature: 'guide' },
  // External documentation site: the same entry in GitHub and local modes.
  { href: DOCS_URL, label: 'Docs', icon: BookOpenIcon },
];

const bottomLinks: NavLink[] = [
  { href: '/settings/api-keys', label: 'API keys', icon: KeyIcon },
  { href: '/settings/providers', label: 'Providers', icon: GlobeIcon },
  { href: '/settings/kllm', label: 'kLLM', icon: ZapIcon, feature: 'kllm_page' },
  { href: '/settings/routing', label: 'Routing', icon: GitBranchIcon },
  { href: '/settings/review-policy', label: 'Review policy', icon: ShieldCheckIcon },
  { href: '/settings/health', label: 'Health', icon: ActivityIcon },
];

type IconHandle = { startAnimation: () => void; stopAnimation: () => void };

function NavLinkItem({ href, label, icon: Icon, isActive, collapsed, isNew, isDisabled }: { href: string; label: string; icon: React.ComponentType<{ ref?: React.Ref<IconHandle>; size?: number; isAnimated?: boolean }>; isActive: boolean; collapsed: boolean; isNew?: boolean; isDisabled?: boolean }) {
  const iconRef = useRef<IconHandle>(null);
  const isExternal = /^https?:\/\//i.test(href);
  const className = `cursor-target group/nav${isNew ? ' relative group/navnew nav-new-card' : ''} flex items-center gap-3 rounded-lg text-sm font-medium transition-all duration-150 ${
    collapsed ? 'justify-center px-2 py-2.5' : 'px-3 py-2.5'
  } ${
    isDisabled && !isActive
      ? 'text-muted-foreground hover:text-foreground hover:bg-foreground/[0.05]'
      : isActive
        ? 'bg-brand/8 dark:bg-brand/12 text-brand ring-1 ring-inset ring-brand/25'
        : 'text-foreground/70 hover:text-foreground hover:bg-foreground/[0.06]'
  }`;
  const title = isDisabled
    ? `${label} — unavailable`
    : collapsed
      ? isNew
        ? `${label} — New`
        : label
      : undefined;
  const content = (
    <>
      <span className={isActive ? 'text-brand' : 'text-foreground/70'}>
        <Icon ref={iconRef} size={16} isAnimated={false} />
      </span>
      {!collapsed && <span className="truncate">{label}</span>}
      {isNew && !collapsed && (
        <span className="nav-new-badge" aria-hidden="true">
          <span className="nav-new-label">New</span>
          <span className="nav-new-sparkle">✦</span>
        </span>
      )}
      {isNew && collapsed && (
        <span className="nav-new-badge nav-new-badge--dot" aria-hidden="true" />
      )}
      {isActive && !collapsed && (
        <div className="ml-auto w-1.5 h-1.5 rounded-full bg-brand" />
      )}
    </>
  );
  const interaction = {
    onMouseEnter: () => iconRef.current?.startAnimation(),
    onMouseLeave: () => iconRef.current?.stopAnimation(),
    title,
    'aria-label': isNew ? `${label} — New` : isDisabled ? `${label} — unavailable` : undefined,
    className,
  };
  if (isExternal) {
    // The Docs site is another origin: a real anchor opens it, while Next's
    // router would treat the absolute URL as an internal route.
    return (
      <a
        href={href}
        target="_blank"
        rel="noopener noreferrer"
        aria-current={undefined}
        {...interaction}
      >
        {content}
      </a>
    );
  }
  return (
    <Link href={href} aria-current={isActive ? 'page' : undefined} {...interaction}>
      {content}
    </Link>
  );
}

function BottomLinkItem({ href, label, icon: Icon, isActive, collapsed, isDisabled, isNew }: { href: string; label: string; icon: React.ComponentType<{ ref?: React.Ref<IconHandle>; size?: number; isAnimated?: boolean }>; isActive: boolean; collapsed: boolean; isDisabled?: boolean; isNew?: boolean }) {
  const iconRef = useRef<IconHandle>(null);
  return (
    <Link
      href={href}
      onMouseEnter={() => iconRef.current?.startAnimation()}
      onMouseLeave={() => iconRef.current?.stopAnimation()}
      aria-current={isActive ? 'page' : undefined}
      title={
        isDisabled
          ? `${label} — unavailable`
          : collapsed
            ? isNew
              ? `${label} — New`
              : label
            : undefined
      }
      aria-label={isNew ? `${label} — New` : isDisabled ? `${label} — unavailable` : undefined}
      className={`cursor-target group/nav${isNew ? ' relative group/navnew nav-new-card' : ''} flex items-center gap-3 rounded-lg text-sm font-medium transition-all duration-150 ${
        collapsed ? 'justify-center px-2 py-2.5' : 'px-3 py-2.5'
      } ${
        isDisabled && !isActive
          ? 'text-muted-foreground hover:text-foreground hover:bg-foreground/[0.05]'
          : isActive
            ? 'bg-brand/8 dark:bg-brand/12 text-brand ring-1 ring-inset ring-brand/25'
            : 'text-foreground/70 hover:text-foreground hover:bg-foreground/[0.06]'
      }`}
    >
      <span className={isActive ? 'text-brand' : 'text-foreground/70'}>
        <Icon ref={iconRef} size={16} isAnimated={false} />
      </span>
      {!collapsed && <span className="truncate">{label}</span>}
      {isNew && !collapsed && (
        <span className="nav-new-badge" aria-hidden="true">
          <span className="nav-new-label">New</span>
          <span className="nav-new-sparkle">✦</span>
        </span>
      )}
      {isNew && collapsed && (
        <span className="nav-new-badge nav-new-badge--dot" aria-hidden="true" />
      )}
    </Link>
  );
}

export function Sidebar() {
  const pathname = usePathname();
  const { user, logout, isLocalMode } = useAuthStore();
  const router = useRouter();
  const logoutIconRef = useRef<IconHandle>(null);
  const [collapsed, setCollapsed] = useState(false);
  const [mobileOpen, setMobileOpen] = useState(false);
  const [isLogoutModalOpen, setIsLogoutModalOpen] = useState(false);
  const [brokenAvatarSrc, setBrokenAvatarSrc] = useState<string | null>(null);
  // A broken avatar URL degrades to the initial without a retry loop: the
  // failed src is remembered, while any new user/image is attempted fresh.
  // Render-derived (no effect), so no cascading renders.
  const avatarSrc =
    user?.image && user.image !== brokenAvatarSrc ? user.image : null;

  useEffect(() => {
    const mq = window.matchMedia('(max-width: 768px)');
    const handler = (e: MediaQueryListEvent | MediaQueryList) => {
      if (e.matches) setCollapsed(false); // On mobile, we want the full menu to show when opened
    };
    handler(mq);
    mq.addEventListener('change', handler);
    return () => mq.removeEventListener('change', handler);
  }, []);



  const handleLogoutClick = () => {
    setIsLogoutModalOpen(true);
  };

  const handleConfirmLogout = async () => {
    setIsLogoutModalOpen(false);
    // Await server revocation + cookie deletion before navigating, so the
    // edge gate no longer sees a stale token and cannot bounce us back to
    // the dashboard. replace() keeps the dashboard out of history.
    await logout();
    router.replace('/login');
  };

  // A local review opens on the shared review page, whose canonical URL starts
  // with /reviews. A local session therefore keeps Local Repositories
  // highlighted while it reads its own review, so the rail never ends up with
  // no selected item after "Review changes".
  const sectionPath =
    isLocalMode && /^\/reviews\/[^/]+\/?$/.test(pathname)
      ? '/local-repositories'
      : pathname;
  const isActive = (href: string) =>
    sectionPath === href || sectionPath.startsWith(href + '/');

  const { data: features } = usePlatformFeatures();
  const { data: chatModes } = useChatModes();
  const isDisabled = (feature?: string) =>
    feature === 'chat'
      ? !chatModes?.temporary_enabled && !chatModes?.persistent_enabled
      : !!feature && !isFeatureEnabled(features, feature);
  // The local workspace only offers routes that work without GitHub (local
  // checkouts, chat/Model lab on BYOK providers, settings). Cloud surfaces are
  // hidden rather than shown disabled: a local user must never hit a dead end.
  const allowedInLocalMode = (href: string) =>
    // External links (the Docs site) need no backend route and are always safe.
    /^https?:\/\//i.test(href) ||
    LOCAL_MODE_ROUTES.some(
      (route) => href === route || href.startsWith(`${route}/`),
    );
  const visibleNavLinks = isLocalMode
    ? navLinks.filter((link) => allowedInLocalMode(link.href))
    : // GitHub mode is a GitHub workspace: local checkouts live in their own
      // mode, which has its own session and its own navigation.
      navLinks.filter((link) => link.href !== '/local-repositories');
  const visibleBottomLinks = isLocalMode
    ? bottomLinks.filter((link) => allowedInLocalMode(link.href))
    : bottomLinks;

  const sidebarWidth = collapsed ? 'w-[68px]' : 'w-[240px]';

  return (
    <>
      <div className="md:hidden fixed left-0 right-0 h-[var(--revora-app-header-h)] bg-sidebar border-b border-sidebar-border z-40 flex items-center px-4 justify-between pt-[env(safe-area-inset-top,0px)] shadow-sm" style={{ top: 'var(--revora-announcement-height, 0px)' }}>
        <div className="flex items-center gap-2.5">
          <Image src="/revora-logo.png" alt="Revora Logo" width={28} height={28} style={{ width: 28, height: 28 }} className="rounded-lg" />
          <span className="font-bold text-base text-foreground font-heading" style={{ fontFamily: 'var(--font-oxanium, inherit)' }}>Revora</span>
        </div>
        <div className="flex items-center gap-2">
          <button
            onClick={() => setMobileOpen(true)}
            className="p-2 rounded-lg bg-surface-2 border border-border text-muted-foreground hover:text-foreground transition-colors"
            aria-label="Open menu"
          >
            <MenuIcon size={20} />
          </button>
        </div>
      </div>

      {mobileOpen && (
        <div
          className="fixed inset-0 z-40 bg-black/60 backdrop-blur-sm md:hidden"
          onClick={() => setMobileOpen(false)}
        />
      )}

      <aside
        className={`fixed md:sticky ${sidebarWidth} border-r border-sidebar-border bg-sidebar flex flex-col shrink-0 transition-all duration-200 z-40 shadow-[4px_0_24px_rgba(0,0,0,0.02)] dark:shadow-[4px_0_24px_rgba(0,0,0,0.2)] ${
          mobileOpen ? 'translate-x-0' : '-translate-x-full md:translate-x-0'
        }`}
        style={{ top: 'var(--revora-announcement-height, 0px)', height: 'calc(100dvh - var(--revora-announcement-height, 0px))' }}
      >
        <div className={`h-16 px-4 border-b border-sidebar-border flex items-center ${collapsed ? 'justify-center' : 'justify-between'}`}>
          {!collapsed && (
            <div className="flex items-center gap-2.5 min-w-0">
              <Image
                src="/revora-logo.png"
                alt="Revora Logo"
                width={32}
                height={32}
                style={{ width: 32, height: 32 }}
                className="rounded-lg object-contain shrink-0"
              />
              <span className="font-bold text-lg tracking-tight text-foreground font-heading" style={{ fontFamily: 'var(--font-oxanium, inherit)' }}>Revora</span>
            </div>
          )}
          <div className="flex items-center gap-1">
            <ThemeToggle />
            <button
              onClick={() => setMobileOpen(false)}
              className="md:hidden p-1 rounded text-muted-foreground hover:text-foreground"
              aria-label="Close menu"
            >
              <XIcon size={16} />
            </button>
            <button
              onClick={() => setCollapsed(!collapsed)}
              className="hidden md:flex p-1.5 rounded-md text-muted-foreground hover:text-foreground hover:bg-foreground/[0.07] transition-colors"
              aria-label={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
            >
              <MenuIcon size={14} />
            </button>
          </div>
        </div>

        <nav className="flex-1 p-3 space-y-1 overflow-y-auto nav-scroll">
          {!collapsed && (
            <div className="text-[11px] font-semibold text-foreground/60 px-3 mb-2">
              Navigation
            </div>
          )}
          {visibleNavLinks.map((link) => (
            <NavLinkItem
              key={link.href}
              isNew={link.href === '/chat'}
              href={link.href}
              label={link.label}
              icon={link.icon}
              isActive={isActive(link.href)}
              collapsed={collapsed}
              isDisabled={isDisabled(link.feature)}
            />
          ))}

          {!collapsed && (
            <div className="text-[11px] font-semibold text-foreground/60 px-3 mt-5 mb-2">
              Settings
            </div>
          )}
          {collapsed && <div className="my-3 mx-2 border-t border-sidebar-border" />}
          {visibleBottomLinks.map((link) => (
            <BottomLinkItem
              key={link.href}
              href={link.href}
              label={link.label}
              icon={link.icon}
              isActive={isActive(link.href)}
              collapsed={collapsed}
              isDisabled={isDisabled(link.feature)}
              isNew={link.href === '/settings/kllm'}
            />
          ))}
        </nav>

        <div className="p-3 border-t border-sidebar-border">
          {isLocalMode ? (
            // Local workspace: identity is the machine, not an account. The
            // upgrade path to GitHub stays one click away.
            <div data-local-workspace-badge className="mb-2 rounded-lg border border-border bg-surface-2/60 px-2.5 py-2">
              <div className={`flex items-center gap-2 ${collapsed ? 'justify-center' : ''}`}>
                {/* A 28px tile inset inside a 12px-radius badge reads as a pill
                    unless its own radius is the nested value:
                    12px outer - 7.6px inset ~= 4.4px. */}
                <span
                  aria-hidden="true"
                  className="flex h-7 w-7 shrink-0 items-center justify-center rounded-[4.4px] bg-brand/10 text-brand"
                >
                  <HardDrive size={14} />
                </span>
                {!collapsed && (
                  <div className="min-w-0 flex-1">
                    <div className="text-xs font-semibold text-foreground truncate">
                      Local Workspace
                    </div>
                    <div className="truncate font-mono text-[10px] text-muted-foreground">
                      this machine only
                    </div>
                  </div>
                )}
              </div>
              {!collapsed && (
                <Link
                  href="/login"
                  data-upgrade-github
                  className="mt-2 flex items-center gap-1.5 rounded-md px-1 py-1 text-[11px] font-medium text-brand transition-colors hover:text-brand-hover hover:underline"
                >
                  <ArrowRight size={11} aria-hidden="true" />
                  Sign in with GitHub
                </Link>
              )}
            </div>
          ) : (
            <Link
              href="/profile"
              className={`cursor-target flex items-center gap-3 rounded-lg px-2 py-2 mb-2 transition-colors hover:bg-foreground/[0.07] ${collapsed ? 'justify-center' : ''}`}
            >
              {avatarSrc ? (
                // eslint-disable-next-line @next/next/no-img-element -- external avatar URLs may not be in next/image remotePatterns
                <img
                  src={avatarSrc}
                  alt={user?.name ?? 'User'}
                  onError={() => setBrokenAvatarSrc(avatarSrc)}
                  className="w-8 h-8 rounded-full object-cover shrink-0"
                />
              ) : (
                <div className="w-8 h-8 rounded-full bg-gradient-to-br from-brand to-brand-hover flex items-center justify-center uppercase font-bold text-xs text-white shrink-0">
                  {user?.name?.charAt(0) ?? '?'}
                </div>
              )}
              {!collapsed && (
                <div className="min-w-0 flex-1">
                  <div className="text-sm font-semibold text-foreground truncate">{user?.name}</div>
                  <div className="text-xs text-muted-foreground truncate">{user?.email}</div>
                </div>
              )}
            </Link>
          )}
          <button
            onClick={handleLogoutClick}
            onMouseEnter={() => logoutIconRef.current?.startAnimation()}
            onMouseLeave={() => logoutIconRef.current?.stopAnimation()}
            className={`cursor-target w-full flex items-center gap-2 rounded-lg text-sm text-foreground/70 hover:text-error hover:bg-error/10 transition-all duration-150 cursor-pointer ${
              collapsed ? 'justify-center px-2 py-2.5' : 'px-3 py-2.5'
            }`}
          >
            <LogoutIcon ref={logoutIconRef} size={16} isAnimated={false} />
            {!collapsed && <span>Sign out</span>}
          </button>
        </div>
      </aside>

      {isLogoutModalOpen && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 backdrop-blur-sm">
          <div className="p-6 rounded-xl border border-border bg-surface-1 text-foreground shadow-2xl flex flex-col gap-4 max-w-sm w-full mx-4">
            <h3 className="text-lg font-bold">Sign out</h3>
            <p className="text-sm text-muted-foreground">Are you sure you want to sign out?</p>
            <div className="flex justify-end gap-3 mt-4">
              <button
                onClick={() => setIsLogoutModalOpen(false)}
                className="cursor-target px-4 py-2 rounded-lg text-sm font-medium text-muted-foreground hover:text-foreground hover:bg-foreground/[0.07] transition-colors"
              >
                Cancel
              </button>
              <button
                onClick={handleConfirmLogout}
                className="cursor-target px-4 py-2 rounded-lg text-sm font-medium bg-error text-white hover:bg-error/90 transition-colors"
              >
                Sign out
              </button>
            </div>
          </div>
        </div>
      )}
    </>
  );
}

