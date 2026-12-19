'use client';

import { useRef, useState } from 'react';
import { useRouter } from 'next/navigation';
import {
  api,
  ApiKey,
  ModelMetadata,
  Provider,
  Repository,
} from '@/lib/api';
import { LoaderIcon } from '@/components/ui/loader-icon';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useToast } from '@/components/ui/toaster';
import { PageHeader } from '@/components/shared/page-header';
import { EmptyState } from '@/components/shared/empty-state';
import { ErrorBanner } from '@/components/shared/error-banner';
import { SkeletonList } from '@/components/shared/skeleton';
import {
  ConfigModal,
  RepositoryConfig,
} from '@/components/shared/repository-config-modal';
import { ProviderIcon } from '@/components/ui/provider-icon';
import { usePlatformFeatures, featureState } from '@/lib/use-platform-features';
import { FolderIcon, SettingsIcon } from '@animateicons/react/lucide';
import { control } from '@/lib/control-styles';
import { LocalFolderBrowserModal } from '@/components/shared/local-folder-browser-modal';
import { RepositoryIdentity } from '@/components/shared/repository-identity';
import { parseGithubRemote } from '@/lib/git-explorer';
import { ActiveReviewBadge } from '@/components/shared/status-badge';
import {
  Activity,
  AlertTriangle,
  ExternalLink,
  FolderGit2,
  FolderOpen,
  GitBranch,
  GitCommit,
  RefreshCw,
  ShieldCheck,
  Terminal,
  Trash2,
  X,
} from 'lucide-react';

// One shared hierarchy for every control in the card, so default, hover,
// active and disabled states resolve identically in light and dark themes.
const LOCAL_PRIMARY_BUTTON = control('primary', 'sm');
const LOCAL_OUTLINE_BUTTON = control('outline', 'sm');
const LOCAL_DESTRUCTIVE_BUTTON = control('danger', 'sm');
const LOCAL_ICON_BUTTON = control('outline', 'icon');
const LOCAL_REFRESH_BUTTON = control('outline', 'sm');

type SortMode = 'name' | 'updated';
type LocalRepoAction =
  | 'analyze'
  | 'refresh'
  | 'verify'
  | 'disconnect'
  | 'configure'
  | 'open';
type IconHandle = { startAnimation: () => void; stopAnimation: () => void };

function shortCommit(commit: string | null | undefined): string {
  if (!commit) return '—';
  return commit.length > 7 ? `${commit.slice(0, 7)}…` : commit;
}

function LocalRepoCard({
  repo,
  apiKeys,
  isActionLoading,
  onRunAction,
  onConfigure,
  onReview,
  onView,
}: {
  repo: Repository;
  apiKeys: ApiKey[];
  isActionLoading: (repoId: string, action: LocalRepoAction) => boolean;
  onRunAction: (
    repoId: string,
    action: LocalRepoAction,
    fn: () => Promise<void>,
  ) => Promise<void>;
  onConfigure: (repo: Repository) => void;
  onReview: (repoId: string) => void;
  onView?: (repoId: string) => void;
}) {
  const queryClient = useQueryClient();
  const { toast } = useToast();
  const settingsRef = useRef<IconHandle>(null);

  const { data: gitInfo, refetch: refetchGit } = useQuery({
    queryKey: ['local-repo-git', repo.id],
    queryFn: () => api.getLocalRepoGit(repo.id),
    staleTime: 30_000,
    retry: false,
  });

  // The verified identity wins; otherwise the origin remote is still an
  // authoritative owner/repo source (a private repository has no anonymous
  // identity, and a root-folder label is not a GitHub login).
  const remote = parseGithubRemote(gitInfo?.origin);
  const owner = gitInfo?.github?.owner || remote?.owner || repo.root_label || 'local';
  const repoName = gitInfo?.github?.repo || remote?.repo || repo.name;
  const identity = gitInfo?.github
    ? `${gitInfo.github.owner}/${gitInfo.github.repo}`
    : remote
      ? `${remote.owner}/${remote.repo}`
      : repo.name;

  const assignedModel = repo.settings?.assigned_model;
  const assignedProvider = repo.settings?.assigned_provider;
  const assignedKeyId = repo.settings?.assigned_key_id;
  const keyObj = apiKeys.find((k) => k.id === assignedKeyId);
  const keyLabel = keyObj ? ` (${keyObj.label})` : '';

  const healthConfigured = Boolean(gitInfo?.health_check?.url);
  const devVerified = gitInfo?.health_check?.last_ok === true;

  const isReviewActive =
    repo.active_review_status === 'queued' ||
    repo.active_review_status === 'pending' ||
    repo.active_review_status === 'running';

  const isRefreshing = isActionLoading(repo.id, 'refresh');
  const isVerifying = isActionLoading(repo.id, 'verify');
  const isDisconnecting = isActionLoading(repo.id, 'disconnect');
  const isConfiguring = isActionLoading(repo.id, 'configure');
  const isOpening = isActionLoading(repo.id, 'open');

  const handleVerifyHealth = () =>
    void onRunAction(repo.id, 'verify', async () => {
      try {
        await api.verifyLocalRepoHealth(repo.id);
        await Promise.all([
          queryClient.invalidateQueries({ queryKey: ['local-repositories'] }),
          queryClient.invalidateQueries({
            queryKey: ['local-repo-git', repo.id],
          }),
        ]);
        toast({ title: 'Health check completed', type: 'success' });
      } catch (err) {
        const { response, message } = err as {
          response?: { data?: { detail?: string } };
          message?: string;
        };
        toast({
          title: 'Health check failed',
          description:
            response?.data?.detail || message || 'Health check failed.',
          type: 'error',
        });
      }
    });

  const handleRefresh = () =>
    void onRunAction(repo.id, 'refresh', async () => {
      try {
        // Re-verify the GitHub remote (visibility + identity) instead of
        // re-reading the cached value, then refresh the repository row.
        await api.getLocalRepoGit(repo.id, { refresh: true });
        await Promise.all([
          refetchGit(),
          queryClient.invalidateQueries({ queryKey: ['local-repositories'] }),
        ]);
        toast({ title: 'Repository metadata refreshed', type: 'success' });
      } catch (err) {
        const { response, message } = err as {
          response?: { data?: { detail?: string } };
          message?: string;
        };
        toast({
          title: 'Refresh failed',
          description: response?.data?.detail || message || 'Refresh failed.',
          type: 'error',
        });
      }
    });

  const handleDisconnect = () => {
    if (isDisconnecting) return;
    if (
      !window.confirm(
        'Disconnect this local repository? Its history is preserved.',
      )
    ) {
      return;
    }
    void onRunAction(repo.id, 'disconnect', async () => {
      try {
        await api.disconnectLocalRepository(repo.id);
        await queryClient.invalidateQueries({
          queryKey: ['local-repositories'],
        });
        toast({ title: 'Repository disconnected', type: 'success' });
      } catch (err) {
        const { response, message } = err as {
          response?: { data?: { detail?: string } };
          message?: string;
        };
        toast({
          title: 'Disconnect failed',
          description:
            response?.data?.detail || message || 'Disconnect failed.',
          type: 'error',
        });
      }
    });
  };

  return (
    <div
      onMouseEnter={() => {
        settingsRef.current?.startAnimation();
      }}
      onMouseLeave={() => {
        settingsRef.current?.stopAnimation();
      }}
      className="cursor-target repo-card-light group flex flex-col rounded-xl border border-border bg-card shadow-sm hover:border-brand/30 hover:shadow-lg hover:shadow-brand/5"
    >
      {/* Card Body */}
      <div className="p-5 flex-1 flex flex-col gap-3">
        {/* Identity: same avatar, `owner / repo` heading and pills as the
            details hero and the analysis workspace. */}
        <RepositoryIdentity
          owner={owner}
          name={repoName}
          identity={identity}
          githubAvatarUrl={gitInfo?.github?.avatar_url}
          isLocal
          hasGithub={Boolean(gitInfo?.github)}
          visibility={
            (gitInfo?.visibility as string | undefined) ??
            (repo.visibility as string | undefined)
          }
          isPrivate={gitInfo?.is_private ?? repo.is_private ?? null}
          fileCount={repo.file_count}
          headingLevel="h3"
          titleClassName="text-sm leading-tight"
          avatarSize="card"
        >
          {isReviewActive ? (
            <div className="mt-1.5">
              <ActiveReviewBadge status={repo.active_review_status} />
            </div>
          ) : null}
        </RepositoryIdentity>

        {/* Description */}
        {repo.description ? (
          <p className="text-muted-foreground text-xs leading-relaxed line-clamp-2">
            {repo.description}
          </p>
        ) : (
          <p className="text-muted-foreground text-xs italic">
            {repo.root_label
              ? `Local checkout in ${repo.root_label}`
              : 'Local repository checkout'}
          </p>
        )}

        {/* Assigned AI Model Pill */}
        {assignedModel && (
          <span className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-medium bg-brand/10 text-brand-hover border border-brand/20 self-start max-w-full truncate">
            {assignedProvider && (
              <ProviderIcon slug={assignedProvider} size={12} />
            )}
            {assignedProvider &&
              (assignedProvider === 'nvidia' ||
              assignedProvider === 'nvidia_nim'
                ? 'NVIDIA NIM'
                : assignedProvider.charAt(0).toUpperCase() +
                  assignedProvider.slice(1))}
            : {assignedModel}
            {keyLabel}
          </span>
        )}

        {/* Git & Runtime Metadata Row */}
        <div className="flex items-center gap-x-4 gap-y-1.5 text-xs text-muted-foreground flex-wrap">
          <span
            className="flex items-center gap-1 hover:text-foreground transition-colors"
            title="Branch"
          >
            <GitBranch size={13} />
            {gitInfo?.branch ?? 'unknown'}
          </span>
          <span
            className="flex items-center gap-1 font-mono hover:text-foreground transition-colors"
            title="Latest commit"
          >
            <GitCommit size={13} />
            {shortCommit(gitInfo?.latest_commit)}
          </span>
          <span
            className="flex items-center gap-1 hover:text-foreground transition-colors"
            title="Git working tree status"
          >
            <span
              className={`w-2 h-2 rounded-full ${
                gitInfo?.status === 'clean'
                  ? 'bg-success'
                  : gitInfo?.status === 'dirty'
                    ? 'bg-warning'
                    : 'bg-muted-foreground/40'
              }`}
            />
            {gitInfo?.status ?? 'unknown'}
          </span>
          <span
            className="flex items-center gap-1 hover:text-foreground transition-colors"
            title="Local app verification status"
          >
            <Activity size={13} />
            {devVerified ? 'Running locally — verified' : 'Not verified'}
          </span>
        </div>

        {/* Action Buttons Row */}
        <div className="flex flex-wrap items-center gap-2 pt-1">
          <button
            type="button"
            disabled={isOpening || isDisconnecting}
            onClick={() => onReview(repo.id)}
            className={LOCAL_PRIMARY_BUTTON}
            data-reviews
            title="Open this repository's review history and start a review"
          >
            {isOpening ? (
              <>
                <LoaderIcon size={12} animate />
                Opening...
              </>
            ) : (
              <>
                <ExternalLink size={12} />
                Reviews
              </>
            )}
          </button>

          <button
            type="button"
            disabled={!healthConfigured || isVerifying || isDisconnecting}
            onClick={handleVerifyHealth}
            title={
              healthConfigured
                ? 'Verify the configured local application health check'
                : 'No health check URL configured'
            }
            className={LOCAL_OUTLINE_BUTTON}
          >
            {isVerifying ? (
              <>
                <LoaderIcon size={12} animate />
                Verifying...
              </>
            ) : (
              <>
                <ShieldCheck size={12} />
                Verify local app
              </>
            )}
          </button>

          {onView ? (
            <button
              type="button"
              onClick={() => onView(repo.id)}
              className={LOCAL_OUTLINE_BUTTON}
            >
              <FolderIcon size={12} />
              Details
            </button>
          ) : null}

          <button
            type="button"
            disabled={isDisconnecting}
            onClick={handleDisconnect}
            className={LOCAL_DESTRUCTIVE_BUTTON}
          >
            {isDisconnecting ? (
              <>
                <LoaderIcon size={12} animate />
                Disconnecting...
              </>
            ) : (
              <>
                <Trash2 size={12} />
                Disconnect
              </>
            )}
          </button>
        </div>
      </div>

      {/* Card Footer — Matches /repositories */}
      <div className="flex items-center justify-between px-5 py-3 border-t border-border bg-surface-2/30 rounded-b-xl">
        {/* Left: checkout facts */}
        <div className="flex items-center gap-1.5 text-xs text-muted-foreground">
          <GitBranch className="w-3 h-3" />
          {gitInfo?.branch ?? 'Local checkout'}
        </div>

        {/* Right: Controls */}
        <div className="flex items-center gap-2">
          {/* Active indicator */}
          <div className="flex items-center gap-1.5">
            <div
              className={`w-1.5 h-1.5 rounded-full ${
                repo.reviews_enabled ? 'bg-success' : 'bg-muted-foreground'
              }`}
            />
            <span className="text-xs text-muted-foreground hidden sm:inline">
              {repo.reviews_enabled ? 'Active' : 'Off'}
            </span>
          </div>

          {/* Configure model gear button */}
          <button
            type="button"
            disabled={isConfiguring || isDisconnecting}
            onClick={() => onConfigure(repo)}
            className={LOCAL_ICON_BUTTON}
            title="Configure model"
          >
            {isConfiguring ? (
              <LoaderIcon size={14} animate />
            ) : (
              <SettingsIcon ref={settingsRef} size={14} isAnimated={false} />
            )}
          </button>

          {/* Refresh button */}
          <button
            type="button"
            disabled={isRefreshing || isDisconnecting}
            onClick={handleRefresh}
            title="Refresh git metadata"
            className={LOCAL_REFRESH_BUTTON}
          >
            {isRefreshing ? (
              <>
                <LoaderIcon size={12} animate />
                Refreshing...
              </>
            ) : (
              <>
                <RefreshCw size={12} />
                Refresh
              </>
            )}
          </button>
        </div>
      </div>
    </div>
  );
}

export default function LocalRepositoriesPage() {
  const router = useRouter();
  const queryClient = useQueryClient();
  const { toast } = useToast();
  const { data: features } = usePlatformFeatures();
  const localFeature = featureState(features, 'local_repositories');
  const localReposEnabled = localFeature.status === 'enabled';

  const [localPath, setLocalPath] = useState('');
  const [localLabel, setLocalLabel] = useState('');
  const [localFormError, setLocalFormError] = useState<string | null>(null);
  const [registeringLocal, setRegisteringLocal] = useState(false);
  const [browserOpen, setBrowserOpen] = useState(false);
  const [browserRoot, setBrowserRoot] = useState<string | null>(null);
  const [searchQuery, setSearchQuery] = useState('');
  const [sortBy, setSortBy] = useState<SortMode>('name');

  const [loadingActions, setLoadingActions] = useState<Record<string, boolean>>(
    {},
  );
  const inFlightRef = useRef<Set<string>>(new Set());

  const [configRepo, setConfigRepo] = useState<Repository | null>(null);
  const [availableModels, setAvailableModels] = useState<
    Record<string, ModelMetadata[]>
  >({});
  const [managedProviders, setManagedProviders] = useState<string[]>([]);

  const {
    data: localRepos = [],
    isLoading: localReposLoading,
    error: localReposError,
    refetch: refetchLocalRepos,
  } = useQuery({
    queryKey: ['local-repositories'],
    queryFn: api.getLocalRepositories,
    // Poll while any card has a live run so the card settles to "Analyzed just
    // now" on its own; idle workspaces make no repeated requests.
    refetchInterval: (query) => {
      const rows = (query.state.data as Repository[] | undefined) ?? [];
      const hasActiveReview = rows.some(
        (repo) =>
          repo.active_review_status === 'queued' ||
          repo.active_review_status === 'pending' ||
          repo.active_review_status === 'running',
      );
      return hasActiveReview ? 5000 : false;
    },
  });

  const { data: apiKeys = [] } = useQuery({
    queryKey: ['api-keys'],
    queryFn: api.getApiKeys,
  });

  // Configured host roots power the quick-browse pills. Read-only, and only
  // requested when this host capability is actually enabled.
  const rootsQuery = useQuery({
    queryKey: ['local-browse-roots'],
    queryFn: () => api.browseLocalDirectories(),
    enabled: localReposEnabled,
    staleTime: 60_000,
    retry: false,
  });
  const quickRoots = rootsQuery.data?.roots ?? [];

  const openBrowser = (rootPath: string | null) => {
    setBrowserRoot(rootPath);
    setBrowserOpen(true);
  };

  const handleFolderSelected = ({ path, name }: { path: string; name: string }) => {
    setLocalPath(path);
    // Only fill a label the user has not written themselves.
    if (!localLabel.trim()) setLocalLabel(name);
    setLocalFormError(null);
  };

  const isActionLoading = (repoId: string, action: LocalRepoAction) =>
    Boolean(loadingActions[`${repoId}:${action}`]);

  const runAction = async (
    repoId: string,
    action: LocalRepoAction,
    fn: () => Promise<void>,
  ) => {
    const key = `${repoId}:${action}`;
    if (inFlightRef.current.has(key)) return;
    inFlightRef.current.add(key);
    setLoadingActions((prev) => ({ ...prev, [key]: true }));
    try {
      await fn();
    } finally {
      inFlightRef.current.delete(key);
      setLoadingActions((prev) => {
        if (!prev[key]) return prev;
        const next = { ...prev };
        delete next[key];
        return next;
      });
    }
  };

  const handleRegisterLocal = async (e: React.FormEvent) => {
    e.preventDefault();
    if (registeringLocal || inFlightRef.current.has('__connect__')) return;
    setLocalFormError(null);
    if (!localPath.trim()) {
      setLocalFormError('Enter an absolute path inside an allowed root.');
      return;
    }
    inFlightRef.current.add('__connect__');
    setRegisteringLocal(true);
    try {
      await api.registerLocalRepository({
        path: localPath.trim(),
        label: localLabel.trim() || null,
      });
      setLocalPath('');
      setLocalLabel('');
      await queryClient.invalidateQueries({ queryKey: ['local-repositories'] });
      toast({ title: 'Local repository connected', type: 'success' });
    } catch (err) {
      const { response, message } = err as {
        response?: { data?: { detail?: string } };
        message?: string;
      };
      const detail =
        response?.data?.detail ||
        message ||
        'Could not connect the local repository.';
      setLocalFormError(detail);
    } finally {
      inFlightRef.current.delete('__connect__');
      setRegisteringLocal(false);
    }
  };

  const handleConfigure = (repo: Repository) =>
    void runAction(repo.id, 'configure', async () => {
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
      }
    });

  const handleSaveConfig = async (config: RepositoryConfig) => {
    if (!configRepo) return;
    await api.updateRepositoryConfig(configRepo.id, config);
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: ['local-repositories'] }),
      queryClient.invalidateQueries({ queryKey: ['repositories'] }),
    ]);
    toast({
      title: 'Configuration saved',
      type: 'success',
    });
  };

  // The repository Reviews page owns history and starts the review dialog.
  const handleOpenReview = (repoId: string) =>
    void runAction(repoId, 'open', async () => {
      router.push(`/local-repositories/${repoId}/reviews`);
    });

  const visibleRepos = (localRepos ?? []).filter((repo) => {
    const q = searchQuery.trim().toLowerCase();
    return (
      !q ||
      repo.name.toLowerCase().includes(q) ||
      (repo.full_name ?? '').toLowerCase().includes(q)
    );
  });

  const sortedRepos = [...visibleRepos].sort((a, b) => {
    if (sortBy === 'name') return a.name.localeCompare(b.name);
    return (b.last_reviewed_at ?? '').localeCompare(a.last_reviewed_at ?? '');
  });


  return (
    <div className="w-full max-w-[1200px] mx-auto p-4 md:p-6 lg:p-8 space-y-6">
      {/* isolate + z-index: the header sits above the ambient dot grid, so its
          support line is never overlapped by a decorative layer. */}
      <div className="relative isolate z-10">
        <PageHeader
          title="Local Repositories"
          support="Review changes in a checkout on this host — nothing is pushed."
          icon={
            <span className="rounded-full border border-border bg-surface-2 px-2 py-0.5 text-[11px] font-semibold uppercase tracking-wide text-muted-foreground">
              This host only
            </span>
          }
        />
      </div>

      {localReposError && (
        <ErrorBanner
          message="Failed to load local repositories."
          action={
            <button
              type="button"
              onClick={() => void refetchLocalRepos()}
              className="cursor-pointer rounded-lg border border-error/30 px-3 py-1.5 text-xs font-medium text-error transition-colors hover:bg-error/10"
            >
              Retry
            </button>
          }
        />
      )}

      {localReposEnabled ? (
        <>
          <section
            data-connect-card
            className="rounded-2xl border border-border bg-card p-5 shadow-sm md:p-6"
          >
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div className="flex min-w-0 items-start gap-3">
                <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg bg-brand/10 text-brand">
                  <FolderGit2 size={18} />
                </span>
                <div className="min-w-0">
                  <h2 className="font-heading text-base font-semibold tracking-tight text-foreground">
                    Connect Local Repository
                  </h2>
                  <p className="mt-0.5 max-w-[62ch] text-xs leading-relaxed text-muted-foreground">
                    Connect a read-only local checkout on this host for repository
                    intelligence and code review.
                  </p>
                </div>
              </div>
              <span className="inline-flex items-center gap-1.5 whitespace-nowrap rounded-full border border-border bg-muted/60 px-2.5 py-1 font-mono text-[10px] font-medium uppercase tracking-wide text-foreground/70">
                <ShieldCheck size={11} aria-hidden="true" />
                Host filesystem · read-only
              </span>
            </div>

            <form
              onSubmit={handleRegisterLocal}
              className="mt-5 grid gap-3 lg:grid-cols-[minmax(0,1fr)_240px_auto]"
            >
              <div>
                <label htmlFor="local-repo-path" className="sr-only">
                  Local repository path
                </label>
                <div className="flex h-10 items-center gap-1 rounded-xl border border-input bg-background px-2 transition-colors focus-within:border-brand focus-within:ring-2 focus-within:ring-brand/20">
                  <Terminal
                    size={14}
                    aria-hidden="true"
                    className="ml-1 shrink-0 text-muted-foreground"
                  />
                  <input
                    id="local-repo-path"
                    type="text"
                    placeholder="/absolute/path/to/checkout"
                    value={localPath}
                    disabled={registeringLocal}
                    onChange={(event) => {
                      setLocalPath(event.target.value);
                      if (localFormError) setLocalFormError(null);
                    }}
                    autoComplete="off"
                    spellCheck={false}
                    className="h-full min-w-0 flex-1 bg-transparent px-1 font-mono text-sm text-foreground placeholder:font-sans placeholder:text-muted-foreground focus:outline-none disabled:opacity-60"
                  />
                  {localPath ? (
                    <button
                      type="button"
                      onClick={() => setLocalPath('')}
                      aria-label="Clear path"
                      disabled={registeringLocal}
                      className="flex h-6 w-6 shrink-0 items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-muted hover:text-foreground disabled:opacity-40"
                    >
                      <X size={12} />
                    </button>
                  ) : null}
                  <button
                    type="button"
                    data-browse-button
                    onClick={() => openBrowser(browserRoot)}
                    disabled={registeringLocal}
                    className={control('outline', 'sm', 'h-7 shrink-0 gap-1 rounded-lg px-2')}
                  >
                    <FolderOpen size={13} />
                    Browse
                  </button>
                </div>
              </div>

              <div>
                <label htmlFor="local-repo-label" className="sr-only">
                  Optional label
                </label>
                <input
                  id="local-repo-label"
                  type="text"
                  placeholder="Label (optional)"
                  value={localLabel}
                  disabled={registeringLocal}
                  onChange={(event) => setLocalLabel(event.target.value)}
                  className="h-10 w-full rounded-xl border border-input bg-background px-3 text-sm text-foreground placeholder:text-muted-foreground transition-colors focus:border-brand focus:outline-none focus:ring-2 focus:ring-brand/20 disabled:opacity-60"
                />
              </div>

              <button
                type="submit"
                disabled={registeringLocal}
                className={control('primary', 'md', 'h-10')}
              >
                {registeringLocal ? (
                  <>
                    <LoaderIcon size={14} animate />
                    Connecting...
                  </>
                ) : (
                  <>
                    <FolderGit2 size={14} />
                    Connect
                  </>
                )}
              </button>
            </form>

            {localFormError && (
              <p role="alert" className="mt-2 text-xs text-error">
                {localFormError}
              </p>
            )}

            <div className="mt-4 flex flex-col gap-2 border-t border-border pt-3 sm:flex-row sm:items-center sm:justify-between">
              <p className="text-xs leading-relaxed text-muted-foreground">
                Paste an absolute path or click Browse to choose a folder inside
                allowed host roots.
              </p>
              {quickRoots.length > 0 ? (
                <div className="flex flex-wrap items-center gap-1.5">
                  {quickRoots.map((root) => (
                    <button
                      key={root.path}
                      type="button"
                      data-quick-root={root.label}
                      onClick={() => openBrowser(root.path)}
                      title={root.path}
                      className={control(
                        'ghost',
                        'sm',
                        'h-7 rounded-full border border-border px-2.5 text-[11px]',
                      )}
                    >
                      <FolderGit2 size={11} />
                      Browse {root.label}
                    </button>
                  ))}
                </div>
              ) : null}
            </div>
          </section>

          {browserOpen ? (
            <LocalFolderBrowserModal
              onClose={() => setBrowserOpen(false)}
              onSelect={handleFolderSelected}
              initialPath={browserRoot}
            />
          ) : null}

          <div className="flex flex-wrap items-center gap-3">
            <input
              type="search"
              placeholder="Search repositories…"
              value={searchQuery}
              onChange={(event) => setSearchQuery(event.target.value)}
              className="h-10 min-w-[180px] flex-1 rounded-lg border border-border bg-card px-4 text-sm text-foreground transition-colors placeholder:text-muted-foreground hover:border-border/70 focus:border-brand/60 focus:outline-none focus:ring-2 focus:ring-brand/40"
            />
            <select
              value={sortBy}
              onChange={(event) => setSortBy(event.target.value as SortMode)}
              className="h-10 rounded-lg border border-border bg-card px-3 text-sm text-foreground transition-colors hover:border-border/70 focus:outline-none focus:ring-2 focus:ring-brand/40"
            >
              <option value="name">Sort: Name</option>
              <option value="updated">Sort: Recently updated</option>
            </select>
          </div>

          {localReposLoading ? (
            <SkeletonList count={2} height="h-28" />
          ) : !localRepos || localRepos.length === 0 ? (
            <EmptyState
              icon={<FolderIcon size={32} />}
              title="No local repositories connected yet"
              description="Browse or paste an absolute path above to connect your first repository."
            />
          ) : sortedRepos.length === 0 ? (
            <EmptyState
              icon={<FolderIcon size={32} />}
              title="No matching repositories"
              description="Try adjusting your search or filter terms."
            />
          ) : (
            <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
              {sortedRepos.map((repo) => (
                <LocalRepoCard
                  key={repo.id}
                  repo={repo}
                  apiKeys={apiKeys}
                  isActionLoading={isActionLoading}
                  onRunAction={runAction}
                  onConfigure={handleConfigure}
                  onReview={handleOpenReview}
                  onView={(repoId) => router.push(`/local-repositories/${repoId}`)}
                />
              ))}
            </div>
          )}
        </>
      ) : (
        <div className="rounded-xl border border-warning/25 bg-warning/5 p-4 text-xs leading-relaxed text-muted-foreground">
          <p className="flex items-center gap-2 font-semibold text-foreground">
            <AlertTriangle
              size={14}
              className="shrink-0 text-warning"
              aria-hidden="true"
            />
            Local repositories are turned off on this host
          </p>
          <p className="mt-1.5">
            {localFeature.message ??
              'Local repositories are not available in this deployment.'}
          </p>
        </div>
      )}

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
