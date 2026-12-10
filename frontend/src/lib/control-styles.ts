/**
 * One button hierarchy for the whole platform.
 *
 * Every control states its rank explicitly (primary → secondary → outline →
 * ghost → danger) and every state — default, hover, active, focus, disabled —
 * resolves from theme tokens, so light and dark cannot drift apart. Heights
 * follow the existing control scale: 32px (sm), 40px (md), 32px icon.
 */
export type ControlVariant = 'primary' | 'secondary' | 'outline' | 'ghost' | 'danger';
export type ControlSize = 'sm' | 'md' | 'icon' | 'icon-sm';

const BASE =
  'inline-flex items-center justify-center gap-1.5 rounded-lg border font-medium whitespace-nowrap ' +
  'transition-all duration-150 cursor-pointer select-none ' +
  'active:scale-[0.99] ' +
  'focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand/50 focus-visible:ring-offset-1 focus-visible:ring-offset-background ' +
  'disabled:pointer-events-none disabled:opacity-50';

const VARIANTS: Record<ControlVariant, string> = {
  // `--brand-solid` is tuned per theme so the white label clears 4.5:1 in
  // both; `--brand` stays the lighter accent for text and icons.
  primary:
    'border-brand-solid bg-brand-solid text-brand-foreground shadow-sm shadow-brand/25 hover:bg-brand-solid-hover hover:border-brand-solid-hover',
  secondary:
    'border-border bg-surface-2 text-foreground hover:border-border/70 hover:bg-surface-3',
  outline:
    'border-border bg-card text-foreground hover:border-brand/35 hover:bg-surface-2',
  ghost:
    'border-transparent bg-transparent text-muted-foreground hover:bg-surface-2 hover:text-foreground',
  danger:
    'border-error/30 bg-error/10 text-error hover:border-error/45 hover:bg-error/20',
};

const SIZES: Record<ControlSize, string> = {
  sm: 'h-8 px-2.5 text-xs',
  md: 'h-10 px-4 text-sm',
  icon: 'h-8 w-8 p-0',
  'icon-sm': 'h-7 w-7 p-0',
};

/** Compose the class list for a control. `extra` appends page-specific tuning. */
export function control(
  variant: ControlVariant = 'secondary',
  size: ControlSize = 'sm',
  extra?: string,
): string {
  return [BASE, VARIANTS[variant], SIZES[size], extra].filter(Boolean).join(' ');
}

/** Selected/toggled state for a segmented or toggle control. */
export function controlPressed(pressed: boolean): string {
  return pressed
    ? 'border-brand/40 bg-brand/8 dark:bg-brand/10 text-brand hover:bg-brand/8 dark:hover:bg-brand/15'
    : 'border-border bg-card text-muted-foreground hover:bg-surface-2 hover:text-foreground';
}
