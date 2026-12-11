'use client';

import { useSyncExternalStore } from 'react';

const subscribe = () => () => {};

function getSnapshot(): string {
  if (typeof navigator === 'undefined') return 'Ctrl K';
  return /Mac|iPhone|iPad|iPod/i.test(navigator.userAgent) ? '⌘K' : 'Ctrl K';
}

function getServerSnapshot(): string {
  // Deterministic HTML: the platform label upgrades after hydration through
  // useSyncExternalStore, so there is no mismatch to warn about.
  return 'Ctrl K';
}

/** Platform-aware shortcut badge: ⌘K on Apple platforms, Ctrl K elsewhere. */
export function ModKbd({ className }: { className?: string }) {
  const label = useSyncExternalStore(subscribe, getSnapshot, getServerSnapshot);
  return <kbd className={className}>{label}</kbd>;
}
