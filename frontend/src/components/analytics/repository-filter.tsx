'use client';

import { useId } from 'react';
import type { Repository } from '@/lib/api';

/**
 * Repository scope for the review side only. Usage is account-level and has
 * no repository dimension, so this control is never shown there.
 */
export function RepositoryFilter({
  value,
  repositories,
  isLoading,
  onChange,
}: {
  value: string | null;
  repositories: Repository[];
  isLoading: boolean;
  onChange: (value: string | null) => void;
}) {
  const id = useId();
  const known = repositories.some((repository) => repository.id === value);
  const options = repositories.map((repository) => ({
    id: repository.id,
    label:
      (repository.full_name || repository.name) +
      (repository.removed_at || repository.status === 'removed' ? ' (removed)' : ''),
  }));
  if (value && !known) {
    options.unshift({ id: value, label: 'Selected repository' });
  }

  return (
    <div className="flex min-w-[220px] flex-col gap-1">
      <label htmlFor={id} className="admin-label">
        Repository
      </label>
      <select
        id={id}
        value={value ?? ''}
        onChange={(event) => onChange(event.target.value || null)}
        disabled={isLoading}
        className="h-9 w-full rounded-lg border border-border bg-surface-1 px-2 text-sm text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand disabled:cursor-not-allowed disabled:opacity-60"
      >
        <option value="">{isLoading ? 'Loading repositories…' : 'All repositories'}</option>
        {options.map((option) => (
          <option key={option.id} value={option.id}>
            {option.label}
          </option>
        ))}
      </select>
    </div>
  );
}
