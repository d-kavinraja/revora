import type { api } from './api.ts';

export type BudgetAction =
  | { kind: 'create'; period: 'daily' | 'monthly'; limit: string; provider: string; feature: string; apiKeyId?: string }
  | { kind: 'edit'; id: string; limit: string }
  | { kind: 'toggle'; id: string; active: boolean }
  | { kind: 'delete'; id: string };

export async function submitBudget(
  client: Pick<typeof api, 'createBudget' | 'updateBudget' | 'deleteBudget'>,
  action: BudgetAction,
) {
  if (action.kind === 'delete') return client.deleteBudget(action.id);
  if (action.kind === 'toggle') return client.updateBudget(action.id, { is_active: action.active });

  const limit = Number(action.limit);
  if (!Number.isFinite(limit) || limit <= 0) throw new Error('Enter a positive USD limit.');
  if (action.kind === 'edit') return client.updateBudget(action.id, { limit_usd: limit });

  const provider = action.provider.trim();
  const feature = action.feature.trim();
  return client.createBudget({
    budget_type: action.period,
    limit_usd: limit,
    ...(provider && { provider }),
    ...(feature && { feature }),
    ...(action.apiKeyId && { api_key_id: action.apiKeyId }),
  });
}

export function budgetBalance(limit: number, spent: number) {
  return {
    amount: Math.abs(limit - spent),
    over: spent > limit,
    percent: Math.min(100, (spent / limit) * 100),
  };
}
