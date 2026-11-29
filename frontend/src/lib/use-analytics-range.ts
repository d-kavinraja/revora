'use client';

import { useCallback, useMemo, useState } from 'react';
import {
  DEFAULT_RANGE_DAYS,
  RANGE_PRESETS,
  defaultRange,
  inclusiveUtcDays,
  resolveCustomRange,
  resolvePresetRange,
  toDateInputValue,
  type ResolvedRange,
} from './analytics-range';

export interface AnalyticsRangeController {
  range: ResolvedRange;
  /** Preset in days, or null when a custom window is active. */
  activePreset: number | null;
  customOpen: boolean;
  from: string;
  to: string;
  error: string | null;
  days: number;
  presets: typeof RANGE_PRESETS;
  selectPreset: (days: number) => void;
  openCustom: () => void;
  closeCustom: () => void;
  setFrom: (value: string) => void;
  setTo: (value: string) => void;
  applyCustom: () => void;
  reset: () => void;
}

/**
 * Owns one resolved window. The range is frozen when a preset is chosen (the
 * `end` instant does not drift on every render), so React Query keys stay
 * stable and changing the range cannot re-use the previous window's data.
 */
export function useAnalyticsRange(): AnalyticsRangeController {
  const initial = useMemo(() => defaultRange(), []);
  const [range, setRange] = useState<ResolvedRange>(initial);
  const [activePreset, setActivePreset] = useState<number | null>(DEFAULT_RANGE_DAYS);
  const [customOpen, setCustomOpen] = useState(false);
  const [from, setFromState] = useState(() => toDateInputValue(initial.start));
  const [to, setToState] = useState(() => toDateInputValue(initial.end));
  const [error, setError] = useState<string | null>(null);

  const selectPreset = useCallback((days: number) => {
    const next = resolvePresetRange(days);
    setRange(next);
    setActivePreset(days);
    setCustomOpen(false);
    setError(null);
    setFromState(toDateInputValue(next.start));
    setToState(toDateInputValue(next.end));
  }, []);

  const openCustom = useCallback(() => {
    setCustomOpen(true);
    setError(null);
    setFromState(toDateInputValue(range.start));
    setToState(toDateInputValue(range.end));
  }, [range]);

  const closeCustom = useCallback(() => {
    setCustomOpen(false);
    setError(null);
  }, []);

  const setFrom = useCallback((value: string) => {
    setFromState(value);
    setError(null);
  }, []);

  const setTo = useCallback((value: string) => {
    setToState(value);
    setError(null);
  }, []);

  const applyCustom = useCallback(() => {
    const result = resolveCustomRange(from, to);
    if (!result.range) {
      setError(result.error);
      return;
    }
    setRange(result.range);
    setActivePreset(null);
    setCustomOpen(false);
    setError(null);
  }, [from, to]);

  const reset = useCallback(() => {
    selectPreset(DEFAULT_RANGE_DAYS);
  }, [selectPreset]);

  const days = inclusiveUtcDays(range.start, range.end) ?? 0;

  return {
    range,
    activePreset,
    customOpen,
    from,
    to,
    error,
    days,
    presets: RANGE_PRESETS,
    selectPreset,
    openCustom,
    closeCustom,
    setFrom,
    setTo,
    applyCustom,
    reset,
  };
}