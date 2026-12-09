import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import assert from 'node:assert/strict';

import {
  nextEventCursor,
  nextRetryDelay,
  shouldAcceptEvent,
  shouldReconnect,
  MAX_RETRY_DELAY_MS,
} from './sse-stream.ts';

const read = (path) => readFileSync(new URL(path, import.meta.url), 'utf8');

test('replayed events are accepted only once', () => {
  assert.equal(shouldAcceptEvent(7, 6), true);
  assert.equal(shouldAcceptEvent(6, 6), false);
  assert.equal(shouldAcceptEvent(5, 6), false);
  assert.equal(shouldAcceptEvent(undefined, 6), true);
  assert.equal(shouldAcceptEvent('8', 6), true);
});

test('the resume cursor only moves forward', () => {
  assert.equal(nextEventCursor(9, 6), 9);
  assert.equal(nextEventCursor(4, 6), 6);
  assert.equal(nextEventCursor(undefined, 6), 6);
});

test('reconnect backoff doubles and is capped', () => {
  assert.equal(nextRetryDelay(2000), 4000);
  assert.equal(nextRetryDelay(4000), 8000);
  assert.equal(nextRetryDelay(8000), MAX_RETRY_DELAY_MS);
  assert.equal(nextRetryDelay(MAX_RETRY_DELAY_MS), MAX_RETRY_DELAY_MS);
  assert.equal(nextRetryDelay(0), 4000);
});

test('terminal events and aborts stop reconnecting', () => {
  assert.equal(shouldReconnect(true, false), false);
  assert.equal(shouldReconnect(false, true), false);
  assert.equal(shouldReconnect(false, false), true);
});

test('the hook wires resume, de-duplication and terminal handling', () => {
  const events = read('./events.ts');
  assert.match(events, /Last-Event-ID/);
  assert.match(events, /shouldAcceptEvent\(/);
  assert.match(events, /nextEventCursor\(/);
  assert.match(events, /nextRetryDelay\(/);
  assert.match(events, /isTerminalRef\.current/);
  assert.match(events, /shouldReconnect\(/);
});

test('the hook aborts its connection on unmount', () => {
  const events = read('./events.ts');
  assert.match(events, /controller\.abort\(\)/);
  assert.match(events, /void reader\.cancel\(\)/);
});
