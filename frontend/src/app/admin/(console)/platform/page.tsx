'use client';

import { useQuery } from '@tanstack/react-query';
import {
  CheckCircle,
  CircleSlash,
  Database,
  Globe,
  ServerCog,
} from 'lucide-react';
import { adminApi, type AdminCapabilityRead, type AdminPlatform } from '@/lib/api';
import { AdminPage, AdminPanel, AdminSection } from '@/components/admin/page-shell';
import { KpiTile, StatGroup } from '@/components/admin/metrics';
import { AdminLoading, QueryError } from '@/components/admin/states';
import { Pill, toneForStatus } from '@/components/shared/pill';
import { formatDateTime } from '@/components/shared/time-ago';

function CapabilityCard({ capability }: { capability: AdminCapabilityRead }) {
  return (
    <article className="rounded-lg border border-border bg-surface-2/40 p-4">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="flex min-w-0 items-start gap-2.5">
          <span className={`flex h-7 w-7 shrink-0 items-center justify-center rounded-md border ${
            capability.enabled
              ? 'border-success/25 bg-success/10 text-success'
              : 'border-warning/25 bg-warning/10 text-warning'
          }`}>
            {capability.enabled ? <CheckCircle size={14} aria-hidden="true" /> : <CircleSlash size={14} aria-hidden="true" />}
          </span>
          <div className="min-w-0">
            <h3 className="text-sm font-semibold text-foreground">{capability.label}</h3>
            <p className="mt-1 text-xs leading-relaxed text-muted-foreground">
              {capability.description}
            </p>
          </div>
        </div>
        <Pill tone={capability.enabled ? 'success' : 'warning'} dot>
          {capability.enabled ? 'Available' : 'Unavailable'}
        </Pill>
      </div>
      <p className="mt-3 font-mono text-[11px] text-muted-foreground">
        Enforced by: {capability.enforced_by}
      </p>
      {capability.reason && (
        <p className="mt-1 text-xs leading-relaxed text-warning">{capability.reason}</p>
      )}
    </article>
  );
}

function configRows(platform: AdminPlatform): Array<[string, string]> {
  const config = platform.configuration;
  return [
    ['Local repository roots', String(config.local_repo_roots_count)],
    ['Follow symlinks', config.local_repo_follow_symlinks ? 'Yes' : 'No'],
    ['Allow UNC paths', config.local_repo_allow_unc ? 'Yes' : 'No'],
    ['Repository file cap', config.local_repo_max_files.toLocaleString()],
    ['Repository byte cap', config.local_repo_max_bytes.toLocaleString()],
    ['Repository path depth cap', config.local_repo_max_path_depth.toLocaleString()],
    ['Custom endpoint allowlist', config.model_endpoint_allowlist_count.toLocaleString()],
    ['Private endpoints', config.allow_private_model_endpoints ? 'Allowed by policy' : 'Denied by policy'],
    ['Endpoint timeout', `${config.model_endpoint_timeout_s}s`],
    ['Endpoint redirect limit', String(config.model_endpoint_max_redirects)],
    ['GitHub App credentials', config.github_app_configured ? 'Configured' : 'Missing'],
    ['GitHub OAuth credentials', config.github_client_configured ? 'Configured' : 'Missing'],
    ['GitHub webhook secret', config.github_webhook_configured ? 'Configured' : 'Missing'],
    ['Review worker', config.review_worker_enabled ? 'Enabled' : 'Disabled'],
    ['Operation worker', config.operation_worker_enabled ? 'Enabled' : 'Disabled'],
    ['Redis', config.redis_configured ? 'Configured' : 'Not configured'],
  ];
}

export default function AdminPlatformPage() {
  const { data, isPending, isError, refetch } = useQuery({
    queryKey: ['admin', 'platform'],
    queryFn: adminApi.platform,
    retry: 1,
  });

  return (
    <AdminPage
      eyebrow="System"
      title="Platform"
      description="Deployment mode and server-enforced capabilities. These are read-only operator facts; changing them requires environment or infrastructure changes and a restart."
    >
      {isError && !isPending && (
        <QueryError message="Could not load platform capabilities." onRetry={() => refetch()} />
      )}
      {isPending && !isError && <AdminLoading label="Loading platform capabilities…" />}

      {data && (
        <>
          <StatGroup label="Deployment" columns={4}>
            <KpiTile
              label="Mode"
              value={data.deployment_mode.replaceAll('_', ' ')}
              sub={data.allowed_deployment_modes.join(' / ')}
              icon={<Globe size={16} />}
            />
            <KpiTile
              label="Environment"
              value={data.environment}
              sub="APP_ENV"
              icon={<ServerCog size={16} />}
            />
            <KpiTile
              label="Database"
              value={data.database}
              sub="Read-only capability probe"
              icon={<Database size={16} />}
            />
            <KpiTile
              label="Repository sources"
              value={Object.values(data.repository_sources).reduce((sum, value) => sum + value, 0).toLocaleString()}
              sub={Object.entries(data.repository_sources)
                .map(([kind, count]) => `${kind}: ${count.toLocaleString()}`)
                .join(', ') || 'No connected repositories'}
            />
          </StatGroup>

          <AdminSection
            title="Capabilities"
            subtitle="Availability is derived from the same server settings that enforce each capability, not from this page."
          >
            <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
              {data.capabilities.map((capability) => (
                <CapabilityCard key={capability.key} capability={capability} />
              ))}
            </div>
          </AdminSection>

          <div className="grid gap-6 xl:grid-cols-2">
            <AdminSection title="Configuration" subtitle="Secret values and filesystem paths are never displayed.">
              <dl className="divide-y divide-border/70">
                {configRows(data).map(([label, value]) => (
                  <div key={label} className="flex items-baseline justify-between gap-4 py-2.5">
                    <dt className="text-xs text-muted-foreground">{label}</dt>
                    <dd className="text-right text-xs font-medium text-foreground">{value}</dd>
                  </div>
                ))}
              </dl>
            </AdminSection>

            <AdminSection title="Feature controls" subtitle="Per-feature runtime switches live on the Features page.">
              {Object.keys(data.feature_flags).length === 0 ? (
                <p className="text-sm text-muted-foreground">Feature flags are using default-enabled state.</p>
              ) : (
                <ul className="divide-y divide-border/70">
                  {Object.entries(data.feature_flags)
                    .sort(([a], [b]) => a.localeCompare(b))
                    .map(([key, status]) => (
                      <li key={key} className="flex items-center justify-between gap-3 py-2">
                        <span className="font-mono text-xs text-foreground/80">{key}</span>
                        <Pill tone={toneForStatus(status)} dot>{status.replaceAll('_', ' ')}</Pill>
                      </li>
                    ))}
                </ul>
              )}
            </AdminSection>
          </div>

          <AdminPanel className="text-xs leading-relaxed text-muted-foreground">
            <div className="flex flex-wrap items-center gap-2 text-foreground/80">
              <CheckCircle size={15} aria-hidden="true" />
              <span>Server-derived capability report</span>
            </div>
            <p className="mt-1 text-xs text-muted-foreground">Generated {formatDateTime(data.generated_at)}</p>
            <p className="mt-2">
              Owners are responsible for their own repository contents and review settings. This page intentionally
              exposes no local filesystem paths, API keys, provider tokens, repository contents or user-authored
              instructions.
            </p>
            {data.capabilities.some((capability) => capability.enabled) ? (
              <p className="mt-1 flex items-center gap-1.5">
                <CircleSlash size={13} aria-hidden="true" />
                Disabled capabilities are enforced on the backend even if a client calls the API directly.
              </p>
            ) : null}
          </AdminPanel>
        </>
      )}
    </AdminPage>
  );
}
