'use client';

import { useEffect, useState, useRef } from 'react';
import { api, Repository, ApiKey, ModelMetadata, RepoGithubStats, Provider } from '@/lib/api';
import { LoaderIcon } from '@/components/ui/loader-icon';
import { FolderIcon, ClipboardIcon, SettingsIcon } from '@animateicons/react/lucide';
import { Star, AlertTriangle, RefreshCw, CheckCircle2, ShieldAlert, GitFork, CircleDot, Users, ExternalLink } from 'lucide-react';
import { EmptyState } from '@/components/shared/empty-state';
import { ConfigModal } from '@/components/shared/repository-config-modal';
import { PageHeader } from '@/components/shared/page-header';
import { ErrorBanner } from '@/components/shared/error-banner';
import { SkeletonList } from '@/components/shared/skeleton';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useToast } from '@/components/ui/toaster';
import { ProviderIcon } from '@/components/ui/provider-icon';
import { VisibilityBadge } from '@/components/shared/visibility-badge';
import { ActiveReviewBadge } from '@/components/shared/status-badge';

const LANG_COLORS: Record<string, string> = {
  Python: '#3572A5',
  TypeScript: '#2b7489',
  JavaScript: '#f1e05a',
  Go: '#00ADD8',
  Rust: '#dea584',
  Java: '#b07219',
  'C++': '#f34b7d',
  C: '#555555',
  Ruby: '#701516',
  Swift: '#ffac45',
  Kotlin: '#A97BFF',
  PHP: '#4F5D95',
  'C#': '#178600',
  Shell: '#89e051',
  Dart: '#00B4AB',
  Scala: '#c22d40',
};

type IconHandle = { startAnimation: () => void; stopAnimation: () => void };

/*
 * The repository card keeps a white surface in both themes, so its controls are
 * pinned to explicit light-surface colours instead of theme tokens. A semantic
 * token (`bg-surface-3`, `bg-accent`, `bg-foreground`) would resolve to its dark
 * value under `.dark` and leave a dark pill with dark text inside the white
 * card. Both themes therefore render the same resting, hover, pressed, focus and
 * disabled states.
 */
const CARD_SYNC_BUTTON =
  'inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-xs font-medium ' +
  'bg-slate-50 border-slate-200 text-slate-700 cursor-pointer transition-colors ' +
  'hover:bg-slate-100 hover:border-slate-300 hover:text-slate-900 ' +
  'active:bg-slate-200 active:border-slate-300 active:text-slate-900 ' +
  'focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-500/40 ' +
  'focus-visible:ring-offset-1 focus-visible:ring-offset-white ' +
  'disabled:bg-blue-50 disabled:border-blue-200 disabled:text-blue-700 ' +
  'disabled:opacity-100 disabled:cursor-default';

const CARD_ICON_BUTTON =
  'inline-flex items-center justify-center rounded-lg border p-1.5 cursor-pointer ' +
  'bg-slate-50 border-slate-200 text-slate-500 transition-colors ' +
  'hover:bg-slate-100 hover:border-slate-300 hover:text-slate-900 ' +
  'active:bg-slate-200 active:border-slate-300 active:text-slate-900 ' +
  'focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-500/40 ' +
  'focus-visible:ring-offset-1 focus-visible:ring-offset-white ' +
  'disabled:bg-slate-50 disabled:border-slate-200 disabled:text-slate-400 ' +
  'disabled:opacity-100 disabled:cursor-not-allowed';

// Icon colours for the same controls, kept beside the class lists so the card's
// light-surface exception covers every colour it renders.
const CARD_ICON_MUTED = 'text-slate-500';
const CARD_SYNC_IDLE_ICON = 'text-slate-500';
const CARD_SYNC_BUSY_ICON = 'text-blue-600';
const CARD_SYNC_BUSY_LABEL = 'text-blue-700';

/** Completion notice for one background repository sync. `baseline` is the
 *  state object that produced it, used as the identity for one-shot effects. */
type SyncNotice = {
  baseline: { id: string; at: string | null };
  title: string;
  description?: string;
  type: 'error' | 'success';
};

type SyncAllNotice = { baseline: { at: Record<string, string | null> } };

function timeAgo(iso: string | null | undefined): string | null {
  if (!iso) return null;
  const then = new Date(iso).getTime();
  if (Number.isNaN(then)) return null;
  const seconds = Math.max(0, Math.floor((Date.now() - then) / 1000));
  if (seconds < 60) return 'just now';
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes}m ago`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours}h ago`;
  const days = Math.floor(hours / 24);
  return `${days}d ago`;
}

function formatCount(n: number): string {
  if (n >= 1000) return `${(n / 1000).toFixed(1)}k`;
  return String(n);
}

function GithubRepoStats({ repoId }: { repoId: string }) {
  const { data, isLoading } = useQuery<RepoGithubStats>({
    queryKey: ['repo-github-stats', repoId],
    queryFn: () => api.getRepoGithubStats(repoId),
    staleTime: 5 * 60 * 1000, // cache for 5 minutes
    retry: false,
  });

  if (isLoading) {
    return (
      <div className="flex items-center gap-4 text-xs text-muted-foreground animate-pulse">
        {[1,2,3,4].map(i => (
          <div key={i} className="flex items-center gap-1">
            <div className="w-3 h-3 rounded-full bg-muted-foreground/20" />
            <div className="w-6 h-3 rounded bg-muted-foreground/20" />
          </div>
        ))}
      </div>
    );
  }

  if (!data) return null;

  return (
    <div className="flex items-center gap-4 text-xs text-muted-foreground flex-wrap">
      {data.contributors > 0 && (
        <span className="flex items-center gap-1 hover:text-foreground transition-colors" title="Contributors">
          <Users size={13} className="text-muted-foreground" />
          {formatCount(data.contributors)}
        </span>
      )}
      <span className="flex items-center gap-1 hover:text-foreground transition-colors" title="Open Issues">
        <CircleDot size={13} className="text-muted-foreground" />
        {formatCount(data.open_issues)}
      </span>
      <span className="flex items-center gap-1 hover:text-foreground transition-colors" title="Stars">
        <Star size={13} className="text-warning fill-warning/50" />
        {formatCount(data.stars)}
      </span>
      <span className="flex items-center gap-1 hover:text-foreground transition-colors" title="Forks">
        <GitFork size={13} className="text-muted-foreground" />
        {formatCount(data.forks)}
      </span>
      {data.homepage && (
        <a
          href={data.homepage}
          target="_blank"
          rel="noopener noreferrer"
          className="flex items-center gap-1 text-brand/70 hover:text-brand transition-colors"
          title="Homepage"
          onClick={(e) => e.stopPropagation()}
        >
          <ExternalLink size={11} />
          Website
        </a>
      )}
    </div>
  );
}

function GithubRepoAvatar({ repoId, fallbackName }: { repoId: string; fallbackName: string }) {
  const { data } = useQuery<RepoGithubStats>({
    queryKey: ['repo-github-stats', repoId],
    queryFn: () => api.getRepoGithubStats(repoId),
    staleTime: 5 * 60 * 1000,
    retry: false,
  });

  const initials = fallbackName.split('/')[0]?.charAt(0)?.toUpperCase() ?? '?';

  if (!data?.owner_avatar_url) {
    return (
      <div className="w-12 h-12 rounded-xl bg-surface-2 border border-border flex items-center justify-center text-base font-bold text-muted-foreground shrink-0 select-none">
        {initials}
      </div>
    );
  }

  return (
    <div className="w-12 h-12 rounded-xl overflow-hidden border border-border shrink-0">
      {/* eslint-disable-next-line @next/next/no-img-element -- owner avatars are arbitrary GitHub URLs, outside next/image remotePatterns */}
      <img
        src={data.owner_avatar_url}
        alt={`${fallbackName.split('/')[0]} avatar`}
        className="w-full h-full object-cover"
        loading="lazy"
      />
    </div>
  );
}

function RepositoryCard({
  repo,
  syncingRepoId,
  configuringRepoId,
  handleSync,
  onConfigure,
  apiKeys,
}: {
  repo: Repository;
  syncingRepoId: string | null;
  configuringRepoId: string | null;
  handleSync: (id: string) => void;
  onConfigure: (repo: Repository) => void;
  apiKeys: ApiKey[];
}) {
  const folderRef = useRef<IconHandle>(null);
  const reviewsRef = useRef<IconHandle>(null);
  const settingsRef = useRef<IconHandle>(null);

  const removed = repo.status === 'removed';

  const assignedModel = repo.settings?.assigned_model;
  const assignedProvider = repo.settings?.assigned_provider;
  const assignedKeyId = repo.settings?.assigned_key_id;
  const keyObj = apiKeys.find(k => k.id === assignedKeyId);
  const keyLabel = keyObj ? ` (${keyObj.label})` : '';

  const isReviewActive = repo.active_review_status === 'queued' || repo.active_review_status === 'pending' || repo.active_review_status === 'running';

  const [owner, repoName] = repo.full_name.split('/');
  const langColor = repo.language ? (LANG_COLORS[repo.language] ?? '#8b949e') : null;

  // Determine truthful sync status for display
  const syncState = repo.sync_state;
  const lastSyncedAt = repo.last_synced_at;
  const lastSyncCompletedAt = repo.last_sync?.completed_at;
  const syncCompletedAt = syncState?.completed_at ?? lastSyncCompletedAt ?? lastSyncedAt;

  const getSyncStatus = (): { label: string; variant: 'danger' | 'warning' | 'info' | 'success' | 'neutral' } => {
    if (!syncState) {
      if (lastSyncedAt) return { label: `Synced ${timeAgo(lastSyncedAt)}`, variant: 'success' };
      return { label: 'Never Synced', variant: 'neutral' };
    }

    switch (syncState.status) {
      case 'failed': return { label: `Sync Failed: ${syncState.error?.slice(0, 40) ?? 'Unknown error'}`, variant: 'danger' };
      case 'stale': return { label: 'Sync Stale', variant: 'warning' };
      case 'running': return { label: 'Syncing…', variant: 'info' };
      case 'partial': return { label: 'Sync Partial', variant: 'warning' };
      case 'queued': return { label: 'Sync Queued', variant: 'info' };
      case 'success': {
        const prsFound = syncState?.prs_found ?? 0;
        if (prsFound === 0) return { label: `Synced ${timeAgo(syncCompletedAt)} — 0 open PRs`, variant: 'success' };
        return { label: `Synced ${timeAgo(syncCompletedAt)} — ${prsFound} open PRs`, variant: 'success' };
      }
      default: return { label: 'Unknown', variant: 'neutral' };
    }
  };

  const syncStatus = getSyncStatus();

  return (
    <div
      onMouseEnter={() => {
        folderRef.current?.startAnimation();
        reviewsRef.current?.startAnimation();
        settingsRef.current?.startAnimation();
      }}
      onMouseLeave={() => {
        folderRef.current?.stopAnimation();
        reviewsRef.current?.stopAnimation();
        settingsRef.current?.stopAnimation();
      }}
      className={`repo-card-light cursor-target rounded-xl border border-border bg-card hover:border-brand/25 hover:shadow-lg hover:shadow-brand/5 transition-all duration-200 group flex flex-col ${removed ? 'opacity-75 hover:border-border' : ''}`}
    >
      {/* Card Header */}
      <div className="p-5 flex-1 flex flex-col gap-3">
        {/* Top Row: owner avatar + repo name */}
        <div className="flex items-start justify-between gap-3">
          <div className="flex items-center gap-3 min-w-0">
            {!removed && <GithubRepoAvatar repoId={repo.id} fallbackName={repo.full_name} />}
            <div className="min-w-0">
              <div className="flex items-center gap-1.5 flex-wrap">
                <span className="text-xs text-muted-foreground font-mono">{owner}/</span>
                <span className="font-bold text-foreground text-sm leading-tight truncate">{repoName}</span>
              </div>
              <div className="flex items-center gap-1.5 mt-1 flex-wrap">
                <VisibilityBadge repo={repo} />
                {repo.status === 'permission_required' && (
                  <span className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded text-[11px] font-semibold bg-warning/15 text-warning border border-warning/30">
                    <ShieldAlert className="w-2.5 h-2.5" />
                    Permission Required
                  </span>
                )}
                {repo.status === 'installation_suspended' && (
                  <span className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded text-[11px] font-semibold bg-warning/15 text-warning border border-warning/30">
                    Installation Suspended
                  </span>
                )}
                {repo.status === 'installation_inaccessible' && (
                  <span className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded text-[11px] font-semibold bg-red-500/15 text-red-700 border border-red-500/30">
                    Installation Inaccessible
                  </span>
                )}
                <ActiveReviewBadge status={repo.active_review_status} />
              </div>
            </div>
          </div>
          {/* Reviews count badge */}
          <div className="flex items-center gap-1 px-2 py-1 rounded-lg bg-surface-2 border border-border text-xs text-muted-foreground shrink-0" title={`${repo.total_reviews} reviews`}>
            <ClipboardIcon ref={reviewsRef} size={12} isAnimated={false} />
            <span>{repo.total_reviews}</span>
          </div>
        </div>

        {/* Description */}
        {repo.description ? (
          <p className="text-muted-foreground text-xs leading-relaxed line-clamp-2">{repo.description}</p>
        ) : (
          <p className="text-muted-foreground text-xs italic">No description</p>
        )}

        {/* Removed notice */}
        {removed && (
          <span className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-medium bg-muted text-muted-foreground border border-border self-start">
            Removed {timeAgo(repo.removed_at) ?? ''} — history preserved
          </span>
        )}

        {/* Assigned model */}
        {assignedModel && !removed && (
          <span className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-medium bg-brand/8 text-brand border border-brand/20 self-start max-w-full truncate">
            {assignedProvider && <ProviderIcon slug={assignedProvider} size={12} />}
            {assignedProvider && (assignedProvider === 'nvidia' || assignedProvider === 'nvidia_nim' ? 'NVIDIA NIM' : (assignedProvider.charAt(0).toUpperCase() + assignedProvider.slice(1)))}: {assignedModel}{keyLabel}
          </span>
        )}

        {/* GitHub Stats Row */}
        {!removed && <GithubRepoStats repoId={repo.id} />}

        {/* Language + topics row */}
        {repo.language && (
          <div className="flex items-center gap-2">
            <span className="flex items-center gap-1.5 text-xs text-muted-foreground">
              <span
                className="w-3 h-3 rounded-full shrink-0"
                style={{ backgroundColor: langColor ?? '#8b949e' }}
              />
              {repo.language}
            </span>
          </div>
        )}
      </div>

      {/* Card Footer - Revora Controls */}
      {!removed && (
        <div className="flex items-center justify-between px-5 py-3 border-t border-border bg-surface-2/30 rounded-b-xl">
          {/* Left: sync status */}
          <div className="text-xs">
            {syncStatus.variant === 'danger' && (
              <span className="flex items-center gap-1.5 text-error">
                <AlertTriangle className="w-3 h-3" />
                {syncStatus.label}
              </span>
            )}
            {syncStatus.variant === 'warning' && (
              <span className="flex items-center gap-1.5 text-warning">
                <AlertTriangle className="w-3 h-3" />
                {syncStatus.label}
              </span>
            )}
            {syncStatus.variant === 'info' && (
              <span className="flex items-center gap-1.5 text-info">
                <LoaderIcon size={12} className="animate-spin" />
                {syncStatus.label}
              </span>
            )}
            {syncStatus.variant === 'success' && (
              <span className="flex items-center gap-1.5 text-success">
                <CheckCircle2 className="w-3 h-3" />
                {syncStatus.label}
              </span>
            )}
            {syncStatus.variant === 'neutral' && (
              <span className="flex items-center gap-1.5 text-muted-foreground italic">
                <RefreshCw className="w-3 h-3" />
                {syncStatus.label}
              </span>
            )}
          </div>

          {/* Right: Controls */}
          <div className="flex items-center gap-2">
            {/* Active indicator */}
            <div className="flex items-center gap-1.5">
              <div className={`w-1.5 h-1.5 rounded-full ${repo.reviews_enabled ? 'bg-success' : 'bg-muted-foreground'}`} />
              <span className="text-xs text-muted-foreground hidden sm:inline">
                {repo.reviews_enabled ? 'Active' : 'Off'}
              </span>
            </div>

            {/* Configure button */}
            <button
              disabled={configuringRepoId === repo.id || syncingRepoId === repo.id || isReviewActive}
              onClick={() => onConfigure(repo)}
              className={CARD_ICON_BUTTON}
              title={isReviewActive ? `Model configuration is locked while a review is ${repo.active_review_status} on this repository.` : 'Configure model'}
            >
              {configuringRepoId === repo.id ? (
                <LoaderIcon size={14} className={CARD_ICON_MUTED} animate />
              ) : (
                <SettingsIcon ref={settingsRef} size={14} isAnimated={false} />
              )}
            </button>

            {/* Sync button */}
            <button
              disabled={syncingRepoId !== null}
              onClick={() => handleSync(repo.id)}
              className={CARD_SYNC_BUTTON}
            >
              {syncingRepoId === repo.id ? (
                <>
                  <LoaderIcon size={12} className={CARD_SYNC_BUSY_ICON} animate />
                  <span className={CARD_SYNC_BUSY_LABEL}>Syncing...</span>
                </>
              ) : (
                <>
                  <RefreshCw size={12} className={CARD_SYNC_IDLE_ICON} />
                  Sync
                </>
              )}
            </button>
          </div>
        </div>
      )}

      {removed && (
        <div className="px-5 py-3 border-t border-border bg-surface-2/30 rounded-b-xl">
          <span className="text-xs font-medium text-muted-foreground">Not receiving reviews</span>
        </div>
      )}
    </div>
  );
}


export default function RepositoriesPage() {
  const queryClient = useQueryClient();
  const { toast } = useToast();
  
  const [view, setView] = useState<'active' | 'removed'>('active');
  const [syncingRepoId, setSyncingRepoId] = useState<string | null>(null);
  const [configuringRepoId, setConfiguringRepoId] = useState<string | null>(null);
  const [isSyncingAll, setIsSyncingAll] = useState(false);
  const [searchQuery, setSearchQuery] = useState('');
  const [configRepo, setConfigRepo] = useState<Repository | null>(null);
  const [availableModels, setAvailableModels] = useState<Record<string, ModelMetadata[]>>({});
  const [managedProviders, setManagedProviders] = useState<string[]>([]);

  
  const activeQuery = useQuery({
    queryKey: ['repositories', 'active'],
    queryFn: () => api.getRepositories(false),
    refetchInterval: 5000,
  });

  const removedQuery = useQuery({
    queryKey: ['repositories', 'removed'],
    queryFn: () => api.getRepositories(true),
    refetchInterval: 5000,
  });

  const visibleRepos =
    view === 'removed' ? (removedQuery.data ?? []) : (activeQuery.data ?? []);
  const repos = visibleRepos.filter(
    (repo) => repo.source_kind !== 'local_fs',
  );
  const reposLoading = view === 'removed' ? removedQuery.isLoading : activeQuery.isLoading;
  const reposError = view === 'removed' ? removedQuery.error : activeQuery.error;

  const { data: apiKeys = [] } = useQuery({
    queryKey: ['api-keys'],
    queryFn: api.getApiKeys,
  });

  const handleConfigure = async (repo: Repository) => {
    setConfiguringRepoId(repo.id);
    try {
      const [models, providers] = await Promise.all([
        api.getAvailableModels(),
        api.getProviders().catch(() => [] as Provider[]),
      ]);
      setAvailableModels(models);
      setManagedProviders(
        providers
          .filter((p) => p.is_managed)
          .flatMap((p) => [p.name, p.slug].filter(Boolean)),
      );
      setConfigRepo(repo);
    } catch (err) {
      const { response, message } = err as {
        response?: { data?: { detail?: string } };
        message?: string;
      };
      toast({
        title: 'Failed to load models',
        description: response?.data?.detail || message,
        type: 'error',
      });
    } finally {
      setConfiguringRepoId(null);
    }
  };

  const handleSaveConfig = async (config: { assigned_provider?: string; assigned_model?: string; assigned_key_id?: string; reviews_enabled?: boolean; fallback_enabled?: boolean }) => {
    if (!configRepo) return;
    await api.updateRepositoryConfig(configRepo.id, config);
    queryClient.invalidateQueries({ queryKey: ['repositories'] });
    toast({
      title: 'Configuration saved',
      type: 'success',
    });
  };

  // Baseline timestamp captured when a background sync starts; the spinner
  // clears once the polled repository row shows a newer last-synced time.
  const [syncBaseline, setSyncBaseline] = useState<{ id: string; at: string | null } | null>(null);
  // Baselines for a global sync: every visible repository must advance.
  const [syncAllBaseline, setSyncAllBaseline] = useState<{ at: Record<string, string | null> } | null>(null);
  // Derived completion notices for the background syncs (see below). Held in
  // state so the refetch/toast side effects run once per completed sync.
  const [syncNotice, setSyncNotice] = useState<SyncNotice | null>(null);
  const [syncAllNotice, setSyncAllNotice] = useState<SyncAllNotice | null>(null);
  const firedSyncNoticeRef = useRef<SyncNotice | null>(null);
  const firedSyncAllNoticeRef = useRef<SyncAllNotice | null>(null);

  const handleSync = async (id: string) => {
    const repo = (activeQuery.data ?? []).find((r) => r.id === id);
    setSyncingRepoId(id);
    try {
      const result = await api.syncRepository(id);
      setSyncBaseline({ id, at: repo?.last_sync?.completed_at ?? repo?.last_synced_at ?? null });
      if (result.status === 'in_progress') {
        // Duplicate-sync guard fired server-side (double-click / refresh
        // resend): keep the spinner, do not restart the baseline.
        toast({ title: 'Sync already running', description: result.message, type: 'success' });
      } else {
        toast({ title: 'Sync started', description: result.message, type: 'success' });
      }
      queryClient.invalidateQueries({ queryKey: ['repositories'] });
      // Safety net: never leave the spinner stuck if the background pass
      // fails without updating the timestamp.
      setTimeout(() => {
        setSyncingRepoId((current) => (current === id ? null : current));
        setSyncBaseline((current) => (current?.id === id ? null : current));
      }, 180000);
    } catch (err) {
      const { response, message } = err as {
        response?: { data?: { detail?: string } };
        message?: string;
      };
      toast({
        title: 'Sync failed',
        description: response?.data?.detail || message,
        type: 'error',
      });
      setSyncingRepoId(null);
      setSyncBaseline(null);
    }
  };

  // Refresh durability: the backend owns sync state (sync_state per repo).
  // After a browser refresh, React state is gone but the sync continues
  // server-side — re-attach the spinner to the still-running sync instead
  // of showing idle (and never fire a duplicate sync from here). Adjusted
  // during render instead of inside an effect.
  const runningRow = (activeQuery.data ?? []).find((r) => r.sync_state?.status === 'running');
  if (!syncingRepoId && !syncBaseline && runningRow) {
    setSyncingRepoId(runningRow.id);
    setSyncBaseline({
      id: runningRow.id,
      at: runningRow.last_sync?.completed_at ?? runningRow.last_synced_at ?? null,
    });
  }

  // Sync runs in the background: it is complete once the repository row
  // (refetched every 5s) shows a newer last-synced timestamp, or the
  // backend sync_state reaches a terminal status (success/partial/failed).
  // The completion is derived and the state reset happens during render;
  // the side effects (refetch + toast) run once from the effect below.
  const pendingSyncNotice = ((): SyncNotice | null => {
    if (!syncBaseline) return null;
    const repo = (activeQuery.data ?? []).find((r) => r.id === syncBaseline.id);
    if (!repo) return null;
    const current = repo.last_sync?.completed_at ?? repo.last_synced_at ?? null;
    const stateStatus = repo.sync_state?.status ?? null;
    const stateDone = stateStatus === 'success' || stateStatus === 'partial' || stateStatus === 'failed';
    if (!((current && current !== syncBaseline.at) || stateDone)) return null;
    return {
      baseline: syncBaseline,
      title:
        stateStatus === 'failed'
          ? 'Sync failed'
          : stateStatus === 'partial'
            ? 'Sync completed with errors'
            : 'Sync completed',
      description: repo.sync_state?.error ?? undefined,
      type: stateStatus === 'failed' || stateStatus === 'partial' ? 'error' : 'success',
    };
  })();
  if (pendingSyncNotice && syncNotice?.baseline !== pendingSyncNotice.baseline) {
    setSyncNotice(pendingSyncNotice);
    setSyncBaseline(null);
    setSyncingRepoId(null);
  }
  useEffect(() => {
    if (!syncNotice || firedSyncNoticeRef.current === syncNotice) return;
    firedSyncNoticeRef.current = syncNotice;
    queryClient.invalidateQueries({ queryKey: ['repositories'] });
    toast({
      title: syncNotice.title,
      description: syncNotice.description,
      type: syncNotice.type,
    });
  }, [syncNotice, queryClient, toast]);

  const handleSyncAll = async () => {
    const repos = activeQuery.data ?? [];
    const at: Record<string, string | null> = {};
    for (const r of repos) {
      at[r.id] = r.last_sync?.completed_at ?? r.last_synced_at ?? null;
    }
    setSyncAllBaseline({ at });
    setIsSyncingAll(true);
    try {
      const result = await api.syncAllRepositories();
      toast({ title: 'Global sync started', description: result.message, type: 'success' });
      queryClient.invalidateQueries({ queryKey: ['repositories'] });
      // Safety net for the background pass.
      setTimeout(() => {
        setIsSyncingAll(false);
        setSyncAllBaseline(null);
      }, 180000);
    } catch (err) {
      const { response, message } = err as {
        response?: { data?: { detail?: string } };
        message?: string;
      };
      toast({
        title: 'Global sync failed',
        description: response?.data?.detail || message,
        type: 'error',
      });
      setIsSyncingAll(false);
      setSyncAllBaseline(null);
    }
  };

  // Global sync runs in the background: complete once every visible
  // repository row shows a newer last-synced timestamp. Same derived-during-
  // render pattern as the per-repository sync above.
  const syncAllAdvanced = (() => {
    if (!syncAllBaseline) return false;
    // Global sync only covers GitHub repositories. Local repositories are
    // analysed on demand and never advance a sync timestamp, so including
    // them here would keep the progress state stuck until the safety timer.
    const repos = (activeQuery.data ?? []).filter((r) => r.source_kind !== 'local_fs');
    if (repos.length === 0) return false;
    return repos.every((r) => {
      const current = r.last_sync?.completed_at ?? r.last_synced_at ?? null;
      return Boolean(current) && current !== (syncAllBaseline.at[r.id] ?? null);
    });
  })();
  if (syncAllAdvanced && syncAllBaseline && syncAllNotice?.baseline !== syncAllBaseline) {
    setSyncAllNotice({ baseline: syncAllBaseline });
    setSyncAllBaseline(null);
    setIsSyncingAll(false);
  }
  useEffect(() => {
    if (!syncAllNotice || firedSyncAllNoticeRef.current === syncAllNotice) return;
    firedSyncAllNoticeRef.current = syncAllNotice;
    queryClient.invalidateQueries({ queryKey: ['repositories'] });
    toast({ title: 'Global sync completed', type: 'success' });
  }, [syncAllNotice, queryClient, toast]);

  return (
    <div className="w-full max-w-[1200px] mx-auto p-4 md:p-6 lg:p-8">
      <PageHeader
        title="Repositories"
        support="GitHub App repositories and local checkouts connected to this account."
        actions={
          <div className="flex items-center gap-3">
            <button
              onClick={handleSyncAll}
              disabled={isSyncingAll}
              className="flex items-center gap-2 px-4 py-2 bg-brand hover:bg-brand-hover disabled:opacity-50 text-brand-foreground rounded-lg text-sm font-semibold transition-colors cursor-pointer"
            >
              {isSyncingAll ? (
                <>
                  <LoaderIcon size={14} className="text-brand-foreground" animate />
                  Syncing...
                </>
              ) : (
                <>
                  <LoaderIcon size={14} className="text-brand-foreground" />
                  Sync from GitHub
                </>
              )}
            </button>
          </div>
        }
      />

      {reposError && (
        <ErrorBanner
          message="Failed to load repositories."
          action={
            <button
              type="button"
              onClick={() => void activeQuery.refetch()}
              className="cursor-pointer rounded-lg border border-error/30 px-3 py-1.5 text-xs font-medium text-error transition-colors hover:bg-error/10"
            >
              Retry
            </button>
          }
        />
      )}

      {/* Tabs */}
      <div className="mb-6 flex items-center gap-2">
        <button
          onClick={() => setView('active')}
          className={`px-4 py-2 rounded-lg text-sm font-medium transition-colors cursor-pointer ${view === 'active' ? 'bg-brand/8 dark:bg-brand/10 text-brand border border-brand/20' : 'bg-surface-1 border border-border text-muted-foreground hover:text-foreground'}`}
        >
          Active ({activeQuery.data?.length ?? 0})
        </button>
        <button
          onClick={() => setView('removed')}
          className={`px-4 py-2 rounded-lg text-sm font-medium transition-colors cursor-pointer ${view === 'removed' ? 'bg-brand/8 dark:bg-brand/10 text-brand border border-brand/20' : 'bg-surface-1 border border-border text-muted-foreground hover:text-foreground'}`}
        >
          Removed ({removedQuery.data?.length ?? 0})
        </button>
      </div>

      {/* Search Bar */}
      {repos.length > 0 && (
        <div className="mb-6 max-w-md">
          <label htmlFor="repo-search" className="sr-only">Search repositories</label>
          <input
            id="repo-search"
            type="text"
            placeholder="Search repositories by name, description, or language..."
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
            className="w-full h-10 px-4 py-2 bg-surface-1 border border-border rounded-lg text-sm text-foreground placeholder:text-muted-foreground focus:outline-none focus:ring-2 focus:ring-brand/40 focus:border-brand/60 transition-colors"
          />
        </div>
      )}

      {reposLoading ? (
        <SkeletonList count={2} height="h-28" />
      ) : repos.length === 0 ? (
        view === 'removed' ? (
          <EmptyState
            icon={<FolderIcon size={32} />}
            title="No removed repositories"
            description="Repositories removed from Revora appear here with their full review history preserved."
          />
        ) : (
          <EmptyState
            icon={<FolderIcon size={32} />}
            title="No repositories connected"
            description="Install the Revora GitHub App and select repositories to start getting AI code reviews."
            action={
              <a
                href="https://github.com/apps"
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex items-center gap-2 px-5 py-2.5 bg-brand-solid hover:bg-brand-solid-hover text-brand-foreground rounded-lg text-sm font-medium transition-colors"
              >
                Install GitHub App
              </a>
            }
          />
        )
      ) : (
        (() => {
          const filteredRepos = repos.filter((repo) => {
            const query = searchQuery.toLowerCase();
            const name = (repo.name || '').toLowerCase();
            const fullName = (repo.full_name || '').toLowerCase();
            const desc = (repo.description || '').toLowerCase();
            const lang = (repo.language || '').toLowerCase();
            return name.includes(query) || fullName.includes(query) || desc.includes(query) || lang.includes(query);
          });

          if (filteredRepos.length === 0) {
            return (
              <EmptyState
                icon={<FolderIcon size={32} />}
                title="No matching repositories"
                description="Try adjusting your search terms."
              />
            );
          }

          return (
            <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
              {filteredRepos.map((repo) => (
                <RepositoryCard
                  key={repo.id}
                  repo={repo}
                  syncingRepoId={syncingRepoId}
                  configuringRepoId={configuringRepoId}
                  handleSync={handleSync}
                  onConfigure={handleConfigure}
                  apiKeys={apiKeys}
                />
              ))}
            </div>
          );
        })()
      )}

      {/* Config Modal */}
      {configRepo && (
        <ConfigModal
          repo={configRepo}
          availableModels={availableModels}
          apiKeys={apiKeys}
          managedProviders={managedProviders}
          onClose={() => setConfigRepo(null)}
          onSave={handleSaveConfig}
        />
      )}
    </div>
  );
}
