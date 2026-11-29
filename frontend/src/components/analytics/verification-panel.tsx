'use client';

import { Panel } from '@/components/shared/panel';
import { formatInteger, formatPercent } from '@/lib/analytics-format';
import type { VerificationSummary } from '@/lib/analytics-api';

function Readout({ label, value, sub }: { label: string; value: string; sub?: string }) {
  return (
    <div className="min-w-0">
      <p className="admin-label">{label}</p>
      <p className="admin-readout mt-1 text-lg font-semibold text-foreground">{value}</p>
      {sub && <p className="mt-0.5 text-[11px] leading-relaxed text-muted-foreground">{sub}</p>}
    </div>
  );
}

/**
 * Verification is reported from each review's latest result, so incomplete
 * coverage is shown as incomplete: an unmeasured review is never counted as
 * verified, and a null confidence is never rendered as 0%.
 */
export function VerificationPanel({ verification }: { verification: VerificationSummary }) {
  const { reviews_measured, reviews_in_range, coverage, avg_confidence } = verification;
  const localCoverage =
    reviews_in_range > 0 ? reviews_measured / reviews_in_range : null;

  return (
    <Panel className="p-4 sm:p-5">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 className="text-sm font-semibold text-foreground">Verification</h2>
        <span className="text-[11px] text-muted-foreground">latest result per review</span>
      </div>
      <p className="mt-0.5 text-xs leading-relaxed text-muted-foreground">
        How many reviews were checked, and what the verifier concluded about their findings.
      </p>

      <div className="mt-4">
        <div className="flex items-baseline justify-between gap-3">
          <span className="admin-label">Review coverage</span>
          <span className="admin-figure text-sm font-medium text-foreground">
            {formatInteger(reviews_measured)} / {formatInteger(reviews_in_range)}
          </span>
        </div>
        <div className="mt-1.5 h-2 overflow-hidden rounded-full bg-muted">
          <div
            className="h-full rounded-full bg-brand"
            style={{ width: ((coverage ?? localCoverage ?? 0) * 100) + '%' }}
          />
        </div>
        <p className="mt-1.5 text-xs text-muted-foreground">
          {coverage === null
            ? 'Not measured: no reviews in this window carry a verification result.'
            : formatPercent(coverage) + ' of reviews in this window have a verification result.'}
        </p>
      </div>

      <div className="mt-4 grid grid-cols-2 gap-x-6 gap-y-4 border-t border-border pt-4 sm:grid-cols-3">
        <Readout
          label="Verified findings"
          value={formatInteger(verification.verified_findings)}
          sub={'of ' + formatInteger(verification.total_findings) + ' findings on measured reviews'}
        />
        <Readout label="Rejected findings" value={formatInteger(verification.rejected_findings)} />
        <Readout
          label="Hallucinations detected"
          value={formatInteger(verification.hallucinations_detected)}
        />
        <Readout
          label="False positives filtered"
          value={formatInteger(verification.false_positives_filtered)}
        />
        <Readout
          label="Average confidence"
          value={avg_confidence === null ? '—' : formatPercent(avg_confidence)}
          sub={avg_confidence === null ? 'Not measured' : undefined}
        />
        <Readout
          label="Reviews measured"
          value={formatInteger(reviews_measured)}
          sub={'of ' + formatInteger(reviews_in_range) + ' reviews in the window'}
        />
      </div>

      <p className="mt-4 text-[11px] leading-relaxed text-muted-foreground">
        Reviews without a verification result are not counted as verified. Verification figures cover
        findings on measured reviews only, not every finding in the window.
      </p>
    </Panel>
  );
}
