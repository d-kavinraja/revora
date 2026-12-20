'use client';

import { useMemo, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  CheckIcon,
  EyeOffIcon,
  FolderIcon,
  GaugeIcon,
  GitBranchIcon,
  HardDriveIcon,
  PenLineIcon,
  RadarIcon,
  RotateCcwIcon,
  SaveIcon,
  SlidersHorizontalIcon,
  SparklesIcon,
  TagsIcon,
  UserRoundCheckIcon,
} from 'lucide-react';
import { api, type ReviewPolicy, type ReviewPolicyCatalog } from '@/lib/api';
import { Button } from '@/components/ui/button';
import { LoaderIcon } from '@/components/ui/loader-icon';
import { PageHeader } from '@/components/shared/page-header';
import { Pill } from '@/components/shared/pill';
import { SettingsShell } from '@/components/shared/settings-shell';
import { useToast } from '@/components/ui/toaster';

const inputClass =
  'w-full rounded-lg border border-border bg-surface-2/60 px-3 py-2 text-sm text-foreground outline-none placeholder:text-muted-foreground focus-visible:border-ring focus-visible:ring-2 focus-visible:ring-ring/40';

// Persisted marker for "apply only the skills chosen here". An empty
// `enabled_skills` list is the database default (no explicit choice), so
// context recommendations stay on until this marker is saved.
const NO_CONTEXT_SKILLS = '__no_skills__';

type PolicyDraft = {
  persona: string;
  strictness: string;
  agents: string[];
  skills: string[];
  contextSkills: boolean;
  categories: string[];
  ignorePatterns: string;
  instructions: string;
};

function draftFromPolicy(policy: ReviewPolicy): PolicyDraft {
  return {
    persona: policy.persona || 'balanced',
    strictness: policy.strictness || 'standard',
    agents: [...(policy.enabled_agents ?? [])],
    skills: (policy.enabled_skills ?? []).filter(
      (skill) => skill !== NO_CONTEXT_SKILLS,
    ),
    contextSkills: !(policy.enabled_skills ?? []).includes(NO_CONTEXT_SKILLS),
    categories: [...(policy.enabled_categories ?? [])],
    ignorePatterns: (policy.ignore_patterns ?? []).join('\n'),
    instructions: policy.custom_instructions ?? '',
  };
}

function PolicySection({
  icon,
  title,
  description,
  children,
}: {
  icon: React.ReactNode;
  title: string;
  description: string;
  children: React.ReactNode;
}) {
  return (
    <section className="rounded-xl border border-border bg-surface-1/70 p-4">
      <div className="flex items-start gap-3">
        <span className="text-brand">
          {icon}
        </span>
        <div className="min-w-0">
          <h2 className="text-sm font-semibold text-foreground">{title}</h2>
          <p className="mt-0.5 text-[11px] leading-relaxed text-muted-foreground">{description}</p>
        </div>
      </div>
      <div className="mt-3">{children}</div>
    </section>
  );
}

function ToggleChip({
  active,
  label,
  title,
  onClick,
}: {
  active: boolean;
  label: string;
  title?: string;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      title={title}
      aria-pressed={active}
      className={`inline-flex items-center gap-1 rounded-full border px-2.5 py-1 text-[11px] font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/40 ${
        active
          ? 'border-brand/60 bg-brand/10 text-brand'
          : 'border-border bg-surface-2/70 text-muted-foreground hover:border-brand/30 hover:text-foreground'
      }`}
    >
      {active && <CheckIcon size={11} aria-hidden="true" />}
      {label}
    </button>
  );
}

function PolicyForm({
  repositoryId,
  policy,
  catalog,
}: {
  repositoryId: string;
  policy: ReviewPolicy;
  catalog: ReviewPolicyCatalog;
}) {
  const queryClient = useQueryClient();
  const { toast } = useToast();
  const [draft, setDraft] = useState<PolicyDraft>(() => draftFromPolicy(policy));
  const [baseline] = useState<PolicyDraft>(() => draftFromPolicy(policy));

  const save = useMutation({
    mutationFn: () =>
      api.updateRepositoryReviewPolicy(repositoryId, {
        persona: draft.persona,
        strictness: draft.strictness,
        enabled_agents: draft.agents,
        enabled_skills: [
          ...draft.skills,
          ...(draft.contextSkills ? [] : [NO_CONTEXT_SKILLS]),
        ],
        enabled_categories: draft.categories,
        ignore_patterns: draft.ignorePatterns
          .split('\n')
          .map((line) => line.trim())
          .filter(Boolean),
        custom_instructions: draft.instructions.trim() || null,
      }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['repository-review-policy', repositoryId] });
      toast({ title: 'Review policy saved', type: 'success' });
    },
    onError: () => toast({ title: 'Could not save review policy', type: 'error' }),
  });

  const update = <K extends keyof PolicyDraft>(key: K, value: PolicyDraft[K]) =>
    setDraft((previous) => ({ ...previous, [key]: value }));

  const toggle = (key: 'agents' | 'skills' | 'categories', value: string) =>
    setDraft((previous) => ({
      ...previous,
      [key]: previous[key].includes(value)
        ? previous[key].filter((item) => item !== value)
        : [...previous[key], value],
    }));

  const dirty = JSON.stringify(draft) !== JSON.stringify(baseline);
  const selectedPersona = catalog.personas.find((item) => item.id === draft.persona);

  return (
    <div className="space-y-4">
      <div className="grid gap-4 xl:grid-cols-[minmax(0,0.9fr)_minmax(0,1.1fr)]">
        <div className="space-y-4">
          <PolicySection
            icon={<UserRoundCheckIcon size={14} />}
            title="Reviewer persona"
            description={selectedPersona?.description ?? 'Choose the reviewer voice for this repository.'}
          >
            <select
              value={draft.persona}
              onChange={(event) => update('persona', event.target.value)}
              className={inputClass}
              aria-label="Reviewer persona"
            >
              {catalog.personas.map((item) => (
                <option key={item.id} value={item.id}>{item.label}</option>
              ))}
            </select>
          </PolicySection>

          <PolicySection
            icon={<GaugeIcon size={14} />}
            title="Strictness"
            description="Strictness influences how readily the existing review pipeline reports lower-confidence findings."
          >
            <select
              value={draft.strictness}
              onChange={(event) => update('strictness', event.target.value)}
              className={inputClass}
              aria-label="Strictness"
            >
              {catalog.strictness_levels.map((item) => (
                <option key={item} value={item}>{item.charAt(0).toUpperCase() + item.slice(1)}</option>
              ))}
            </select>
          </PolicySection>

          <PolicySection
            icon={<PenLineIcon size={14} />}
            title="Repository-specific instructions"
            description="Tell the reviewer about conventions it cannot infer from the code."
          >
            <textarea
              value={draft.instructions}
              onChange={(event) => update('instructions', event.target.value)}
              rows={5}
              maxLength={4000}
              placeholder="Example: Treat tenant isolation failures as critical. This repository uses organization-scoped permissions."
              className={inputClass}
              aria-label="Repository-specific instructions"
            />
            <span className="mt-1 block text-right text-[11px] text-muted-foreground">{draft.instructions.length}/4000</span>
          </PolicySection>
        </div>

        <div className="space-y-4">
          <PolicySection
            icon={<RadarIcon size={14} />}
            title="Specialist agents"
            description="Optional lenses added to the existing review prompt. They do not start a separate agent runtime."
          >
            <div className="flex flex-wrap gap-1.5">
              {catalog.agents.map((item) => (
                <ToggleChip
                  key={item.id}
                  active={draft.agents.includes(item.id)}
                  label={item.label}
                  title={item.description}
                  onClick={() => toggle('agents', item.id)}
                />
              ))}
            </div>
          </PolicySection>

          <PolicySection
            icon={<SparklesIcon size={14} />}
            title="Review skills"
            description="Focused checks layered onto the same review pass."
          >
            <div className="flex flex-wrap gap-1.5">
              {catalog.skills.map((item) => (
                <ToggleChip
                  key={item.id}
                  active={draft.skills.includes(item.id)}
                  label={item.label}
                  title={item.description}
                  onClick={() => toggle('skills', item.id)}
                />
              ))}
            </div>
            <label className="mt-3 flex items-start gap-2 text-xs text-muted-foreground">
              <input
                type="checkbox"
                className="mt-0.5 h-3.5 w-3.5 accent-brand"
                checked={draft.contextSkills}
                onChange={(event) =>
                  update('contextSkills', event.target.checked)
                }
              />
              <span>
                Also apply skills recommended from this repository&apos;s stack
                and changed files. Turn this off to apply only the skills
                chosen above.
              </span>
            </label>
          </PolicySection>

          <PolicySection
            icon={<TagsIcon size={14} />}
            title="Finding categories"
            description="Limit the reviewer to the categories your team owns. Empty means all categories."
          >
            <div className="flex flex-wrap gap-1.5">
              {catalog.categories.map((category) => (
                <ToggleChip
                  key={category}
                  active={draft.categories.includes(category)}
                  label={category.replace(/_/g, ' ').toLowerCase().replace(/^./, (c) => c.toUpperCase())}
                  onClick={() => toggle('categories', category)}
                />
              ))}
            </div>
          </PolicySection>

          <PolicySection
            icon={<EyeOffIcon size={14} />}
            title="Ignore patterns"
            description="One glob per line. Paths are matched against changed files before prompting."
          >
            <textarea
              value={draft.ignorePatterns}
              onChange={(event) => update('ignorePatterns', event.target.value)}
              rows={5}
              placeholder={'vendor/**\ngenerated/**'}
              className={`${inputClass} font-mono text-xs`}
              aria-label="Ignore patterns"
            />
          </PolicySection>
        </div>
      </div>

      <div className="sticky bottom-0 z-10 flex flex-wrap items-center justify-between gap-3 rounded-lg border border-border bg-surface-1/95 px-3 py-3 backdrop-blur">
        <p className="text-[11px] text-muted-foreground">
          Changes apply on the next review execution for this repository.
          {dirty && <span className="ml-1 text-warning">You have unsaved changes.</span>}
        </p>
        <div className="flex flex-wrap items-center gap-2">
          {dirty && (
            <Button
              type="button"
              variant="ghost"
              onClick={() => setDraft(baseline)}
              disabled={save.isPending}
              className="text-muted-foreground hover:text-foreground"
            >
              <RotateCcwIcon size={14} />
              Reset changes
            </Button>
          )}
          <Button type="button" onClick={() => save.mutate()} disabled={save.isPending}>
            <SaveIcon size={14} />
            {save.isPending ? 'Saving…' : 'Save policy'}
          </Button>
        </div>
      </div>
    </div>
  );
}

function PolicyEditor({ repositoryId }: { repositoryId: string }) {
  const { data: catalog } = useQuery({
    queryKey: ['review-policy-catalog'],
    queryFn: () => api.getReviewPolicyCatalog(),
    staleTime: 60 * 60 * 1000,
  });
  const { data: policy, isLoading } = useQuery({
    queryKey: ['repository-review-policy', repositoryId],
    queryFn: () => api.getRepositoryReviewPolicy(repositoryId),
  });

  if (isLoading || !catalog || !policy) {
    return (
      <div className="flex min-h-[30vh] flex-col items-center justify-center">
        <LoaderIcon size={22} className="mb-2 animate-spin text-brand" />
        <span className="text-sm text-muted-foreground">Loading review policy…</span>
      </div>
    );
  }

  return (
    <PolicyForm
      key={`${repositoryId}:${policy.updated_at ?? 'default'}`}
      repositoryId={repositoryId}
      policy={policy}
      catalog={catalog}
    />
  );
}

export default function ReviewPolicyPage() {
  const [repositoryId, setRepositoryId] = useState('');
  const { data: repositories, isLoading } = useQuery({
    queryKey: ['repositories', 'review-policy'],
    queryFn: () => api.getRepositories(),
  });

  const options = useMemo(
    () => (repositories ?? []).filter((repo) => repo.status !== 'removed'),
    [repositories],
  );
  const selectedId = repositoryId || options[0]?.id || '';
  const selectedRepo = options.find((repo) => repo.id === selectedId);
  const isLocal = selectedRepo?.source_kind === 'local_fs';

  return (
    <div className="mx-auto w-full max-w-[1200px] p-4 md:p-6 lg:p-8">
      <PageHeader
        title="Review policy"
        support="Choose how Revora reviews each repository: reviewer persona, strictness, specialist lenses, categories and repository-specific instructions."
        icon={<SlidersHorizontalIcon size={28} className="text-brand" />}
      />
      <SettingsShell />

      {isLoading ? (
        <div className="flex min-h-[40vh] flex-col items-center justify-center">
          <LoaderIcon size={22} className="mb-2 animate-spin text-brand" />
          <span className="text-sm text-muted-foreground">Loading repositories…</span>
        </div>
      ) : options.length === 0 ? (
        <div className="rounded-xl border border-border bg-surface-1 px-5 py-10 text-center">
          <span className="mx-auto mb-3 flex h-10 w-10 items-center justify-center rounded-lg bg-brand/10 text-brand">
            <FolderIcon size={20} />
          </span>
          <p className="text-sm font-semibold text-foreground">No repositories connected</p>
          <p className="mt-1 text-xs text-muted-foreground">Connect a GitHub or local repository first, then configure its review policy here.</p>
        </div>
      ) : (
        <div className="space-y-4">
          <div className="flex flex-wrap items-center gap-3 rounded-xl border border-border bg-surface-1/70 p-3 sm:p-4">
            <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-brand/10 text-brand">
              {isLocal ? <HardDriveIcon size={16} /> : <GitBranchIcon size={16} />}
            </span>
            <label className="min-w-0 flex-1">
              <span className="sr-only">Repository</span>
              <select value={selectedId} onChange={(event) => setRepositoryId(event.target.value)} className={inputClass}>
                {options.map((repo) => (
                  <option key={repo.id} value={repo.id}>
                    {repo.full_name}{repo.source_kind === 'local_fs' ? ` (local: ${repo.local_root_label ?? repo.name})` : ''}
                  </option>
                ))}
              </select>
            </label>
            <Pill tone={isLocal ? 'brand' : 'muted'} className="hidden sm:inline-flex">
              {isLocal ? 'Local' : 'GitHub'}
            </Pill>
          </div>
          {selectedId && <PolicyEditor key={selectedId} repositoryId={selectedId} />}
        </div>
      )}
    </div>
  );
}
