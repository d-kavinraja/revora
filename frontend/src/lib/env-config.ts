/**
 * Pure helpers for the Admin Portal environment editor.
 *
 * Nothing here talks to the network: the page keeps edits in a draft and these
 * functions turn it into the exact `changes` payload the backend validates, so
 * an unchanged value is never rewritten and a blank secret field never erases
 * a stored secret.
 */

import type { EnvRestartPlan, EnvVariable } from './api';

/** Edits made since the last load. `null` means "clear this variable". */
export type EnvChanges = Record<string, string | null>;

export interface EnvDraft {
  /** Raw text typed by the operator, keyed by variable name. */
  values: Record<string, string>;
  /** Variables the operator explicitly asked to clear. */
  cleared: Record<string, true>;
}

export const EMPTY_DRAFT: EnvDraft = { values: {}, cleared: {} };

export function isDraftDirty(draft: EnvDraft): boolean {
  return (
    Object.keys(draft.cleared).length > 0 ||
    Object.values(draft.values).some((value) => value !== '')
  );
}

/**
 * The text a field should show. Secrets start blank on purpose: the API never
 * sends a secret value, so blank means "keep what is stored".
 */
export function draftText(variable: EnvVariable, draft: EnvDraft): string {
  if (draft.cleared[variable.key]) return '';
  if (Object.prototype.hasOwnProperty.call(draft.values, variable.key)) {
    return draft.values[variable.key] ?? '';
  }
  return variable.secret ? '' : (variable.value ?? '');
}

export function hasDraftEdit(variable: EnvVariable, draft: EnvDraft): boolean {
  if (draft.cleared[variable.key]) return true;
  return Object.prototype.hasOwnProperty.call(draft.values, variable.key);
}

/**
 * Build the minimal change set. Rules:
 * - an untouched field is never sent;
 * - a secret field left blank is "keep", not "clear";
 * - clearing is an explicit act and is only sent for a configured value;
 * - non-secret text that equals the file value is not sent.
 */
export function buildChanges(
  variables: EnvVariable[],
  draft: EnvDraft,
): EnvChanges {
  const changes: EnvChanges = {};
  for (const variable of variables) {
    if (variable.locked || !variable.editable) continue;
    const edited = hasDraftEdit(variable, draft);
    if (!edited) continue;
    const value = draftText(variable, draft);
    if (draft.cleared[variable.key]) {
      if (variable.configured) changes[variable.key] = null;
      continue;
    }
    if (variable.secret) {
      // A blank secret field means "keep the stored value"; only typing a new
      // value replaces it.
      if (value !== '') changes[variable.key] = value;
      continue;
    }
    if (value === (variable.value ?? '')) continue;
    changes[variable.key] = value;
  }
  return changes;
}

export function countChanges(changes: EnvChanges): number {
  return Object.keys(changes).length;
}

export type EnvServerProblem = { key: string; message: string };

/** Field errors returned by the backend's structured 422, keyed by variable. */
export function problemsByKey(
  problems: EnvServerProblem[],
): Record<string, string> {
  const map: Record<string, string> = {};
  for (const problem of problems) {
    if (!map[problem.key]) map[problem.key] = problem.message;
  }
  return map;
}

/** Human one-line summary of the backend's field errors, for the toast. */
export function describeProblems(problems: EnvServerProblem[]): string {
  if (problems.length === 0) return '';
  const shown = problems
    .slice(0, 3)
    .map((problem) => `${problem.key}: ${problem.message}`);
  const rest = problems.length - shown.length;
  return shown.join(' · ') + (rest > 0 ? ` · and ${rest} more` : '');
}

export type EnvStateFilter = 'all' | 'configured' | 'empty' | 'changed';

export interface EnvFilter {
  query: string;
  group: string;
  state: EnvStateFilter;
  showAdvanced: boolean;
}

export function matchesQuery(variable: EnvVariable, query: string): boolean {
  const needle = query.trim().toLowerCase();
  if (!needle) return true;
  return (
    variable.key.toLowerCase().includes(needle) ||
    variable.label.toLowerCase().includes(needle) ||
    variable.description.toLowerCase().includes(needle) ||
    variable.group.toLowerCase().includes(needle)
  );
}

export function filterVariables(
  variables: EnvVariable[],
  filter: EnvFilter,
  draft: EnvDraft,
): EnvVariable[] {
  return variables.filter((variable) => {
    if (!filter.showAdvanced && variable.advanced) return false;
    if (filter.group !== 'all' && variable.group !== filter.group) return false;
    if (!matchesQuery(variable, filter.query)) return false;
    if (filter.state === 'configured' && !variable.configured) return false;
    if (filter.state === 'empty' && variable.configured) return false;
    if (filter.state === 'changed' && !hasDraftEdit(variable, draft)) return false;
    return true;
  });
}

export function groupVariables(
  variables: EnvVariable[],
): Array<{ group: string; items: EnvVariable[] }> {
  const order: string[] = [];
  const buckets = new Map<string, EnvVariable[]>();
  for (const variable of variables) {
    if (!buckets.has(variable.group)) {
      buckets.set(variable.group, []);
      order.push(variable.group);
    }
    buckets.get(variable.group)!.push(variable);
  }
  return order.map((group) => ({ group, items: buckets.get(group)! }));
}

/** Client-side mirror of the backend's per-kind validation, for inline hints. */
export function validateDraftValue(
  variable: EnvVariable,
  raw: string,
): string | null {
  if (variable.locked || !variable.editable) return null;
  const value = raw.trim();
  if (value === '') return null;
  if (variable.kind === 'boolean' && !['true', 'false', '1', '0'].includes(value.toLowerCase())) {
    return 'Use true or false.';
  }
  if (variable.choices.length > 0 && !variable.choices.includes(value)) {
    return `Choose one of: ${variable.choices.join(', ')}.`;
  }
  if (variable.kind === 'int' || variable.kind === 'float') {
    const parsed = Number(value);
    if (!Number.isFinite(parsed)) return 'Enter a number.';
    if (variable.kind === 'int' && !Number.isInteger(parsed)) {
      return 'Enter a whole number.';
    }
    if (variable.minimum !== null && parsed < variable.minimum) {
      return `Minimum is ${variable.minimum}.`;
    }
    if (variable.maximum !== null && parsed > variable.maximum) {
      return `Maximum is ${variable.maximum}.`;
    }
  }
  if (variable.choices.length === 0 && value.length > 4096) {
    return 'Values are limited to 4096 characters.';
  }
  if (value.includes('\n') || value.includes('\r')) {
    return 'Values cannot contain line breaks.';
  }
  return null;
}

export function stateLabel(variable: EnvVariable, draft: EnvDraft): string {
  if (draft.cleared[variable.key]) return 'Will be cleared';
  if (hasDraftEdit(variable, draft)) return 'Edited';
  if (variable.process_override || variable.source === 'process environment') {
    // Managed-launcher overrides stay editable (the launcher drops them on
    // restart); external ones are locked by the server (editable=false).
    return 'Process override';
  }
  if (variable.locked) return 'Managed by Revora';
  if (variable.configured) return 'Configured';
  if (variable.using_default || variable.source === 'default') return 'Default';
  return 'Empty';
}

/** Human summary of what a saved change asks the runtime to do. */
export function restartLines(plan: EnvRestartPlan | null): string[] {
  if (!plan) return [];
  const lines: string[] = [];
  if (plan.needs_backend_restart) {
    lines.push('Backend restart (required before the new values are read)');
  }
  if (plan.needs_frontend_restart) {
    lines.push('Frontend restart');
  }
  if (plan.needs_frontend_rebuild) {
    lines.push(
      'Frontend rebuild (NEXT_PUBLIC_* values are compiled into the bundle at build time)',
    );
  }
  if (plan.manual) {
    lines.push('Manual restart (this variable changes where Revora stores data)');
  }
  return lines;
}

export function formatBytes(size: number): string {
  if (size < 1024) return `${size} B`;
  if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KB`;
  return `${(size / (1024 * 1024)).toFixed(1)} MB`;
}

/** Human label for where the effective value comes from. */
export function sourceLabel(variable: EnvVariable, fileLabel?: string): string {
  if (variable.process_override || variable.source === 'process environment') {
    return variable.override_managed
      ? 'Process environment (managed launcher — the file wins after restart)'
      : 'Process environment (overrides the file)';
  }
  if (variable.using_default || variable.source === 'default') {
    return variable.default ? `Application default (${variable.default})` : 'Application default';
  }
  if (variable.source === 'environment file' || variable.source === 'template') {
    return fileLabel ? `Environment file (${fileLabel})` : 'Environment file';
  }
  if (variable.source === 'not set' || variable.source === 'missing') {
    return variable.default ? `Application default (${variable.default})` : 'Not set';
  }
  return variable.source;
}

/** Why a process-environment override matters for this field, if it does. */
export function overrideExplanation(variable: EnvVariable): string | null {
  if (!(variable.process_override || variable.source === 'process environment')) return null;
  if (variable.override_managed) {
    return 'Supplied by the process environment of the managed launcher session. Saving writes the file and the launcher drops this override on restart, so the new value becomes effective then.';
  }
  return 'Supplied by the process environment, which overrides the file. Editing the file has no effect while this override is present.';
}

/** Counts of effective sources, for the page summary strip. */
export function sourceCounts(variables: EnvVariable[]): {
  processOverride: number;
  usingDefault: number;
} {
  let processOverride = 0;
  let usingDefault = 0;
  for (const variable of variables) {
    if (variable.process_override || variable.source === 'process environment') {
      processOverride += 1;
    } else if (variable.using_default || variable.source === 'default') {
      usingDefault += 1;
    }
  }
  return { processOverride, usingDefault };
}

export function describeVariable(variable: EnvVariable): string {
  return `${variable.key} (${variable.label})`;
}

/**
 * LOCAL_REPO_ROOTS is stored as one comma-separated string but edited as a
 * list of directories. These helpers are the only place that conversion
 * happens, so the stored format (and every backend consumer of it) is
 * unchanged by the nicer editor.
 */
export function parseRepoRoots(value: string): string[] {
  return value
    .split(/[\n,]/)
    .map((entry) => entry.trim())
    .filter((entry) => entry !== '');
}

export function serializeRepoRoots(entries: string[]): string {
  return entries
    .map((entry) => entry.trim())
    .filter((entry) => entry !== '')
    .join(',');
}

/** Normalized comparison key: case- and trailing-separator-insensitive. */
function repoRootKey(entry: string): string {
  return entry.trim().replace(/[\\/]+$/, '').toLowerCase();
}

/**
 * Client-side hint for one directory row, mirroring the backend rules:
 * absolute path, ~ shorthand, or an environment variable reference.
 * Returns null when the row looks acceptable (or is still being typed).
 */
export function repoRootIssue(
  entry: string,
  entries: string[],
  index = -1,
): string | null {
  const trimmed = entry.trim();
  if (trimmed === '') return null;
  const key = repoRootKey(trimmed);
  const duplicates = entries.filter(
    (other, otherIndex) => otherIndex !== index && repoRootKey(other) === key,
  );
  if (duplicates.length > 0) return 'Duplicate directory — list each directory once.';
  const looksAbsolute =
    trimmed.startsWith('~') ||
    trimmed.startsWith('$') ||
    trimmed.startsWith('%') ||
    trimmed.startsWith('/') ||
    trimmed.startsWith('\\') ||
    /^[A-Za-z]:[\\/]/.test(trimmed);
  if (!looksAbsolute) {
    return 'Use an absolute path, ~, $HOME or %USERPROFILE%.';
  }
  return null;
}
