'use client';

import { useId } from 'react';
import { Panel } from '@/components/shared/panel';
import { humanizeSurface } from './usage-breakdown';

export interface UsageFilterSelection {
  provider: string | null;
  model: string | null;
  surface: string | null;
}

export interface UsageFilterOptions {
  providers: string[];
  models: string[];
  surfaces: string[];
}

function FilterSelect({
  label,
  value,
  placeholder,
  options,
  onChange,
  formatOption,
}: {
  label: string;
  value: string | null;
  placeholder: string;
  options: string[];
  onChange: (value: string | null) => void;
  formatOption?: (option: string) => string;
}) {
  const id = useId();
  return (
    <div className="flex min-w-[150px] flex-col gap-1">
      <label htmlFor={id} className="admin-label">
        {label}
      </label>
      <select
        id={id}
        value={value ?? ''}
        onChange={(event) => onChange(event.target.value || null)}
        className="h-9 w-full rounded-lg border border-border bg-surface-1 px-2 text-sm text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand"
      >
        <option value="">{placeholder}</option>
        {options.map((option) => (
          <option key={option} value={option}>
            {formatOption ? formatOption(option) : option}
          </option>
        ))}
      </select>
    </div>
  );
}

/**
 * Server-side filters. Every change starts a new request and a new cache key,
 * so no panel can keep showing figures from the previous selection.
 */
export function UsageFilters({
  selection,
  options,
  onChange,
  onReset,
}: {
  selection: UsageFilterSelection;
  options: UsageFilterOptions;
  onChange: (next: UsageFilterSelection) => void;
  onReset: () => void;
}) {
  const active = Boolean(selection.provider || selection.model || selection.surface);

  return (
    <Panel className="p-3 sm:p-4">
      <div className="flex flex-wrap items-end gap-x-3 gap-y-3">
        <FilterSelect
          label="Provider"
          value={selection.provider}
          placeholder="All providers"
          options={options.providers}
          onChange={(provider) => onChange({ ...selection, provider })}
        />
        <FilterSelect
          label="Model"
          value={selection.model}
          placeholder="All models"
          options={options.models}
          onChange={(model) => onChange({ ...selection, model })}
        />
        <FilterSelect
          label="Surface"
          value={selection.surface}
          placeholder="All surfaces"
          options={options.surfaces}
          onChange={(surface) => onChange({ ...selection, surface })}
          formatOption={humanizeSurface}
        />
        <button
          type="button"
          onClick={onReset}
          disabled={!active}
          className="h-9 cursor-pointer rounded-lg border border-border px-3 text-sm font-medium text-foreground/80 transition-colors hover:bg-surface-2 hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand disabled:cursor-not-allowed disabled:opacity-40"
        >
          Clear filters
        </button>
        <p className="pb-2 text-[11px] text-muted-foreground">
          {active
            ? 'Filters apply to every panel on this page.'
            : 'Optional filters. Options fill in from the responses for this account.'}
        </p>
      </div>
    </Panel>
  );
}
