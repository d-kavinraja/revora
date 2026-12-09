/**
 * Marks a page whose numbers come from the local workspace store rather than
 * the cloud platform database. The dot is the "recording locally" light: it
 * exists so nobody mistakes local telemetry for cloud-wide analytics.
 */
export function LocalTelemetryBadge() {
  return (
    <span
      data-local-telemetry-badge
      className="inline-flex items-center gap-1.5 rounded-lg border border-border bg-surface-2 px-2.5 py-1.5 text-[11px] font-semibold uppercase tracking-wide text-muted-foreground"
    >
      <span aria-hidden="true" className="h-1.5 w-1.5 rounded-full bg-emerald-500" />
      Local workspace telemetry
    </span>
  );
}
