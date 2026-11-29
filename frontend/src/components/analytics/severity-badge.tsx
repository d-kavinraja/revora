import { type ReactNode } from 'react';

const TONES: Record<string, string> = {
  critical: 'border-error/40 bg-error/10 text-error',
  high: 'border-error/30 bg-error/5 text-error',
  warning: 'border-warning/40 bg-warning/10 text-warning',
  medium: 'border-warning/30 bg-warning/5 text-warning',
  low: 'border-border bg-surface-2 text-muted-foreground',
  info: 'border-info/40 bg-info/10 text-info',
  other: 'border-border bg-surface-2 text-muted-foreground',
};

export function SeverityBadge({ severity }: { severity: string | null }): ReactNode {
  const key = (severity ?? 'other').toLowerCase();
  const tone = TONES[key] ?? TONES.other;
  const label = key.charAt(0).toUpperCase() + key.slice(1);
  return (
    <span
      className={
        'inline-flex items-center rounded border px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide ' +
        tone
      }
    >
      {label}
    </span>
  );
}

export function toneForSeverity(severity: string | null): string {
  const key = (severity ?? 'other').toLowerCase();
  return TONES[key] ?? TONES.other;
}
