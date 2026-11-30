import assert from 'node:assert/strict';
import test from 'node:test';

import { cloudReasonText, surfaceLabel, surfaceStates } from './cloud-status.ts';

function model(overrides) {
  return {
    key: 'kllm-cloud:qwen3.8-27b',
    model_id: 'qwen3.8-27b',
    display_name: 'Qwen 3.8 27B',
    description: null,
    category: 'chat',
    context_window: 32768,
    vision: false,
    tags: [],
    chat_enabled: false,
    review_enabled: false,
    chat_ready: false,
    review_ready: false,
    chat_reason_code: 'chat_not_enabled',
    review_reason_code: 'review_not_enabled',
    ready: false,
    reason_code: 'chat_not_enabled',
    ...overrides,
  };
}

test('chat only: Chat is ready, Reviews stay off', () => {
  const [chat, review] = surfaceStates(
    model({
      chat_enabled: true,
      chat_ready: true,
      chat_reason_code: 'ready',
      ready: true,
      reason_code: 'ready',
    }),
  );
  assert.equal(chat.enabled, true);
  assert.equal(chat.ready, true);
  assert.equal(chat.reasonText, 'Ready');
  assert.equal(chat.tone, 'success');
  assert.equal(review.enabled, false);
  assert.equal(review.ready, false);
  assert.equal(review.reasonCode, 'review_not_enabled');
  assert.equal(review.tone, 'muted');
  assert.equal(surfaceLabel(review), 'Reviews: off');
});

test('review only: Reviews are ready, Chat is never inferred from it', () => {
  const [chat, review] = surfaceStates(
    model({
      review_enabled: true,
      review_ready: true,
      review_reason_code: 'ready',
      chat_reason_code: 'chat_not_enabled',
    }),
  );
  assert.equal(chat.enabled, false);
  assert.equal(chat.ready, false);
  assert.equal(chat.reasonCode, 'chat_not_enabled');
  assert.equal(review.enabled, true);
  assert.equal(review.ready, true);
  assert.equal(surfaceLabel(review), 'Reviews: Ready');
});

test('both surfaces enabled and ready', () => {
  const [chat, review] = surfaceStates(
    model({
      chat_enabled: true,
      review_enabled: true,
      chat_ready: true,
      review_ready: true,
      chat_reason_code: 'ready',
      review_reason_code: 'ready',
    }),
  );
  assert.deepEqual(
    [chat.ready, review.ready, chat.tone, review.tone],
    [true, true, 'success', 'success'],
  );
});

test('neither surface enabled', () => {
  const states = surfaceStates(model({}));
  assert.deepEqual(
    states.map((item) => [item.surface, item.enabled, item.ready, item.tone]),
    [
      ['chat', false, false, 'muted'],
      ['review', false, false, 'muted'],
    ],
  );
  assert.equal(states[0].reasonText, 'Chat is not enabled for this model');
  assert.equal(states[1].reasonText, 'Reviews are not enabled for this model');
});

test('enabled but temporarily unavailable keeps the backend reason', () => {
  const [chat] = surfaceStates(
    model({
      chat_enabled: true,
      chat_ready: false,
      chat_reason_code: 'kllm_cloud_unreachable',
    }),
  );
  assert.equal(chat.ready, false);
  assert.equal(chat.tone, 'warning');
  assert.equal(chat.reasonText, 'kLLM Cloud is unreachable');
  assert.equal(surfaceLabel(chat), 'Chat: kLLM Cloud is unreachable');
});

test('legacy payload without per-surface fields: Chat uses the documented alias, Reviews do not', () => {
  const [chat, review] = surfaceStates({
    key: 'kllm-cloud:qwen3.8-27b',
    model_id: 'qwen3.8-27b',
    display_name: 'Qwen 3.8 27B',
    category: 'chat',
    chat_enabled: true,
    review_enabled: true,
    ready: true,
    reason_code: 'ready',
  });
  assert.equal(chat.ready, true);
  assert.equal(chat.tone, 'success');
  assert.equal(review.ready, false);
  assert.equal(review.reasonCode, 'unknown');
});

test('unknown reason codes never fabricate a specific cause', () => {
  assert.equal(cloudReasonText('some_new_code'), 'Unavailable');
  assert.equal(cloudReasonText(undefined), 'Unavailable');
  assert.equal(cloudReasonText('ready'), 'Ready');
});

// ─── F-08/F-14: the rendered surfaces use the shared helpers ────────────────

import { readFileSync } from 'node:fs';

const read = (relativePath) =>
  readFileSync(new URL(relativePath, import.meta.url), 'utf8');

test('settings status page renders one independent pill per surface', () => {
  const page = read('../app/(dashboard)/settings/kllm-cloud/page.tsx');
  assert.match(page, /surfaceStates\(model\)/);
  assert.match(page, /surfaceLabel\(item\)/);
  assert.match(page, /states\.map/);
  // There is no fallback that copies Chat readiness onto Reviews.
  assert.doesNotMatch(page, /review_ready\s*\?\?\s*chat_ready/);
  assert.doesNotMatch(page, /review_ready\s*=\s*.*chat_ready/);
});

test('admin revoke requires confirmation before mutating approval', () => {
  const page = read('../app/admin/(console)/kllm-cloud/page.tsx');
  assert.match(page, /<ConfirmDialog/);
  assert.match(page, /setRevokeTarget\(model\)/);
  assert.match(page, /Revoke approval/);
  assert.match(page, /patch: \{ approved: false \}/);
  // The revoke mutation only runs from the dialog confirm handler.
  assert.match(page, /onConfirm=\{\(\) => \{/);
  const approveBody = page.match(/const approve = \([^)]*\) => \{([\s\S]*?)\n  \};/);
  assert.ok(approveBody, 'approve handler must exist');
  assert.doesNotMatch(approveBody[1], /approved: false/);
});
