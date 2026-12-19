'use client';

import { useEffect, useState } from 'react';
import { DotGrid } from '@/components/ui/DotGrid';

const FALLBACK = {
  base: 'rgba(15, 23, 42, 0.06)',
  active: 'rgba(99, 102, 241, 0.45)',
};

/**
 * The app's ambient dot grid as a fixed page background.
 *
 * Same canvas and tuning as the dashboard layout, for pages that sit outside
 * it (public and first-run surfaces). The colours come from the
 * --app-dot-base / --app-dot-active tokens and are re-read whenever the theme
 * class on <html> changes, so the pattern follows the regular theme, the admin
 * theme and the light/dark pair without knowing which store drives them.
 */
export function DotBackground() {
  const [colors, setColors] = useState(FALLBACK);

  useEffect(() => {
    const read = () => {
      const styles = getComputedStyle(document.documentElement);
      setColors({
        base: styles.getPropertyValue('--app-dot-base').trim() || FALLBACK.base,
        active: styles.getPropertyValue('--app-dot-active').trim() || FALLBACK.active,
      });
    };
    read();
    const observer = new MutationObserver(read);
    observer.observe(document.documentElement, {
      attributes: true,
      attributeFilter: ['class'],
    });
    return () => observer.disconnect();
  }, []);

  return (
    <div
      aria-hidden="true"
      className="pointer-events-none fixed inset-0 z-0"
    >
      <DotGrid
        dotSize={8}
        gap={24}
        baseColor={colors.base}
        activeColor={colors.active}
        proximity={120}
        shockRadius={200}
        shockStrength={5}
        resistance={750}
        returnDuration={1.5}
        style={{}}
      />
    </div>
  );
}
