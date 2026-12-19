import { create } from 'zustand';
import { persist } from 'zustand/middleware';

type Theme = 'light' | 'dark';

interface ThemeState {
  theme: Theme;
  setTheme: (theme: Theme) => void;
  toggleTheme: () => void;
}

/**
 * Resolve the theme on the client: a stored choice wins, otherwise the OS
 * preference, otherwise dark. Mirrors the boot script in src/app/layout.tsx
 * so the first client render after hydration agrees with the class that is
 * already on <html> (the server snapshot is always `dark`, hence the
 * post-mount sync in ThemeProvider rather than reading this at render time).
 */
function getInitialTheme(): Theme {
  if (typeof window === 'undefined') return 'dark';
  try {
    const stored = localStorage.getItem('revora-theme');
    if (stored === 'light' || stored === 'dark') return stored;
    if (stored && stored.startsWith('{')) {
      const parsed = JSON.parse(stored) as { state?: { theme?: string } };
      if (parsed?.state?.theme === 'light' || parsed?.state?.theme === 'dark') {
        return parsed.state.theme;
      }
    }
  } catch {
    // Corrupt or unavailable storage: fall through to the OS preference.
  }
  return window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
}

export const useThemeStore = create<ThemeState>()(
  persist(
    (set) => ({
      theme: 'dark',
      setTheme: (theme) => set({ theme }),
      toggleTheme: () => set((state) => ({ theme: state.theme === 'dark' ? 'light' : 'dark' })),
    }),
    {
      name: 'revora-theme',
      skipHydration: true,
    }
  )
);

export { getInitialTheme };
