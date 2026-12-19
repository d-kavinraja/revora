'use client';

import { useEffect, useId, useRef, useState } from 'react';
import { Eye, EyeOff, Lock, Plus, RotateCcw, X } from 'lucide-react';
import type { EnvVariable } from '@/lib/api';
import {
  type EnvDraft,
  draftText,
  hasDraftEdit,
  overrideExplanation,
  parseRepoRoots,
  repoRootIssue,
  serializeRepoRoots,
  sourceLabel,
  stateLabel,
  validateDraftValue,
} from '@/lib/env-config';
import { ADMIN_INPUT_CLASS, AdminButton } from '@/components/admin/controls';
import { Pill, type PillTone } from '@/components/shared/pill';

interface VariableRowProps {
  variable: EnvVariable;
  draft: EnvDraft;
  disabled: boolean;
  /** Display name of the backing file, e.g. "backend/.env". */
  fileLabel?: string;
  /** Field error from the backend's last rejected save, if this field caused it. */
  serverError?: string | null;
  onEdit: (value: string) => void;
  onClear: () => void;
  onReset: () => void;
}

function stateTone(variable: EnvVariable, draft: EnvDraft): PillTone {
  if (draft.cleared[variable.key]) return 'warning';
  if (hasDraftEdit(variable, draft)) return 'brand';
  if (variable.process_override || variable.source === 'process environment') return 'warning';
  if (variable.locked) return 'muted';
  if (variable.deprecated) return 'warning';
  return variable.configured ? 'success' : 'muted';
}

export function VariableRow({
  variable,
  draft,
  disabled,
  fileLabel,
  serverError = null,
  onEdit,
  onClear,
  onReset,
}: VariableRowProps) {
  const inputId = useId();
  const [revealed, setRevealed] = useState(false);
  const value = draftText(variable, draft);
  // A client-side hint wins; otherwise show the backend's field error from the
  // last rejected save (which may name a field the operator never touched —
  // e.g. production requirements).
  const error = validateDraftValue(variable, value) ?? serverError;
  const cleared = Boolean(draft.cleared[variable.key]);
  const edited = hasDraftEdit(variable, draft);
  const locked = variable.locked || !variable.editable;
  const inputDisabled = disabled || locked;

  return (
    <div
      id={`env-row-${variable.key}`}
      tabIndex={-1}
      className="grid min-w-0 gap-3 border-b border-border py-4 last:border-b-0 outline-none focus-visible:ring-2 focus-visible:ring-brand md:grid-cols-[minmax(0,1.15fr)_minmax(0,1fr)] md:gap-6"
    >
      <div className="min-w-0">
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
          <label
            htmlFor={inputId}
            className="break-all font-mono text-[13px] font-medium text-foreground"
          >
            {variable.key}
          </label>
          <Pill tone={stateTone(variable, draft)}>{stateLabel(variable, draft)}</Pill>
          {variable.required && <Pill tone="info">Required</Pill>}
          {variable.secret && <Pill tone="muted">Secret</Pill>}
          {variable.server_only && <Pill tone="muted">Server-only</Pill>}
          {variable.deprecated && <Pill tone="warning">Deprecated</Pill>}
          {variable.advanced && <Pill tone="muted">Advanced</Pill>}
          {!variable.in_template && variable.present && (
            <Pill tone="muted">Custom</Pill>
          )}
        </div>
        <p className="mt-1 text-xs font-medium text-muted-foreground">
          {variable.label}
        </p>
        <p className="mt-1 max-w-[60ch] text-xs leading-relaxed text-muted-foreground">
          {variable.description}
        </p>
        <p className="mt-1 text-xs text-muted-foreground">
          Source:{' '}
          <span className="font-medium text-foreground">
            {sourceLabel(variable, fileLabel)}
          </span>
          {overrideExplanation(variable) && <> — {overrideExplanation(variable)}</>}
        </p>
        {lockReason(variable) && (
          <p className="mt-1.5 flex items-start gap-1.5 text-xs leading-relaxed text-muted-foreground">
            <Lock size={12} className="mt-0.5 shrink-0" aria-hidden="true" />
            <span>{lockReason(variable)}</span>
          </p>
        )}
        {variable.requires_rebuild && (
          <p className="mt-1.5 text-xs leading-relaxed text-muted-foreground">
            Compiled into the frontend bundle: changing this needs a frontend rebuild, not
            just a restart.
          </p>
        )}
      </div>

      <div className="min-w-0">
        {locked ? (
          <div className="flex min-h-11 items-center gap-2 rounded-lg border border-border bg-surface-2 px-3 text-sm text-muted-foreground">
            <Lock size={14} aria-hidden="true" />
            <span className="break-all font-mono text-xs">{lockedValueText(variable)}</span>
          </div>
        ) : variable.key === 'LOCAL_REPO_ROOTS' ? (
          <DirectoryListEditor
            value={value}
            disabled={inputDisabled}
            inputId={inputId}
            onEdit={onEdit}
          />
        ) : variable.choices.length > 0 ? (
          <select
            id={inputId}
            value={value}
            disabled={inputDisabled}
            aria-invalid={Boolean(error)}
            onChange={(event) => onEdit(event.target.value)}
            className={`${ADMIN_INPUT_CLASS} cursor-pointer`}
          >
            <option value="">Not set</option>
            {variable.choices.map((choice) => (
              <option key={choice} value={choice}>
                {choice}
              </option>
            ))}
          </select>
        ) : (
          <div className="relative">
            <input
              id={inputId}
              type={variable.secret && !revealed ? 'password' : 'text'}
              value={value}
              disabled={inputDisabled}
              autoComplete="off"
              spellCheck={false}
              aria-invalid={Boolean(error)}
              aria-describedby={error ? `${inputId}-error` : undefined}
              placeholder={
                variable.secret && variable.configured && !edited
                  ? 'Stored value — leave blank to keep'
                  : (variable.default ?? '')
              }
              onChange={(event) => onEdit(event.target.value)}
              className={`${ADMIN_INPUT_CLASS} font-mono text-[13px] ${
                variable.secret ? 'pr-11' : ''
              }`}
            />
            {variable.secret && (
              <button
                type="button"
                onClick={() => setRevealed((next) => !next)}
                aria-label={revealed ? 'Hide value' : 'Show value'}
                className="absolute right-1 top-1/2 flex h-9 w-9 -translate-y-1/2 cursor-pointer items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-surface-2 hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand"
              >
                {revealed ? (
                  <EyeOff size={15} aria-hidden="true" />
                ) : (
                  <Eye size={15} aria-hidden="true" />
                )}
              </button>
            )}
          </div>
        )}

        {error && (
          <p id={`${inputId}-error`} role="alert" className="mt-1 text-xs text-error">
            {error}
          </p>
        )}

        {serverError && !error && (
          <p role="alert" className="mt-1 text-xs text-error">
            {serverError}
          </p>
        )}

        {!locked && (variable.configured || edited) && (
          <div className="mt-2 flex flex-wrap items-center gap-2">
            {variable.configured && !cleared && (
              <AdminButton
                size="sm"
                variant="ghost"
                disabled={disabled}
                onClick={onClear}
              >
                <X size={13} aria-hidden="true" />
                Clear
              </AdminButton>
            )}
            {edited && (
              <AdminButton
                size="sm"
                variant="ghost"
                disabled={disabled}
                onClick={onReset}
              >
                <RotateCcw size={13} aria-hidden="true" />
                Undo
              </AdminButton>
            )}
            {variable.secret && variable.configured && !edited && (
              <span className="text-xs text-muted-foreground">
                Type a new value to replace the stored secret.
              </span>
            )}
          </div>
        )}
      </div>
    </div>
  );
}

/**
 * Multi-directory editor for LOCAL_REPO_ROOTS. The backend contract stays
 * one comma-separated string; this editor only changes how the operator
 * builds it — one row per directory, each removable on its own. Rows keep
 * local state so a just-added empty row survives, and external draft
 * changes (Undo/Clear, refetch) resync through the `value` prop.
 */
function DirectoryListEditor({
  value,
  disabled,
  inputId,
  onEdit,
}: {
  value: string;
  disabled: boolean;
  inputId: string;
  onEdit: (value: string) => void;
}) {
  const [entries, setEntries] = useState<string[]>(() => parseRepoRoots(value));
  const lastEmitted = useRef(value);

  useEffect(() => {
    if (value !== lastEmitted.current) {
      lastEmitted.current = value;
      setEntries(parseRepoRoots(value));
    }
  }, [value]);

  const emit = (next: string[]) => {
    setEntries(next);
    const serialized = serializeRepoRoots(next);
    lastEmitted.current = serialized;
    onEdit(serialized);
  };

  const rows = entries.length > 0 ? entries : [''];

  return (
    <div>
      <p className="mb-2 text-xs font-medium text-muted-foreground">
        Local repository directories
      </p>
      <div className="grid gap-2">
        {rows.map((entry, index) => {
          const issue = repoRootIssue(entry, rows, index);
          const hint = entry.trim().startsWith('~')
            ? 'Expands to the home directory on the backend host.'
            : entry.trim().startsWith('$') || entry.trim().startsWith('%')
              ? 'Expanded on the backend host.'
              : null;
          return (
            <div key={index}>
              <div className="flex items-center gap-2">
                <input
                  id={index === 0 ? inputId : undefined}
                  type="text"
                  value={entry}
                  disabled={disabled}
                  autoComplete="off"
                  spellCheck={false}
                  aria-invalid={Boolean(issue)}
                  aria-label={`Local repository directory ${index + 1}`}
                  placeholder="~/projects or D:\projects"
                  onChange={(event) => {
                    const next = [...rows];
                    next[index] = event.target.value;
                    emit(next);
                  }}
                  className={`${ADMIN_INPUT_CLASS} min-w-0 flex-1 font-mono text-[13px]`}
                />
                <AdminButton
                  size="sm"
                  variant="ghost"
                  disabled={disabled}
                  onClick={() => emit(rows.filter((_, i) => i !== index))}
                >
                  <X size={13} aria-hidden="true" />
                  Remove
                </AdminButton>
              </div>
              {issue ? (
                <p role="alert" className="mt-1 text-xs text-error">
                  {issue}
                </p>
              ) : hint ? (
                <p className="mt-1 text-xs text-muted-foreground">{hint}</p>
              ) : null}
            </div>
          );
        })}
      </div>
      <AdminButton
        size="sm"
        variant="ghost"
        disabled={disabled}
        onClick={() => emit([...rows, ''])}
        className="mt-2"
      >
        <Plus size={13} aria-hidden="true" />
        Add directory
      </AdminButton>
      <p className="mt-2 text-xs leading-relaxed text-muted-foreground">
        One directory per row. Absolute paths, ~ and $HOME / %USERPROFILE%
        shorthand are accepted and resolved on the backend host. Stored as a
        comma-separated list; takes effect after a backend restart.
      </p>
    </div>
  );
}

function lockedValueText(variable: EnvVariable): string {
  if (variable.process_override || variable.source === 'process environment') {
    if (variable.secret) {
      return variable.configured
        ? 'Configured via process environment (hidden)'
        : 'Set in process environment (empty)';
    }
    return variable.value ?? 'Set in process environment';
  }
  if (variable.secret && variable.configured) return 'Stored, hidden';
  return 'Managed by Revora';
}

function lockReason(variable: EnvVariable): string | null {
  if (!variable.locked) return null;
  return variable.locked_reason ?? 'Revora generates and owns this value.';
}
