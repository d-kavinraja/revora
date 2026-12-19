'use client';

import { useEffect, useRef } from 'react';
import { usePathname } from 'next/navigation';
import { useThemeStore } from '@/store/useThemeStore';
import { useAdminThemeStore } from '@/store/useAdminThemeStore';

export function ThemeProvider({
  children,
  preferencesHydrated,
}: {
  children: React.ReactNode;
  preferencesHydrated: boolean;
}) {
  const pathname = usePathname();
  // The first-run setup gate lives on the same instrument surface as the admin
  // console (same theme key, same type scale), so it follows the admin rules.
  const isAdmin =
    (pathname?.startsWith('/admin') ?? false) ||
    (pathname?.startsWith('/setup') ?? false);
  const theme = useThemeStore((s) => s.theme);
  const adminTheme = useAdminThemeStore((s) => s.theme);

  const prevPathnameRef = useRef<string | null>(null);
  const savedPreChatThemeRef = useRef<'dark' | 'light' | null>(null);
  const chatThemeRef = useRef<'light' | 'dark' | null>(null);

  // Manual toggle detector while on /chat. Subscribes to theme changes so we
  // can distinguish a user-initiated toggle from the auto-switch on entry.
  // Unsubscribes when leaving /chat.
  useEffect(() => {
    if (!preferencesHydrated || pathname !== '/chat') return;
    const unsubscribe = useThemeStore.subscribe((state, prev) => {
      if (state.theme === prev.theme) return;
      if (chatThemeRef.current === null) return;
      if (state.theme === chatThemeRef.current) return; // auto-switch, not manual
      // Manual toggle detected — clear saved ref so leaving /chat won't override.
      savedPreChatThemeRef.current = null;
      chatThemeRef.current = state.theme;
    });
    return unsubscribe;
  }, [pathname, preferencesHydrated]);

  // Route-transition effect: auto-switch on entering /chat, restore on leaving.
  // Dependencies are strictly [pathname] (never [theme]) so manual toggles
  // never trigger infinite loops or immediate reverts.
  useEffect(() => {
    if (!preferencesHydrated) return;
    const prev = prevPathnameRef.current;
    prevPathnameRef.current = pathname ?? null;

    // Skip the first render (prev is null) to avoid triggering on direct
    // navigation / refresh — respect the user's stored preference.
    if (prev === null) return;

    if (prev !== '/chat' && pathname === '/chat') {
      // Entering /chat
      const current = useThemeStore.getState().theme;
      if (current === 'dark') {
        savedPreChatThemeRef.current = 'dark';
        chatThemeRef.current = 'light';
        useThemeStore.getState().setTheme('light');
      } else {
        savedPreChatThemeRef.current = null;
        chatThemeRef.current = current;
      }
    } else if (prev === '/chat' && pathname !== '/chat') {
      // Leaving /chat
      if (savedPreChatThemeRef.current === 'dark') {
        useThemeStore.getState().setTheme('dark');
      }
      savedPreChatThemeRef.current = null;
      chatThemeRef.current = null;
    }
  }, [pathname, preferencesHydrated]);

  useEffect(() => {
    if (!preferencesHydrated) return;
    const root = document.documentElement;
    root.classList.remove('light', 'dark', 'admin-light', 'admin-dark');
    if (isAdmin) {
      root.classList.add(adminTheme === 'dark' ? 'admin-dark' : 'admin-light');
    } else {
      root.classList.add(theme);
    }
    root.style.colorScheme = isAdmin ? adminTheme : theme;
  }, [theme, adminTheme, isAdmin, preferencesHydrated]);

  useEffect(() => {
    if (!preferencesHydrated || isAdmin) return;
    const mq = window.matchMedia('(prefers-color-scheme: dark)');
    // First visit (nothing stored): follow the OS preference. The boot script
    // already painted this choice; this aligns the store and the selector.
    if (!localStorage.getItem('revora-theme')) {
      useThemeStore.getState().setTheme(mq.matches ? 'dark' : 'light');
    }
    const handler = (e: MediaQueryListEvent) => {
      const stored = localStorage.getItem('revora-theme');
      if (!stored) {
        useThemeStore.getState().setTheme(e.matches ? 'dark' : 'light');
      }
    };
    mq.addEventListener('change', handler);
    return () => mq.removeEventListener('change', handler);
  }, [isAdmin, preferencesHydrated]);

  return <>{children}</>;
}