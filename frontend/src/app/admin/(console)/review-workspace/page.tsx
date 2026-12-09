'use client';

import { useQuery } from '@tanstack/react-query';
import {
  Bot,
  ClipboardCheck,
  MessageSquare,
  ShieldCheck,
  Sparkles,
  BookOpen,
} from 'lucide-react';
import { adminApi, type AdminReviewWorkspace } from '@/lib/api';
import { AdminPage, AdminSection } from '@/components/admin/page-shell';
import {
  DistributionBar,
  KpiTile,
  MeterRow,
  StatGroup,
} from '@/components/admin/metrics';
import { AdminLoading, QueryError } from '@/components/admin/states';
import { Pill, toneForStatus } from '@/components/shared/pill';
import { formatDateTime } from '@/components/shared/time-ago';

function countMap(items: Record<string, number>): Record<string, number> {
  return Object.fromEntries(
    Object.entries(items).sort(([a], [b]) => a.localeCompare(b)),
  );
}

function totalCount(items: Record<string, number>): number {
  return Object.values(items).reduce((sum, value) => sum + value, 0);
}

function humanize(value: string): string {
  const words = value.replaceAll('_', ' ').toLowerCase();
  return words.charAt(0).toUpperCase() + words.slice(1);
}

function CatalogSection({
  label,
  rows,
  data,
}: {
  label: string;
  rows: AdminReviewWorkspace['catalog']['agents'];
  data: Record<string, number>;
}) {
  return (
    <AdminSection
      title={label}
      subtitle={`${rows.length} built-in options. Usage counts are aggregate across enabled repository policies.`}
    >
      <ul className="space-y-3">
        {rows.map((row) => (
          <li key={row.id}>
            <MeterRow
              label={row.label}
              secondary={row.description}
              value={data[row.id] ?? 0}
              max={Math.max(1, ...Object.values(data))}
              tone="brand"
            />
          </li>
        ))}
      </ul>
    </AdminSection>
  );
}

export default function AdminReviewWorkspacePage() {
  const { data, isPending, isError, refetch } = useQuery({
    queryKey: ['admin', 'review-workspace'],
    queryFn: adminApi.reviewWorkspace,
    retry: 1,
  });

  return (
    <AdminPage
      eyebrow="Monitor"
      title="Review workspace"
      description="Aggregate review, policy and feedback telemetry. Repository contents, local paths, custom instructions and individual feedback stay private to their owners."
    >
      {isError && !isPending && (
        <QueryError message="Could not load review workspace telemetry." onRetry={() => refetch()} />
      )}
      {isPending && !isError && <AdminLoading label="Loading review workspace telemetry…" />}

      {data && (
        <>
          <StatGroup label="Workspace totals" columns={4}>
            <KpiTile
              label="Reviews"
              value={data.reviews_total.toLocaleString()}
              sub="Logical reviews across all sources"
              icon={<ClipboardCheck size={16} />}
            />
            <KpiTile
              label="Policies configured"
              value={data.repositories_with_policies.toLocaleString()}
              sub="Repositories with an explicit review policy"
              icon={<ShieldCheck size={16} />}
            />
            <KpiTile
              label="Feedback verdicts"
              value={data.feedback_total.toLocaleString()}
              sub="Owner feedback on review findings"
              icon={<MessageSquare size={16} />}
            />
            <KpiTile
              label="Review feature"
              value={humanize(data.review_feature_status)}
              sub={data.review_feature_message ?? 'Enforced by the shared feature-flag middleware'}
              icon={<Sparkles size={16} />}
              unavailable={data.review_feature_status !== 'enabled'}
            />
          </StatGroup>

          <div className="grid gap-6 xl:grid-cols-2">
            <AdminSection title="Reviews by status" subtitle="All recorded reviews across GitHub and local sources.">
              {totalCount(data.reviews_by_status) === 0 ? (
                <p className="text-sm text-muted-foreground">No reviews recorded.</p>
              ) : (
                <DistributionBar
                  items={Object.entries(countMap(data.reviews_by_status)).map(([key, value], index) => ({
                    key,
                    label: key,
                    value,
                    tone: (['brand', 'success', 'warning', 'info', 'muted', 'error'] as const)[index % 6],
                  }))}
                />
              )}
            </AdminSection>

            <AdminSection title="Reviews enabled by source" subtitle="Active sources with reviews enabled; no source paths or account credentials.">
              {Object.keys(data.reviews_enabled_by_source).length === 0 ? (
                <p className="text-sm text-muted-foreground">No active repository sources.</p>
              ) : (
                <ul className="divide-y divide-border/70">
                  {Object.entries(countMap(data.reviews_enabled_by_source)).map(([key, value]) => (
                    <li key={key} className="flex items-center justify-between gap-3 py-2.5 text-sm">
                      <span className="font-mono text-xs text-foreground/80">{key}</span>
                      <span className="admin-figure font-semibold text-foreground">{value.toLocaleString()}</span>
                    </li>
                  ))}
                </ul>
              )}
            </AdminSection>
          </div>

          <div className="grid gap-6 xl:grid-cols-3">
            <AdminSection title="Policies by persona" subtitle="How owners configure their review reviewer.">
              {Object.keys(data.policies_by_persona).length === 0 ? (
                <p className="text-sm text-muted-foreground">No explicit policies yet.</p>
              ) : (
                <ul className="space-y-3">
                  {Object.entries(countMap(data.policies_by_persona)).map(([persona, count]) => (
                    <li key={persona}>
                      <MeterRow
                        label={humanize(persona)}
                        value={count}
                        max={Math.max(1, ...Object.values(data.policies_by_persona))}
                        tone="brand"
                      />
                    </li>
                  ))}
                </ul>
              )}
            </AdminSection>

            <AdminSection title="Policies by strictness" subtitle="Strictness distribution across configured repositories.">
              {Object.keys(data.policies_by_strictness).length === 0 ? (
                <p className="text-sm text-muted-foreground">No explicit policies yet.</p>
              ) : (
                <ul className="space-y-3">
                  {Object.entries(countMap(data.policies_by_strictness)).map(([strictness, count]) => (
                    <li key={strictness}>
                      <MeterRow
                        label={humanize(strictness)}
                        value={count}
                        max={Math.max(1, ...Object.values(data.policies_by_strictness))}
                        tone="info"
                      />
                    </li>
                  ))}
                </ul>
              )}
            </AdminSection>

            <AdminSection title="Feedback verdicts" subtitle="Accepted, rejected and dismissed findings (aggregate).">
              {Object.keys(data.feedback_by_verdict).length === 0 ? (
                <p className="text-sm text-muted-foreground">No feedback recorded.</p>
              ) : (
                <ul className="space-y-3">
                  {Object.entries(countMap(data.feedback_by_verdict)).map(([verdict, count]) => (
                    <li key={verdict}>
                      <MeterRow
                        label={humanize(verdict)}
                        value={count}
                        max={Math.max(1, ...Object.values(data.feedback_by_verdict))}
                        tone={verdict === 'accepted' ? 'success' : verdict === 'rejected' ? 'error' : 'muted'}
                      />
                    </li>
                  ))}
                </ul>
              )}
            </AdminSection>
          </div>

          <div className="grid gap-6 xl:grid-cols-2">
            <CatalogSection label="Agents" rows={data.catalog.agents} data={data.agent_usage_counts} />
            <CatalogSection label="Skills" rows={data.catalog.skills} data={data.skill_usage_counts} />
          </div>

          <AdminSection
            title="Policy catalog"
            subtitle="Built-in review lenses and categories. This is a static catalog, not repository content."
          >
            <div className="grid gap-3 md:grid-cols-2">
              <div className="rounded-lg border border-border bg-surface-2/40 p-3">
                <p className="admin-label">Personas</p>
                <div className="mt-2 flex flex-wrap gap-1.5">
                  {data.catalog.personas.map((persona) => (
                    <Pill key={persona.id} tone="brand">{persona.label}</Pill>
                  ))}
                </div>
              </div>
              <div className="rounded-lg border border-border bg-surface-2/40 p-3">
                <p className="admin-label">Categories</p>
                <div className="mt-2 flex flex-wrap gap-1.5">
                  {data.catalog.categories.map((category) => (
                    <Pill key={category} tone="muted">{humanize(category)}</Pill>
                  ))}
                </div>
              </div>
            </div>
            <p className="mt-3 flex items-start gap-2 text-xs leading-relaxed text-muted-foreground">
              <BookOpen size={14} className="mt-0.5 shrink-0" aria-hidden="true" />
              <span>
                Repository owners can edit their policy on the Review policy settings page. Admins can inspect
                aggregate usage here but cannot impersonate an owner or read owner-authored instructions.
              </span>
            </p>
          </AdminSection>

          <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-border bg-surface-1 px-4 py-3 text-xs text-muted-foreground">
            <span className="flex items-center gap-2">
              <Bot size={14} aria-hidden="true" />
              Aggregate telemetry only
            </span>
            <span>Generated {formatDateTime(data.generated_at)}</span>
            <Pill tone={toneForStatus(data.review_feature_status)} dot>
              {humanize(data.review_feature_status)}
            </Pill>
          </div>
        </>
      )}
    </AdminPage>
  );
}
