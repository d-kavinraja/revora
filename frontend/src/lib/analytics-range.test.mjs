import assert from 'node:assert/strict';
import test from 'node:test';

import {
  MAX_RANGE_DAYS,
  analyticsParams,
  buildAnalyticsQuery,
  defaultRange,
  inclusiveUtcDays,
  parseDateOnly,
  rangeKey,
  resolveCustomRange,
  resolvePresetRange,
  toDateInputValue,
} from './analytics-range.ts';

const NOW = new Date('2026-03-15T10:30:00.000Z');

test('the default window is 30 inclusive UTC calendar days ending now', () => {
  const range = defaultRange(NOW);
  assert.equal(range.start, '2026-02-14T00:00:00.000Z');
  assert.equal(range.end, NOW.toISOString());
  assert.equal(inclusiveUtcDays(range.start, range.end), 30);
});

test('presets start at UTC midnight so the first day is whole', () => {
  assert.equal(resolvePresetRange(7, NOW).start, '2026-03-09T00:00:00.000Z');
  assert.equal(inclusiveUtcDays(resolvePresetRange(7, NOW).start, NOW.toISOString()), 7);
});

test('preset day counts are clamped to the documented maximum', () => {
  const range = resolvePresetRange(10_000, NOW);
  assert.equal(inclusiveUtcDays(range.start, range.end), MAX_RANGE_DAYS);
});

test('date-only parsing rejects impossible and malformed dates', () => {
  assert.equal(parseDateOnly('2026-02-30'), null);
  assert.equal(parseDateOnly('2026-13-01'), null);
  assert.equal(parseDateOnly('2026-2-3'), null);
  assert.equal(parseDateOnly('not-a-date'), null);
  assert.equal(parseDateOnly('2024-02-29')?.toISOString(), '2024-02-29T00:00:00.000Z');
});

test('custom ranges include the whole final UTC day', () => {
  const result = resolveCustomRange('2026-03-01', '2026-03-15');
  assert.equal(result.error, null);
  assert.equal(result.range?.start, '2026-03-01T00:00:00.000Z');
  assert.equal(result.range?.end, '2026-03-15T23:59:59.999Z');
  assert.equal(inclusiveUtcDays(result.range.start, result.range.end), 15);
});

test('a single-day custom range is one day, not zero', () => {
  const result = resolveCustomRange('2026-03-15', '2026-03-15');
  assert.deepEqual(result.range, {
    start: '2026-03-15T00:00:00.000Z',
    end: '2026-03-15T23:59:59.999Z',
  });
});

test('custom range validation is explicit about every rejection', () => {
  assert.equal(
    resolveCustomRange('', '').error,
    'Choose both a start date and an end date.',
  );
  assert.equal(
    resolveCustomRange('2026-03-01', '').error,
    'Choose both a start date and an end date.',
  );
  assert.equal(
    resolveCustomRange('2026-02-30', '2026-03-01').error,
    'Enter both dates as YYYY-MM-DD.',
  );
  assert.equal(
    resolveCustomRange('2026-03-15', '2026-03-01').error,
    'The start date must be on or before the end date.',
  );
});

test('365 days is allowed and 366 is refused before it reaches the API', () => {
  assert.equal(resolveCustomRange('2025-01-01', '2025-12-31').error, null);
  assert.equal(
    resolveCustomRange('2025-01-01', '2026-01-01').error,
    'Choose a window of 365 days or fewer (this one is 366).',
  );
});

test('query parameters drop empty filters and rename repository_id', () => {
  const params = analyticsParams({
    start: '2026-03-01T00:00:00.000Z',
    end: '2026-03-15T23:59:59.999Z',
    provider: '   ',
    model: 'gpt-4o',
    surface: '',
    repositoryId: '  repo-1  ',
    limit: 20,
    offset: 0,
  });
  assert.deepEqual(params, {
    start: '2026-03-01T00:00:00.000Z',
    end: '2026-03-15T23:59:59.999Z',
    model: 'gpt-4o',
    repository_id: 'repo-1',
    limit: 20,
    offset: 0,
  });
});

test('query strings are encoded rather than concatenated raw', () => {
  const query = buildAnalyticsQuery({ provider: 'open ai&co', model: 'a/b' });
  assert.equal(query, 'provider=open%20ai%26co&model=a%2Fb');
});

test('range identity is stable and distinguishes windows', () => {
  const range = { start: '2026-03-01T00:00:00.000Z', end: '2026-03-15T23:59:59.999Z' };
  assert.equal(rangeKey(range), rangeKey({ ...range }));
  assert.equal(rangeKey(range), range.start + '/' + range.end);
  assert.notEqual(rangeKey(range), rangeKey({ ...range, end: '2026-03-16T23:59:59.999Z' }));
});

test('date inputs receive the UTC calendar date, not the local one', () => {
  assert.equal(toDateInputValue('2026-03-01T00:00:00.000Z'), '2026-03-01');
  assert.equal(toDateInputValue('2026-03-01T23:59:59.999Z'), '2026-03-01');
  assert.equal(toDateInputValue('not-a-date'), '');
});
