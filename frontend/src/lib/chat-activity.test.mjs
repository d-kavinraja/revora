import assert from 'node:assert/strict';
import test from 'node:test';
import { readFileSync } from 'node:fs';

import {
  activityLabelFor,
  elapsedActivitySeconds,
  mergeBackendStatus,
  SLOW_REQUEST_THRESHOLD_SECONDS,
} from './chat-activity.ts';

const infraPattern = /cloud|kllm|gcp|relay|endpoint|provider|backend|\bapi\b|inference/i;

test('submitted requests get a natural initial status', () => {
  assert.equal(activityLabelFor({ phase: 'preparing' }), 'Thinking…');
  assert.equal(activityLabelFor({ phase: 'thinking', elapsedSeconds: 1 }), 'Thinking…');
});

test('only supported neutral backend activity is described', () => {
  assert.equal(activityLabelFor({ status: 'waking' }), 'Warming up the model…');
  assert.equal(activityLabelFor({ status: 'queued' }), 'Preparing your response…');
  assert.equal(activityLabelFor({ hasPrefillProgress: true }), 'Reviewing context…');
  assert.equal(activityLabelFor({ phase: 'generating' }), 'Generating response…');
  for (const label of ['Searching…', 'Indexing…', 'Reading documents…', 'Analyzing…']) {
    assert.notEqual(activityLabelFor({ status: 'thinking' }), label);
    assert.notEqual(activityLabelFor({ phase: 'preparing' }), label);
  }
});

test('periodic first-token heartbeats do not downgrade queued or warm-up states', () => {
  assert.equal(mergeBackendStatus('waking', 'thinking', 'waiting_for_first_token'), 'waking');
  assert.equal(mergeBackendStatus('queued', 'thinking', 'waiting_for_first_token'), 'queued');
  assert.equal(mergeBackendStatus('thinking', 'waking'), 'waking');
  assert.equal(mergeBackendStatus('waking', 'queued'), 'queued');
  // A real reasoning-presence event is distinct from the periodic wait frame.
  assert.equal(mergeBackendStatus('waking', 'thinking'), 'thinking');
});

test('validated prefill supersedes queue/warm-up; content replaces generation status', () => {
  assert.equal(activityLabelFor({ status: 'waking', hasPrefillProgress: true }), 'Reviewing context…');
  assert.equal(activityLabelFor({ phase: 'generating', hasContent: true }), null);
  assert.equal(activityLabelFor({ status: 'thinking', hasContent: true }), null);
});

test('slow active requests receive a truthful, provider-neutral label', () => {
  assert.equal(
    activityLabelFor({ phase: 'thinking', elapsedSeconds: SLOW_REQUEST_THRESHOLD_SECONDS }),
    'Still working on your response…',
  );
  assert.equal(activityLabelFor({ phase: 'thinking', elapsedSeconds: 29 }), 'Thinking…');
  assert.equal(activityLabelFor({ elapsedSeconds: 31 }), 'Still working on your response…');
});

test('terminal and content states always clear stale activity', () => {
  for (const phase of ['complete', 'stopped', 'error', 'truncated']) {
    assert.equal(activityLabelFor({ phase, elapsedSeconds: 90 }), null);
  }
  assert.equal(activityLabelFor({ phase: 'generating', elapsedSeconds: 90, hasContent: true }), null);
});

test('keepalive frames do not reset elapsed time measured from submission', () => {
  const activity = {
    assistantMessageId: 'a1',
    startedAt: 10_000,
    status: null,
    hasPrefillProgress: false,
    hasContent: false,
  };
  assert.equal(elapsedActivitySeconds(activity, 41_500), 31);
  assert.equal(activityLabelFor({ phase: 'thinking', elapsedSeconds: 31 }), 'Still working on your response…');
});

test('both chat modes use the shared activity mapper and compact indicator', () => {
  const temporaryShell = readFileSync(new URL('../app/(dashboard)/chat/_components/chat-shell.tsx', import.meta.url), 'utf8');
  const persistentShell = readFileSync(new URL('../app/(dashboard)/chat/_components/persistent-chat-shell.tsx', import.meta.url), 'utf8');
  const messageList = readFileSync(new URL('../app/(dashboard)/chat/_components/chat-message-list.tsx', import.meta.url), 'utf8');
  const indicator = readFileSync(new URL('../components/chat/chat-activity-indicator.tsx', import.meta.url), 'utf8');
  for (const shell of [temporaryShell, persistentShell]) {
    assert.match(shell, /activityLabelFor\(/);
    assert.match(shell, /activityLabel=\{activityLabel\}/);
    assert.doesNotMatch(shell, /Waiting for kLLM Cloud response/);
  }
  assert.match(messageList, /ChatActivityIndicator label=\{activityLabel\}/);
  assert.match(indicator, /role="status"/);
  assert.match(indicator, /aria-live="polite"/);
});

test('provider-specific infrastructure is never returned as user-facing copy', () => {
  const labels = [
    activityLabelFor({ phase: 'preparing' }),
    activityLabelFor({ status: 'thinking' }),
    activityLabelFor({ status: 'waking' }),
    activityLabelFor({ status: 'queued' }),
    activityLabelFor({ hasPrefillProgress: true }),
    activityLabelFor({ phase: 'thinking', elapsedSeconds: 90 }),
  ].filter(Boolean);
  assert.ok(labels.length > 0);
  for (const label of labels) assert.doesNotMatch(label, infraPattern);
});
