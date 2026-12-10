'use client';

import { useThemeStore } from '@/store/useThemeStore';
import { SunIcon, MoonIcon } from 'lucide-react';
import { motion, AnimatePresence } from 'motion/react';

export function ThemeToggle({
  className,
  theme: themeProp,
  onToggle: onToggleProp,
}: {
  className?: string;
  theme?: 'light' | 'dark';
  onToggle?: () => void;
}) {
  const store = useThemeStore();
  const theme = themeProp ?? store.theme;
  const toggleTheme = onToggleProp ?? store.toggleTheme;

  return (
    <button
      onClick={toggleTheme}
      className={`relative inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-lg text-muted-foreground transition-colors duration-150 hover:bg-muted hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand/50 focus-visible:ring-offset-2 focus-visible:ring-offset-background cursor-pointer before:absolute before:-inset-1.5 before:content-[''] ${className ?? ''}`}
      aria-label={`Switch to ${theme === 'dark' ? 'light' : 'dark'} mode`}
    >
      <AnimatePresence mode="wait" initial={false}>
        {theme === 'dark' ? (
          <motion.span
            key="sun"
            initial={{ rotate: -90, scale: 0 }}
            animate={{ rotate: 0, scale: 1 }}
            exit={{ rotate: 90, scale: 0 }}
            transition={{ duration: 0.18, ease: 'easeOut' }}
            className="block"
          >
            <SunIcon size={16} className="text-amber-600 dark:text-amber-400" />
          </motion.span>
        ) : (
          <motion.span
            key="moon"
            initial={{ rotate: 90, scale: 0 }}
            animate={{ rotate: 0, scale: 1 }}
            exit={{ rotate: -90, scale: 0 }}
            transition={{ duration: 0.18, ease: 'easeOut' }}
            className="block"
          >
            <MoonIcon size={16} className="text-slate-600" />
          </motion.span>
        )}
      </AnimatePresence>
    </button>
  );
}

