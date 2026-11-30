import assert from 'node:assert/strict';
import test from 'node:test';

import {
  formatCompact,
  formatDay,
  formatInteger,
  formatLatency,
  formatMetricValue,
  formatPercent,
  formatRangeLong,
  formatUsd,
  pluralCount,
  shareOf,
} from './analytics-format.ts';

test('unknown numbers render as an em dash, never as zero', () => {
  for (const value of [null, undefined, Number.NaN, Number.POSITIVE_INFINITY]) {
    assert.equal(formatInteger(value), '—');
    assert.equal(formatPercent(value), '—');
    assert.equal(formatUsd(value), '—');
    assert.equal(formatLatency(value), '—');
    assert.equal(formatCompact(value), '—');
  }
});

test('genuine zeros stay visible', () => {
  assert.equal(formatInteger(0), '0');
  assert.equal(formatPercent(0), '0.0%');
  assert.equal(formatUsd(0), '$0.00');
  assert.equal(formatLatency(0), '0 ms');
  assert.equal(formatCompact(0), '0');
});

test('small recorded costs keep enough decimals to stay non-zero', () => {
  assert.equal(formatUsd(0.004), '$0.004');
  assert.equal(formatUsd(0.42), '$0.42');
  assert.equal(formatUsd(12.3456), '$12.35');
});

test('percentages are ratios and keep their requested precision', () => {
  assert.equal(formatPercent(0.1234), '12.3%');
  assert.equal(formatPercent(0.1234, 2), '12.34%');
  assert.equal(formatPercent(1), '100.0%');
});

test('latency switches units without losing magnitude', () => {
  assert.equal(formatLatency(999), '999 ms');
  assert.equal(formatLatency(1500), '1.50 s');
});

test('shares are null when there is no denominator', () => {
  assert.equal(shareOf(1, 0), null);
  assert.equal(shareOf(1, Number.NaN), null);
  assert.equal(shareOf(0, 5), 0);
  assert.equal(shareOf(5, 5), 1);
});

test('day labels are formatted in UTC', () => {
  assert.equal(formatDay('2026-03-15'), 'Mar 15');
  assert.equal(formatDay(null), '—');
  assert.equal(
    formatRangeLong('2026-03-01T00:00:00.000Z', '2026-03-15T23:59:59.999Z'),
    'Mar 1, 2026 – Mar 15, 2026',
  );
  assert.equal(
    formatRangeLong('2026-03-15T00:00:00.000Z', '2026-03-15T23:59:59.999Z'),
    'Mar 15, 2026',
  );
});

test('plural counts agree with the number', () => {
  assert.equal(pluralCount(1, 'review'), '1 review');
  assert.equal(pluralCount(2, 'finding'), '2 findings');
  assert.equal(pluralCount(1, 'repository', 'repositories'), '1 repository');
  assert.equal(pluralCount(3, 'repository', 'repositories'), '3 repositories');
});

test('insight metric values follow their declared unit', () => {
  assert.equal(formatMetricValue(0.5, 'ratio'), '50.0%');
  assert.equal(formatMetricValue(0.0004, 'usd'), '$0.0004');
  assert.equal(formatMetricValue(1500, 'ms'), '1.50 s');
  assert.equal(formatMetricValue(1200, 'count'), '1,200');
  assert.equal(formatMetricValue(null, 'ratio'), '—');
  assert.equal(formatMetricValue('already a sentence', 'text'), 'already a sentence');
});
