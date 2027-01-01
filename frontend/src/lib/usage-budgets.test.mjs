import assert from 'node:assert/strict';
import test from 'node:test';
import { budgetBalance, submitBudget } from './usage-budgets.ts';

function client() {
  const calls = [];
  return {
    calls,
    createBudget: async (data) => calls.push(['create', data]),
    updateBudget: async (id, data) => calls.push(['update', id, data]),
    deleteBudget: async (id) => calls.push(['delete', id]),
  };
}

test('creation trims exact scopes and omits empty ones', async () => {
  const api = client();
  await submitBudget(api, { kind: 'create', period: 'monthly', limit: '2.50', provider: ' abc ', feature: ' ', apiKeyId: '' });
  await submitBudget(api, { kind: 'create', period: 'daily', limit: '0.001', provider: '', feature: ' review ', apiKeyId: 'k1' });
  await submitBudget(api, { kind: 'create', period: 'monthly', limit: '5', provider: '', feature: '' });
  assert.deepEqual(api.calls, [
    ['create', { budget_type: 'monthly', limit_usd: 2.5, provider: 'abc' }],
    ['create', { budget_type: 'daily', limit_usd: 0.001, feature: 'review', api_key_id: 'k1' }],
    ['create', { budget_type: 'monthly', limit_usd: 5 }],
  ]);
});

test('invalid amounts never reach the API', async () => {
  const api = client();
  for (const limit of ['', '0', '-1', 'NaN', '1e999']) {
    await assert.rejects(submitBudget(api, { kind: 'edit', id: 'a', limit }), /positive/);
  }
  assert.deepEqual(api.calls, []);
});

test('edits only send the changed field and deletion targets the selected row', async () => {
  const api = client();
  await submitBudget(api, { kind: 'edit', id: 'a', limit: '30' });
  await submitBudget(api, { kind: 'toggle', id: 'b', active: false });
  await submitBudget(api, { kind: 'delete', id: 'c' });
  assert.deepEqual(api.calls, [['update', 'a', { limit_usd: 30 }], ['update', 'b', { is_active: false }], ['delete', 'c']]);
  api.deleteBudget = async () => { throw new Error('not found'); };
  await assert.rejects(submitBudget(api, { kind: 'delete', id: 'c' }), /not found/);
});

test('overspend stays visible and the progress bar stops at the limit', () => {
  assert.deepEqual(budgetBalance(10, 4), { amount: 6, over: false, percent: 40 });
  assert.deepEqual(budgetBalance(10, 10), { amount: 0, over: false, percent: 100 });
  assert.deepEqual(budgetBalance(10, 12), { amount: 2, over: true, percent: 100 });
});
