'use client';

import { useEffect, useMemo, useState } from 'react';
import Link from 'next/link';
import { useSearchParams } from 'next/navigation';
import axios from 'axios';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  AlertTriangle,
  CheckCircle2,
  FileCog,
  Info,
  RefreshCw,
  RotateCw,
  Search,
  ServerCog,
  Sparkles,
} from 'lucide-react';
import {
  adminApi,
  type EnvOverview,
  type EnvProblem,
  type EnvTarget,
  type EnvTargetName,
  type EnvTemplatePreview,
  type EnvVariable,
} from '@/lib/api';
import {
  EMPTY_DRAFT,
  type EnvChanges,
  type EnvDraft,
  type EnvServerProblem,
  type EnvStateFilter,
  buildChanges,
  countChanges,
  describeProblems,
  filterVariables,
  formatBytes,
  groupVariables,
  problemsByKey,
  restartLines,
  sourceCounts,
} from '@/lib/env-config';
import { AdminPage, AdminSection } from '@/components/admin/page-shell';
import {
  ADMIN_INPUT_CLASS,
  AdminButton,
  FilterBar,
  SelectFilter,
} from '@/components/admin/controls';
import { AdminLoading, InlineEmpty, QueryError } from '@/components/admin/states';
import { VariableRow } from '@/components/admin/environment/variable-row';
import { Pill } from '@/components/shared/pill';
import { useToast } from '@/components/ui/toaster';
import { fetchStorageStatus } from '@/lib/storage-api';

type RestartPhase =
  | { kind: 'idle' }
  | { kind: 'requesting' }
  | { kind: 'waiting'; requestId: string; since: number }
  | { kind: 'done'; state: string }
  | { kind: 'failed'; message: string };

const RESTART_TIMEOUT_MS = 180_000;

function errorMessage(error: unknown, fallback: string): string {
  if (axios.isAxiosError(error)) {
    const detail = error.response?.data?.detail;
    if (typeof detail === 'string') return detail;
    if (detail && typeof detail === 'object') {
      const problem = detail as EnvProblem;
      if (typeof problem.detail === 'string') return problem.detail;
    }
  }
  return fallback;
}

function validationProblems(error: unknown): EnvProblem['problems'] {
  if (!axios.isAxiosError(error)) return [];
  const detail = error.response?.data?.detail;
  if (detail && typeof detail === 'object' && Array.isArray((detail as EnvProblem).problems)) {
    return (detail as EnvProblem).problems;
  }
  return [];
}

function targetFromParam(value: string | null): EnvTargetName {
  return value === 'frontend' ? 'frontend' : 'backend';
}

export default function AdminEnvironmentPage() {
  const searchParams = useSearchParams();
  const queryClient = useQueryClient();
  const { toast } = useToast();

  const [tab, setTab] = useState<EnvTargetName>(() => targetFromParam(searchParams.get('tab')));
  const [drafts, setDrafts] = useState<Record<EnvTargetName, EnvDraft>>({
    backend: EMPTY_DRAFT,
    frontend: EMPTY_DRAFT,
  });
  const [query, setQuery] = useState('');
  // ?group= preselects a configuration group (e.g. "GitHub OAuth"), so the
  // "Administrator? Open Admin Portal → Environment" link from the sign-in
  // notice lands directly on the section that needs attention.
  const [group, setGroup] = useState(() => searchParams.get('group') ?? 'all');
  const [state, setState] = useState<EnvStateFilter>('all');
  const [showAdvanced, setShowAdvanced] = useState(false);
  const [preview, setPreview] = useState<EnvTemplatePreview | null>(null);
  const [problems, setProblems] = useState<EnvProblem['problems']>([]);
  const [restartPhase, setRestartPhase] = useState<RestartPhase>({ kind: 'idle' });

  const welcome = searchParams.get('welcome') === '1';

  const overview = useQuery({
    queryKey: ['admin', 'environment'],
    queryFn: adminApi.environment,
    retry: 1,
  });

  const data = overview.data;
  const target = data?.targets.find((item) => item.target === tab) ?? null;
  const draft = drafts[tab];

  const visible = useMemo(() => {
    if (!target) return [];
    return filterVariables(
      target.variables,
      { query, group, state, showAdvanced },
      draft,
    );
  }, [target, query, group, state, showAdvanced, draft]);

  const groups = useMemo(() => groupVariables(visible), [visible]);
  const changes = useMemo(
    () => (target ? buildChanges(target.variables, draft) : {}),
    [target, draft],
  );
  const changeCount = countChanges(changes);
  const counts = useMemo(
    () => (target ? sourceCounts(target.variables) : { processOverride: 0, usingDefault: 0 }),
    [target],
  );
  // Field errors from the last rejected save, keyed by variable, rendered
  // inline next to the field they explain.
  const serverErrors = useMemo(
    () => problemsByKey(problems as EnvServerProblem[]),
    [problems],
  );

  const resetDraft = (name: EnvTargetName) => {
    setDrafts((prev) => ({ ...prev, [name]: EMPTY_DRAFT }));
    setProblems([]);
  };

  const editDraft = (name: EnvTargetName, key: string, value: string) => {
    setDrafts((prev) => {
      const next = prev[name];
      const cleared = { ...next.cleared };
      delete cleared[key];
      return {
        ...prev,
        [name]: { values: { ...next.values, [key]: value }, cleared },
      };
    });
  };

  const clearDraft = (name: EnvTargetName, key: string) => {
    setDrafts((prev) => {
      const next = prev[name];
      const values = { ...next.values };
      delete values[key];
      return {
        ...prev,
        [name]: { values, cleared: { ...next.cleared, [key]: true } },
      };
    });
  };

  const saveMutation = useMutation({
    mutationFn: (payload: { name: EnvTargetName; changes: EnvChanges; revision: string }) =>
      adminApi.saveEnvironment(payload.name, {
        expected_revision: payload.revision,
        changes: payload.changes,
      }),
    onSuccess: (result) => {
      setProblems([]);
      resetDraft(result.target);
      toast({
        title: result.changed ? 'Configuration saved' : 'Nothing to save',
        description: result.changed
          ? result.restart.summary
          : 'The file already matched the values on screen.',
        type: 'success',
      });
      void queryClient.invalidateQueries({ queryKey: ['admin', 'environment'] });
    },
    onError: (error) => {
      const fieldProblems = validationProblems(error);
      setProblems(fieldProblems);
      // Make the offending fields visible: the saved change may target a
      // variable hidden by the active group/search/advanced filters.
      setGroup('all');
      setQuery('');
      setShowAdvanced(true);
      toast({
        title: 'Configuration was not saved',
        description:
          fieldProblems.length > 0
            ? describeProblems(fieldProblems)
            : errorMessage(
                error,
                'Revora rejected the change. Nothing was written; the previous file is intact.',
              ),
        type: 'error',
      });
      if (axios.isAxiosError(error) && error.response?.status === 409) {
        void overview.refetch();
      }
    },
  });

  const previewMutation = useMutation({
    mutationFn: (name: EnvTargetName) => adminApi.templatePreview(name),
    onSuccess: (result) => setPreview(result),
    onError: (error) => {
      toast({
        title: 'Could not inspect the template',
        description: errorMessage(error, 'Try again in a moment.'),
        type: 'error',
      });
    },
  });

  const applyTemplateMutation = useMutation({
    mutationFn: (payload: { name: EnvTargetName; revision: string }) =>
      adminApi.templateApply(payload.name, payload.revision),
    onSuccess: (result) => {
      setPreview(null);
      toast({
        title: result.changed
          ? `Added ${result.added_keys.length} variable(s)`
          : 'No variables were missing',
        description: result.restart?.summary ?? 'Existing values were left untouched.',
        type: 'success',
      });
      void queryClient.invalidateQueries({ queryKey: ['admin', 'environment'] });
    },
    onError: (error) => {
      toast({
        title: 'Template variables were not added',
        description: errorMessage(error, 'Nothing was written.'),
        type: 'error',
      });
    },
  });

  const restartMutation = useMutation({
    mutationFn: (reason: string) => adminApi.requestRestart(reason),
    onSuccess: (accepted) => {
      setRestartPhase({
        kind: 'waiting',
        requestId: accepted.request_id,
        since: Date.now(),
      });
    },
    onError: (error) => {
      setRestartPhase({
        kind: 'failed',
        message: errorMessage(error, 'Revora could not accept the restart request.'),
      });
    },
  });

  // While a restart runs the backend is gone for a few seconds: poll through
  // the failures instead of surfacing an error page, and stop as soon as the
  // launcher reports the outcome of *this* request.
  useEffect(() => {
    if (restartPhase.kind !== 'waiting') return;
    let cancelled = false;
    const timer = setInterval(async () => {
      if (Date.now() - restartPhase.since > RESTART_TIMEOUT_MS) {
        if (!cancelled) {
          setRestartPhase({
            kind: 'failed',
            message:
              'Revora did not come back in time. Check the launcher window and the service log.',
          });
        }
        return;
      }
      try {
        const status = await adminApi.restartStatus();
        if (cancelled) return;
        const last = status.last_restart;
        if (last && last.request_id === restartPhase.requestId && last.finished_at) {
          const outcome = typeof last.state === 'string' ? last.state : 'completed';
          if (outcome === 'failed') {
            setRestartPhase({
              kind: 'failed',
              message:
                typeof last.message === 'string' && last.message
                  ? last.message
                  : 'The launcher reported a failed start.',
            });
          } else {
            setRestartPhase({ kind: 'done', state: outcome });
          }
          void queryClient.invalidateQueries({ queryKey: ['admin', 'environment'] });
        }
      } catch {
        // Backend is starting; keep waiting.
      }
    }, 2000);
    return () => {
      cancelled = true;
      clearInterval(timer);
    };
  }, [restartPhase, queryClient]);

  const pending = data?.pending_restart ?? null;
  const editable = Boolean(data?.editable) && !saveMutation.isPending;
  const readOnlyReason = data?.read_only_reason ?? null;

  if (overview.isPending) {
    return (
      <AdminPage
        eyebrow="Configuration"
        title="Environment"
        icon={<FileCog size={22} aria-hidden="true" />}
        description="Manage the variables Revora reads from backend/.env and frontend/.env.local."
      >
        <AdminLoading label="Reading the environment files…" />
      </AdminPage>
    );
  }

  if (overview.isError && restartPhase.kind !== 'waiting') {
    return (
      <AdminPage
        eyebrow="Configuration"
        title="Environment"
        icon={<FileCog size={22} aria-hidden="true" />}
      >
        <QueryError
          message="Could not read the environment files."
          onRetry={() => overview.refetch()}
        />
      </AdminPage>
    );
  }

  return (
    <AdminPage
      eyebrow="Configuration"
      title="Environment"
      icon={<FileCog size={22} aria-hidden="true" />}
      description={
        <>
          These are the real files the launcher starts Revora with. Internal keys are
          generated once and stay read-only; secrets are never sent to this page.
        </>
      }
      actions={
        <>
          <AdminButton
            size="sm"
            variant="ghost"
            onClick={() => overview.refetch()}
            disabled={overview.isFetching}
          >
            <RefreshCw size={14} aria-hidden="true" />
            {overview.isFetching ? 'Reloading' : 'Reload'}
          </AdminButton>
          <RestartButton
            phase={restartPhase}
            data={data ?? null}
            onRestart={() =>
              restartMutation.mutate('Restart requested from the environment editor')
            }
            disabled={restartMutation.isPending}
            blockedReason={
              changeCount > 0
                ? 'Save or discard the pending changes before restarting.'
                : null
            }
          />
        </>
      }
    >
      {welcome && (
        <div className="flex items-start gap-3 rounded-xl border border-success/30 bg-success/10 p-4 text-sm text-foreground">
          <CheckCircle2 size={18} className="mt-0.5 shrink-0 text-success" aria-hidden="true" />
          <div>
            <p className="font-medium">Your administrator account is ready.</p>
            <p className="mt-0.5 text-muted-foreground">
              Revora generated the internal keys it needs. Optional integrations
              (providers, GitHub) can stay empty until you want them.
            </p>
          </div>
        </div>
      )}

      {restartPhase.kind === 'waiting' && (
        <div
          role="status"
          aria-live="polite"
          className="flex items-start gap-3 rounded-xl border border-brand/30 bg-brand/10 p-4 text-sm"
        >
          <RotateCw size={18} className="mt-0.5 shrink-0 animate-spin text-brand" aria-hidden="true" />
          <div>
            <p className="font-medium text-foreground">Revora is restarting…</p>
            <p className="mt-0.5 text-muted-foreground">
              The launcher is stopping and starting the services, then checking the
              backend health endpoint. This page reconnects by itself.
            </p>
          </div>
        </div>
      )}

      {restartPhase.kind === 'done' && (
        <div
          role="status"
          className="flex items-start gap-3 rounded-xl border border-success/30 bg-success/10 p-4 text-sm"
        >
          <CheckCircle2 size={18} className="mt-0.5 shrink-0 text-success" aria-hidden="true" />
          <div>
            <p className="font-medium text-foreground">
              {restartPhase.state === 'rolled_back'
                ? 'The change was rolled back'
                : 'Restart complete'}
            </p>
            <p className="mt-0.5 text-muted-foreground">
              {restartPhase.state === 'rolled_back'
                ? 'Revora did not start with the new values, so the launcher restored the previous file and is running again.'
                : 'The new configuration is active. Reload a page to see frontend changes.'}
            </p>
          </div>
        </div>
      )}

      {restartPhase.kind === 'failed' && (
        <div
          role="alert"
          className="flex items-start gap-3 rounded-xl border border-error/40 bg-error/10 p-4 text-sm"
        >
          <AlertTriangle size={18} className="mt-0.5 shrink-0 text-error" aria-hidden="true" />
          <div className="min-w-0">
            <p className="font-medium text-foreground">Restart did not complete</p>
            <p className="mt-0.5 text-muted-foreground">{restartPhase.message}</p>
            <p className="mt-1 text-muted-foreground">
              Fix the value in the launcher window, then start Revora again.
            </p>
          </div>
        </div>
      )}

      {readOnlyReason && (
        <div className="flex items-start gap-3 rounded-xl border border-warning/40 bg-warning/10 p-4 text-sm">
          <Info size={18} className="mt-0.5 shrink-0 text-warning" aria-hidden="true" />
          <div>
            <p className="font-medium text-foreground">This deployment manages its own files</p>
            <p className="mt-0.5 text-muted-foreground">{readOnlyReason}</p>
          </div>
        </div>
      )}

      {pending && pending.keys.length > 0 && (
        <div className="rounded-xl border border-warning/40 bg-warning/10 p-4 text-sm">
          <p className="flex items-center gap-2 font-medium text-foreground">
            <RotateCw size={15} aria-hidden="true" />
            Saved, waiting for a restart
          </p>
          <p className="mt-1 text-muted-foreground">
            {pending.keys.length} variable(s) were saved but this process still runs on the
            old values: <span className="font-mono text-xs">{pending.keys.join(', ')}</span>
          </p>
          <ul className="mt-2 space-y-0.5 text-muted-foreground">
            {restartLines({
              target: tab,
              needs_backend_restart: true,
              needs_frontend_restart: pending.requires_rebuild,
              needs_frontend_rebuild: pending.requires_rebuild,
              manual: pending.requires_manual_restart,
              summary: '',
            }).map((line) => (
              <li key={line}>• {line}</li>
            ))}
          </ul>
        </div>
      )}

      <DatabaseSettingsSection />

      <div
        role="tablist"
        aria-label="Environment files"
        className="flex flex-wrap gap-2 border-b border-border"
      >
        {(data?.targets ?? []).map((item) => (
          <button
            key={item.target}
            role="tab"
            id={`env-tab-${item.target}`}
            aria-selected={tab === item.target}
            aria-controls={`env-panel-${item.target}`}
            type="button"
            onClick={() => {
              setTab(item.target);
              setPreview(null);
              setQuery('');
              setGroup('all');
              setState('all');
            }}
            className={`-mb-px flex cursor-pointer items-center gap-2 border-b-2 px-3 py-2 text-sm font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand ${
              tab === item.target
                ? 'border-brand text-foreground'
                : 'border-transparent text-muted-foreground hover:text-foreground'
            }`}
          >
            <ServerCog size={15} aria-hidden="true" />
            {item.display_name}
            {item.pending_restart && item.pending_restart.keys.length > 0 && (
              <Pill tone="warning">{item.pending_restart.keys.length} pending</Pill>
            )}
          </button>
        ))}
      </div>

      <div
        role="tabpanel"
        id={`env-panel-${tab}`}
        aria-labelledby={`env-tab-${tab}`}
        className="space-y-6"
      >
        {target?.error && (
          <div role="alert" className="rounded-xl border border-error/40 bg-error/10 p-4 text-sm text-error">
            <p className="font-medium">This file could not be read</p>
            <p className="mt-1 break-words">{target.error}</p>
          </div>
        )}

        {target && target.duplicate_keys.length > 0 && (
          <div className="rounded-xl border border-warning/40 bg-warning/10 p-4 text-sm">
            <p className="font-medium text-foreground">Duplicate entries found</p>
            <p className="mt-1 text-muted-foreground">
              These keys appear more than once; the last value wins. Fix the duplicates in
              the file: <span className="font-mono text-xs">{target.duplicate_keys.join(', ')}</span>
            </p>
          </div>
        )}

        {problems.length > 0 && (
          <div role="alert" className="rounded-xl border border-error/40 bg-error/10 p-4 text-sm text-error">
            <p className="font-medium">Configuration could not be saved — nothing was written</p>
            <p className="mt-0.5 text-xs text-muted-foreground">
              The following settings need attention. Select one to jump to its field.
            </p>
            <ul className="mt-1 space-y-1">
              {problems.map((problem) => (
                <li key={problem.key}>
                  <button
                    type="button"
                    onClick={() => {
                      const row = document.getElementById(`env-row-${problem.key}`);
                      row?.scrollIntoView({ behavior: 'smooth', block: 'center' });
                      row?.focus?.();
                    }}
                    className="cursor-pointer text-left underline-offset-2 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand"
                  >
                    <span className="font-mono text-xs">{problem.key}</span>: {problem.message}
                  </button>
                </li>
              ))}
            </ul>
          </div>
        )}

        <FilterBar label="Filter environment variables">
          <div className="relative min-w-[12rem] flex-1">
            <Search
              size={15}
              aria-hidden="true"
              className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-muted-foreground"
            />
            <input
              type="search"
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              placeholder="Search name, label or description"
              aria-label="Search environment variables"
              className={`${ADMIN_INPUT_CLASS} pl-9`}
            />
          </div>
          <SelectFilter
            label="Group"
            value={group}
            onChange={(event) => setGroup(event.target.value)}
            className="w-44"
          >
            <option value="all">All groups</option>
            {(target?.groups ?? []).map((name) => (
              <option key={name} value={name}>
                {name}
              </option>
            ))}
          </SelectFilter>
          <SelectFilter
            label="State"
            value={state}
            onChange={(event) => setState(event.target.value as EnvStateFilter)}
            className="w-40"
          >
            <option value="all">All states</option>
            <option value="configured">Configured</option>
            <option value="empty">Empty</option>
            <option value="changed">Edited</option>
          </SelectFilter>
          <label className="flex min-h-11 cursor-pointer items-center gap-2 px-1 text-xs text-muted-foreground">
            <input
              type="checkbox"
              checked={showAdvanced}
              onChange={(event) => setShowAdvanced(event.target.checked)}
              className="h-4 w-4 rounded border-border accent-brand"
            />
            Advanced
          </label>
        </FilterBar>

        {target && (
          <AdminSection
            title={target.display_name}
            subtitle={
              <>
                {target.exists ? 'File exists' : 'File will be created on first save'} ·{' '}
                revision <span className="font-mono">{target.revision.slice(0, 12)}</span> ·{' '}
                {target.variables.length} supported variables
                {counts.processOverride > 0 && (
                  <> · {counts.processOverride} overridden by the process environment</>
                )}
                {counts.usingDefault > 0 && <> · {counts.usingDefault} using application defaults</>}
              </>
            }
            actions={
              target.missing_template_keys.length > 0 ? (
                <AdminButton
                  size="sm"
                  variant="secondary"
                  disabled={!editable || previewMutation.isPending}
                  onClick={() => previewMutation.mutate(target.target)}
                >
                  <Sparkles size={14} aria-hidden="true" />
                  {target.missing_template_keys.length} missing from template
                </AdminButton>
              ) : (
                <Pill tone="success" dot>
                  In sync with the template
                </Pill>
              )
            }
            bodyClassName="px-5 pb-4 pt-1"
          >
            {preview && preview.target === target.target && (
              <div className="mt-4 rounded-lg border border-border bg-surface-2 p-3 text-sm">
                <p className="font-medium text-foreground">
                  {preview.missing.length} variable(s) a newer Revora version added
                </p>
                <p className="mt-0.5 text-xs text-muted-foreground">
                  Existing values, comments and custom variables are preserved. Only missing
                  keys are appended with their template defaults.
                </p>
                <ul className="mt-2 max-h-56 space-y-1 overflow-auto pr-1">
                  {preview.missing.map((item) => (
                    <li key={item.key} className="flex flex-wrap items-baseline gap-x-2 text-xs">
                      <span className="font-mono">{item.key}</span>
                      {item.default_display && (
                        <span className="text-muted-foreground">
                          default: <span className="font-mono">{item.default_display}</span>
                        </span>
                      )}
                      {item.secret && <Pill tone="muted">Secret</Pill>}
                    </li>
                  ))}
                </ul>
                <div className="mt-3 flex flex-wrap gap-2">
                  <AdminButton
                    size="sm"
                    variant="primary"
                    disabled={applyTemplateMutation.isPending}
                    onClick={() =>
                      applyTemplateMutation.mutate({
                        name: target.target,
                        revision: preview.revision,
                      })
                    }
                  >
                    Add {preview.missing.length} variable(s)
                  </AdminButton>
                  <AdminButton size="sm" variant="ghost" onClick={() => setPreview(null)}>
                    Cancel
                  </AdminButton>
                </div>
              </div>
            )}

            {groups.length === 0 ? (
              <InlineEmpty>No variables match this filter.</InlineEmpty>
            ) : (
              groups.map(({ group: groupName, items }) => (
                <section key={groupName} className="mt-4 first:mt-2">
                  <h3 className="admin-label font-semibold text-foreground">{groupName}</h3>
                  <div>
                    {items.map((variable) => (
                      <VariableRow
                        key={variable.key}
                        variable={variable}
                        draft={draft}
                        disabled={!editable}
                        fileLabel={target.display_name}
                        serverError={serverErrors[variable.key] ?? null}
                        onEdit={(value) => editDraft(tab, variable.key, value)}
                        onClear={() => clearDraft(tab, variable.key)}
                        onReset={() => {
                          setDrafts((prev) => {
                            const next = prev[tab];
                            const values = { ...next.values };
                            const cleared = { ...next.cleared };
                            delete values[variable.key];
                            delete cleared[variable.key];
                            return { ...prev, [tab]: { values, cleared } };
                          });
                        }}
                      />
                    ))}
                  </div>
                </section>
              ))
            )}
          </AdminSection>
        )}

        {target && target.custom_keys.length > 0 && (
          <p className="text-xs leading-relaxed text-muted-foreground">
            {target.custom_keys.length} custom variable(s) in this file are preserved and
            never edited here:{' '}
            <span className="font-mono">{target.custom_keys.join(', ')}</span>
          </p>
        )}

        <PendingChangeReview
          target={target}
          changes={changes}
          disabled={!editable}
          saving={saveMutation.isPending}
          onDiscard={() => resetDraft(tab)}
          onSave={() => {
            if (!target) return;
            saveMutation.mutate({ name: tab, changes, revision: target.revision });
          }}
        />

        {target && target.backups.length > 0 && (
          <details className="rounded-lg border border-border bg-surface-1 px-4 py-3 text-sm">
            <summary className="cursor-pointer font-medium text-foreground">
              Backups ({target.backups.length})
            </summary>
            <p className="mt-1 text-xs text-muted-foreground">
              Written automatically before every save. The launcher restores the newest one
              if Revora fails to start after a change.
            </p>
            <ul className="mt-2 space-y-1">
              {target.backups.map((backup) => (
                <li key={backup.name} className="flex flex-wrap gap-x-3 text-xs text-muted-foreground">
                  <span className="font-mono">{backup.name}</span>
                  <span>{formatBytes(backup.size)}</span>
                  <span>{new Date(backup.modified_at).toLocaleString()}</span>
                </li>
              ))}
            </ul>
          </details>
        )}
      </div>
    </AdminPage>
  );
}

/**
 * Settings that are genuinely stored in the database (platform_settings /
 * feature_flags), shown next to the environment files so the two sources of
 * truth are never confused. Values are read through the existing admin APIs
 * and edited on their owning pages; nothing here writes to `.env`, and the
 * environment editor above never writes to the database.
 */
function DatabaseSettingsSection() {
  const storage = useQuery({
    queryKey: ['admin', 'environment-db', 'storage-status'],
    queryFn: fetchStorageStatus,
    retry: false,
  });
  const maintenance = useQuery({
    queryKey: ['admin', 'environment-db', 'maintenance'],
    queryFn: adminApi.maintenance,
    retry: false,
  });
  const features = useQuery({
    queryKey: ['admin', 'environment-db', 'features'],
    queryFn: adminApi.features,
    retry: false,
  });
  const usageAnalytics = useQuery({
    queryKey: ['admin', 'environment-db', 'usage-analytics'],
    queryFn: adminApi.usageAnalytics,
    retry: false,
  });
  const chatModes = useQuery({
    queryKey: ['admin', 'environment-db', 'chat-modes'],
    queryFn: adminApi.chatModes,
    retry: false,
  });

  const featureFlags = features.data ?? [];
  const enabledFlags = featureFlags.filter((flag) => flag.status === 'enabled').length;

  const rows: Array<{
    label: string;
    value: string;
    note: string;
    href: string;
    loading: boolean;
    failed: boolean;
  }> = [
    {
      label: 'Active storage backend',
      value: storage.data
        ? storage.data.active_backend === 'postgres'
          ? 'PostgreSQL'
          : 'Local workspace (embedded SQLite + JSON)'
        : '—',
      note: "Which database Revora currently reads. DATABASE_URL in backend/.env selects it; switching backends goes through the storage migration so existing records are moved, not abandoned.",
      href: '/admin/environment',
      loading: storage.isPending,
      failed: storage.isError,
    },
    {
      label: 'Maintenance mode',
      value: maintenance.data ? (maintenance.data.enabled ? 'Enabled' : 'Disabled') : '—',
      note: 'Stored in the database (platform_settings). Takes effect immediately.',
      href: '/admin/maintenance',
      loading: maintenance.isPending,
      failed: maintenance.isError,
    },
    {
      label: 'Feature flags',
      value: features.data
        ? `${featureFlags.length} configured · ${enabledFlags} enabled`
        : '—',
      note: 'Stored in the database (feature_flags). Takes effect immediately.',
      href: '/admin/features',
      loading: features.isPending,
      failed: features.isError,
    },
    {
      label: 'Chat modes',
      value: chatModes.data
        ? `Temporary ${chatModes.data.temporary_enabled ? 'on' : 'off'} · Persistent ${chatModes.data.persistent_enabled ? 'on' : 'off'}`
        : '—',
      note: 'Stored in the database (platform_settings). Takes effect immediately.',
      href: '/admin/features',
      loading: chatModes.isPending,
      failed: chatModes.isError,
    },
    {
      label: 'Usage analytics',
      value: usageAnalytics.data ? (usageAnalytics.data.enabled ? 'Enabled' : 'Disabled') : '—',
      note: "Stored in the database (platform_settings 'usage_analytics'). Until a value is saved there, the USAGE_ANALYTICS_ENABLED variable in backend/.env supplies the fallback.",
      href: '/admin/usage-analytics',
      loading: usageAnalytics.isPending,
      failed: usageAnalytics.isError,
    },
  ];

  return (
    <AdminSection
      title="Database settings"
      subtitle={
        <>
          Stored in the database, not in the environment files. Editing happens on the
          owning page; changes there take effect immediately without a restart.
        </>
      }
      bodyClassName="px-5 pb-4 pt-1"
    >
      <ul className="divide-y divide-border">
        {rows.map((row) => (
          <li key={row.label} className="flex flex-wrap items-center gap-x-3 gap-y-1 py-3">
            <span className="min-w-36 font-medium text-foreground">{row.label}</span>
            <Pill tone={row.failed ? 'warning' : 'muted'}>Database</Pill>
            <span className="text-sm text-foreground">
              {row.loading ? 'Reading…' : row.failed ? 'Could not be read' : row.value}
            </span>
            <span className="basis-full text-xs text-muted-foreground sm:basis-auto sm:flex-1">
              {row.note}
            </span>
            <Link
              href={row.href}
              className="text-sm font-medium text-brand hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand"
            >
              Manage
            </Link>
          </li>
        ))}
      </ul>
    </AdminSection>
  );
}

function PendingChangeReview({
  target,
  changes,
  disabled,
  saving,
  onSave,
  onDiscard,
}: {
  target: EnvTarget | null;
  changes: EnvChanges;
  disabled: boolean;
  saving: boolean;
  onSave: () => void;
  onDiscard: () => void;
}) {
  const keys = Object.keys(changes);
  if (!target || keys.length === 0) return null;
  const byKey = new Map<string, EnvVariable>(
    target.variables.map((variable) => [variable.key, variable]),
  );
  return (
    <section
      aria-labelledby="pending-changes-heading"
      className="rounded-xl border border-brand/30 bg-surface-1 p-4"
    >
      <h2 id="pending-changes-heading" className="text-sm font-semibold text-foreground">
        {keys.length} pending change{keys.length === 1 ? '' : 's'}
      </h2>
      <p className="mt-0.5 text-xs text-muted-foreground">
        Nothing is written until you save. Revora validates the whole file, keeps a backup and
        reports exactly which runtime has to restart.
      </p>
      <ul className="mt-2 space-y-1">
        {keys.map((key) => {
          const variable = byKey.get(key);
          const value = changes[key];
          return (
            <li key={key} className="flex flex-wrap items-baseline gap-x-2 text-xs">
              <span className="font-mono text-foreground">{key}</span>
              <span className="text-muted-foreground">
                {value === null
                  ? 'will be cleared'
                  : variable?.secret
                    ? 'replaced (value hidden)'
                    : `→ ${value === '' ? '(empty)' : value}`}
              </span>
            </li>
          );
        })}
      </ul>
      {keys.includes('DATABASE_URL') && (
        <p className="mt-2 rounded-lg border border-warning/40 bg-warning/10 p-2 text-xs text-foreground" role="note">
          Changing DATABASE_URL switches which database Revora reads. It is not applied by this
          save: records that live on the other backend are only moved by the storage migration
          (run at startup or from Storage status). A backup is written before any switch.
        </p>
      )}
      <div className="mt-3 flex flex-wrap gap-2">
        <AdminButton variant="primary" size="sm" disabled={disabled} onClick={onSave}>
          {saving ? 'Saving and validating…' : 'Save changes'}
        </AdminButton>
        <AdminButton variant="ghost" size="sm" disabled={disabled} onClick={onDiscard}>
          Discard
        </AdminButton>
      </div>
    </section>
  );
}

function RestartButton({
  phase,
  data,
  onRestart,
  disabled,
  blockedReason,
}: {
  phase: RestartPhase;
  data: EnvOverview | null;
  onRestart: () => void;
  disabled: boolean;
  blockedReason: string | null;
}) {
  const available = data?.restart.available ?? false;
  const reason =
    data?.restart.reason ??
    'Revora was not started by a supported launcher, so it cannot restart itself.';
  return (
    <span title={blockedReason ?? (available ? undefined : reason)}>
      <AdminButton
        size="sm"
        variant="secondary"
        disabled={disabled || !available || phase.kind === 'waiting' || Boolean(blockedReason)}
        onClick={onRestart}
      >
        <RotateCw size={14} aria-hidden="true" />
        {phase.kind === 'waiting' ? 'Restarting…' : 'Restart Revora'}
      </AdminButton>
    </span>
  );
}
