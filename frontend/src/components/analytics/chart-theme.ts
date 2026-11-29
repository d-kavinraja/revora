'use client';

import { useEffect, useState } from 'react';
import { useThemeStore } from '@/store/useThemeStore';

/**
 * Concrete chart colors resolved from the active theme tokens.
 *
 * Recharts writes SVG attributes, where CSS custom properties are not
 * resolved, so the values are read from the document once per theme instead.
 * The fallback palette is only used before the first effect (server render
 * and the first client paint), keeping hydration deterministic.
 */
export interface ChartPalette {
  brand: string;
  success: string;
  warning: string;
  error: string;
  info: string;
  chart1: string;
  chart2: string;
  chart3: string;
  chart4: string;
  chart5: string;
  grid: string;
  axis: string;
  surface: string;
  text: string;
  muted: string;
  tooltipBg: string;
  tooltipBorder: string;
}

const FALLBACK: ChartPalette = {
  brand: '#8b5cf6',
  success: '#22c55e',
  warning: '#f59e0b',
  error: '#ef4444',
  info: '#3b82f6',
  chart1: '#8b5cf6',
  chart2: '#22c55e',
  chart3: '#f59e0b',
  chart4: '#ef4444',
  chart5: '#3b82f6',
  grid: '#334155',
  axis: '#94a3b8',
  surface: '#1e293b',
  text: '#f8fafc',
  muted: '#94a3b8',
  tooltipBg: '#0f172a',
  tooltipBorder: '#334155',
};

function read(styles: CSSStyleDeclaration, name: string, fallback: string): string {
  return styles.getPropertyValue(name).trim() || fallback;
}

export function useChartPalette(): ChartPalette {
  const theme = useThemeStore((state) => state.theme);
  const [palette, setPalette] = useState<ChartPalette>(FALLBACK);

  useEffect(() => {
    const styles = getComputedStyle(document.documentElement);
    // Intentional external-system read: CSS custom properties only exist in
    // the DOM, and the fallback keeps the server render deterministic.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setPalette({
      brand: read(styles, '--brand', FALLBACK.brand),
      success: read(styles, '--success', FALLBACK.success),
      warning: read(styles, '--warning', FALLBACK.warning),
      error: read(styles, '--error', FALLBACK.error),
      info: read(styles, '--info', FALLBACK.info),
      chart1: read(styles, '--chart-1', FALLBACK.chart1),
      chart2: read(styles, '--chart-2', FALLBACK.chart2),
      chart3: read(styles, '--chart-3', FALLBACK.chart3),
      chart4: read(styles, '--chart-4', FALLBACK.chart4),
      chart5: read(styles, '--chart-5', FALLBACK.chart5),
      grid: read(styles, '--border', FALLBACK.grid),
      axis: read(styles, '--muted-foreground', FALLBACK.axis),
      surface: read(styles, '--surface-2', FALLBACK.surface),
      text: read(styles, '--foreground', FALLBACK.text),
      muted: read(styles, '--muted-foreground', FALLBACK.muted),
      tooltipBg: read(styles, '--surface-1', FALLBACK.tooltipBg),
      tooltipBorder: read(styles, '--border', FALLBACK.tooltipBorder),
    });
  }, [theme]);

  return palette;
}