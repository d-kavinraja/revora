'use client';

import { useState, type FormEvent } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { AdminLoading, QueryError } from '@/components/admin/states';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { api, type ApiKey, type CostBudget } from '@/lib/api';
import { formatUsd } from '@/lib/analytics-format';
import { budgetBalance, submitBudget, type BudgetAction } from '@/lib/usage-budgets';

const queryKey = ['usage', 'budgets'];
type Editor = { kind: 'create' } | { kind: 'edit' | 'delete'; budget: CostBudget };

function BudgetForm({ editor, apiKeys, pending, onSave, onCancel }: {
  editor: Editor;
  apiKeys: ApiKey[];
  pending: boolean;
  onSave: (action: BudgetAction) => void;
  onCancel: () => void;
}) {
  const [invalid, setInvalid] = useState(false);
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (pending) return;
    if (editor.kind === 'delete') return onSave({ kind: 'delete', id: editor.budget.id });
    const form = new FormData(event.currentTarget);
    const limit = String(form.get('limit'));
    if (!Number.isFinite(Number(limit)) || Number(limit) <= 0) {
      setInvalid(true);
      return;
    }
    if (editor.kind === 'edit') return onSave({ kind: 'edit', id: editor.budget.id, limit });
    onSave({
      kind: 'create',
      period: form.get('period') === 'daily' ? 'daily' : 'monthly',
      limit,
      provider: String(form.get('provider')),
      feature: String(form.get('feature')),
      apiKeyId: String(form.get('apiKeyId')),
    });
  }

  return (
    <form onSubmit={submit} className="rounded-lg bg-surface-2 p-4">
      <fieldset disabled={pending} className="flex flex-wrap items-end gap-3">
        {editor.kind === 'create' && (
          <>
            <label>Period (UTC)
              <select name="period" className="mt-1 block h-9 rounded-md border border-border bg-surface-1 px-2">
                <option value="monthly">Monthly</option>
                <option value="daily">Daily</option>
              </select>
            </label>
            <label>Provider ID
              <Input name="provider" maxLength={50} placeholder="All providers" />
            </label>
            <label>Feature ID
              <Input name="feature" maxLength={50} placeholder="All features" />
            </label>
            <label>API key
              <select name="apiKeyId" className="mt-1 block h-9 rounded-md border border-border bg-surface-1 px-2">
                <option value="">All keys</option>
                {apiKeys.map((key) => <option key={key.id} value={key.id}>{key.label} ({key.provider})</option>)}
              </select>
            </label>
          </>
        )}
        {editor.kind === 'delete' ? (
          <p>Delete this budget? This cannot be undone.</p>
        ) : (
          <label>Limit (USD)
            <Input name="limit" type="number" step="any" required min="0"
              defaultValue={editor.kind === 'edit' ? editor.budget.limit_usd : undefined}
              aria-invalid={invalid} onChange={() => setInvalid(false)} />
            {invalid && <span role="alert">Enter a positive USD limit.</span>}
          </label>
        )}
        <Button type="submit" disabled={pending} variant={editor.kind === 'delete' ? 'destructive' : 'default'}>
          {pending ? 'Saving…' : editor.kind === 'delete' ? 'Confirm deletion' : 'Save budget'}
        </Button>
        <Button type="button" disabled={pending} variant="outline" onClick={onCancel}>Cancel</Button>
      </fieldset>
    </form>
  );
}

export function UsageBudgets() {
  const client = useQueryClient();
  const budgets = useQuery({ queryKey, queryFn: api.getBudgets, retry: 1 });
  const apiKeys = useQuery({ queryKey: ['api-keys'], queryFn: api.getApiKeys });
  const [editor, setEditor] = useState<Editor | null>(null);
  const change = useMutation({
    mutationFn: (action: BudgetAction) => submitBudget(api, action),
    onSuccess: async () => {
      setEditor(null);
      await client.invalidateQueries({ queryKey });
    },
  });

  function select(next: Editor | null) {
    change.reset();
    setEditor(next);
  }

  const form = editor && (
    <BudgetForm editor={editor} apiKeys={apiKeys.data ?? []} pending={change.isPending} onSave={change.mutate} onCancel={() => select(null)} />
  );
  const busy = change.isPending || !!editor;
  function keyLabel(budget: CostBudget) {
    if (!budget.api_key_id) return 'All keys';
    return apiKeys.data?.find((key) => key.id === budget.api_key_id)?.label ?? 'One key';
  }
  return (
    <section aria-label="Cost budgets" className="space-y-4 rounded-xl border border-border bg-surface-1 p-5 text-sm">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 className="font-semibold">Cost budgets</h2>
        <Button size="sm" disabled={busy || !budgets.isSuccess} onClick={() => select({ kind: 'create' })}>
          New budget
        </Button>
      </div>
      <p className="text-muted-foreground">Budgets use UTC periods, independent of the chart range. Leave IDs blank for all usage. A budget does not guarantee a spending cap.</p>
      {budgets.isPending && <AdminLoading label="Loading budgets…" />}
      {budgets.isError && <QueryError message="Could not load budgets." onRetry={() => budgets.refetch()} />}
      {change.isError && <p role="alert">Could not save the change. Refresh budgets before retrying.
        <Button size="sm" variant="outline" onClick={() => { select(null); budgets.refetch(); }}>Refresh budgets</Button>
      </p>}
      {editor?.kind === 'create' && form}
      {budgets.isSuccess && !budgets.data.length && !editor && <p>No budgets yet.</p>}
      {budgets.data?.map((budget) => {
        const balance = budgetBalance(budget.limit_usd, budget.spent_usd);
        const scope = [budget.provider || 'All providers', budget.feature || 'All features', keyLabel(budget)].join(' · ');
        return (
          <article key={budget.id} className="space-y-2 border-t border-border pt-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h3 className="break-all font-medium">
                <span className="capitalize">{budget.budget_type}</span> · {scope} · {budget.is_active ? 'Active' : 'Paused'}
              </h3>
              <div className="flex flex-wrap gap-2">
                <Button size="sm" variant="outline" disabled={busy} onClick={() => select({ kind: 'edit', budget })}>Edit limit</Button>
                <Button size="sm" variant="outline" disabled={busy}
                  onClick={() => change.mutate({ kind: 'toggle', id: budget.id, active: !budget.is_active })}>
                  {budget.is_active ? 'Pause' : 'Resume'}
                </Button>
                <Button size="sm" variant="destructive" disabled={busy} onClick={() => select({ kind: 'delete', budget })}>Delete</Button>
              </div>
            </div>
            <div className="flex flex-wrap justify-between gap-2 tabular-nums">
              <span>{formatUsd(budget.spent_usd)} spent of {formatUsd(budget.limit_usd)}</span>
              <span className={balance.over ? 'text-destructive' : 'text-muted-foreground'}>
                {formatUsd(balance.amount)} {balance.over ? 'over budget' : 'remaining'}
              </span>
            </div>
            <div aria-hidden className="h-1.5 overflow-hidden rounded-full bg-surface-2">
              <div className={balance.over ? 'h-full bg-destructive' : 'h-full bg-brand'} style={{ width: balance.percent + '%' }} />
            </div>
            {editor && editor.kind !== 'create' && editor.budget.id === budget.id && form}
          </article>
        );
      })}
    </section>
  );
}
