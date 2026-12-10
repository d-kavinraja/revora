'use client';

import { use, useEffect, useRef, useState } from 'react';
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { useInfiniteQuery, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  api,
  type Branch,
  type Commit,
  type CommitDetail,
  type Repository,
  type RepoAbout,
  type StructuredDiff,
} from '@/lib/api';
import { PageHeader } from '@/components/shared/page-header';
import { EmptyState } from '@/components/shared/empty-state';
import { ErrorBanner } from '@/components/shared/error-banner';
import { SkeletonList } from '@/components/shared/skeleton';
import { AuthorAvatar } from '@/components/shared/author-avatar';
import { CommitInspector } from '@/components/shared/commit-inspector';
import { RepositoryIdentity } from '@/components/shared/repository-identity';
import { GitDiffViewer } from '@/components/shared/git-diff-viewer';
import { LocalReviewDialog } from '@/components/shared/local-review-dialog';
import { KpiTile } from '@/components/admin/metrics';
import { Pill } from '@/components/shared/pill';
import { ActiveReviewBadge } from '@/components/shared/status-badge';
import { LoaderIcon } from '@/components/ui/loader-icon';
import { useToast } from '@/components/ui/toaster';
import { useAuthStore } from '@/store/useAuthStore';
import { usePlatformFeatures, featureState } from '@/lib/use-platform-features';
import { repositoryVisibility } from '@/lib/repository-visibility';
import {
  absoluteTimestamp,
  COMMITS_PAGE_SIZE,
  formatRelativeTime,
  fullHash,
  nextCommitSkip,
  parseGithubRemote,
  shortHash,
} from '@/lib/git-explorer';
import { control } from '@/lib/control-styles';
import {
  ArrowLeft,
  Check,
  Copy,
  GitBranch,
  GitCommit,
  ArrowRight,
  History,
  RefreshCw,
  ShieldCheck,
} from 'lucide-react';

const DIFF_CONTEXT = 3;

function CopyHash({
  commit,
  full = false,
}: {
  commit: Pick<Commit | CommitDetail, 'sha' | 'short_sha'>;
  full?: boolean;
}) {
  const [copied, setCopied] = useState(false);
  const value = full ? fullHash(commit) : shortHash(commit);

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(value);
    } catch {
      const textarea = document.createElement('textarea');
      textarea.value = value;
      document.body.appendChild(textarea);
      textarea.select();
      document.execCommand('copy');
      document.body.removeChild(textarea);
    }
    setCopied(true);
    window.setTimeout(() => setCopied(false), 1600);
  };

  return (
    <button
      type="button"
      onClick={copy}
      title={`Copy ${full ? 'full' : 'short'} commit hash`}
      aria-label={`Copy ${full ? 'full' : 'short'} commit hash ${value}`}
      className="inline-flex items-center gap-1 rounded-md px-1 py-0.5 font-mono text-xs tabular-nums text-muted-foreground transition-colors hover:bg-surface-3 hover:text-foreground"
    >
      <span className={full ? 'break-all' : undefined}>{value}</span>
      {copied ? <Check size={11} className="text-success" /> : <Copy size={11} />}
    </button>
  );
}

function CopyRemote({ value }: { value: string }) {
  const [copied, setCopied] = useState(false);

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(value);
    } catch {
      // Clipboard access can be denied; the URL is still visible next to this
      // control, so a failed copy never hides the value.
      return;
    }
    setCopied(true);
    window.setTimeout(() => setCopied(false), 1600);
  };

  return (
    <button
      type="button"
      onClick={copy}
      aria-label={copied ? 'Remote URL copied' : 'Copy remote URL'}
      title={value}
      className={control('ghost', 'sm')}
    >
      {copied ? <Check size={12} className="text-success" /> : <Copy size={12} />}
      {copied ? 'Copied' : 'Remote'}
    </button>
  );
}

function SectionHeading({
  icon,
  title,
  count,
  actions,
}: {
  icon: React.ReactNode;
  title: string;
  count?: string;
  actions?: React.ReactNode;
}) {
  return (
    <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border px-4 py-3">
      <h2 className="flex items-center gap-2 text-sm font-semibold text-foreground">
        <span className="text-muted-foreground">{icon}</span>
        {title}
        {count ? (
          <span className="font-mono text-[11px] tabular-nums text-muted-foreground">
            {count}
          </span>
        ) : null}
      </h2>
      {actions}
    </div>
  );
}

export default function LocalRepositoryDetailPage({
  params,
}: {
  params: Promise<{ id: string }>;
}) {
  const { id: repoId } = use(params);
  const router = useRouter();
  const queryClient = useQueryClient();
  const { user } = useAuthStore();
  const { data: features } = usePlatformFeatures();
  const localFeature = featureState(features, 'local_repositories');
  const localReposEnabled = localFeature.status === 'enabled';

  const { toast } = useToast();
  const [selectedSha, setSelectedSha] = useState<string | null>(null);
  const [showWorkingDiff, setShowWorkingDiff] = useState(false);
  const [verifying, setVerifying] = useState(false);
  const [reviewOpen, setReviewOpen] = useState(false);
  const listRef = useRef<HTMLUListElement>(null);

  // This page only ever shows a local checkout, so it reads the local list:
  // the GitHub repository endpoint is refused for a local-only session.
  const repositoriesQuery = useQuery({
    queryKey: ['local-repositories'],
    queryFn: api.getLocalRepositories,
    refetchInterval: 15_000,
  });
  const repository: Repository | undefined = (repositoriesQuery.data ?? []).find(
    (item) => item.id === repoId,
  );

  const branchesQuery = useQuery({
    queryKey: ['local-repository-branches', repoId],
    queryFn: () => api.getLocalRepositoryBranches(repoId),
    enabled: Boolean(repoId) && Boolean(repository) && localReposEnabled,
  });

  const commitsQuery = useInfiniteQuery({
    queryKey: ['local-repository-commits', repoId],
    queryFn: ({ pageParam }) =>
      api.getLocalRepositoryCommits(repoId, {
        limit: COMMITS_PAGE_SIZE,
        skip: pageParam,
      }),
    initialPageParam: 0,
    getNextPageParam: (lastPage, allPages) => {
      const loaded = allPages.reduce((sum, page) => sum + page.commits.length, 0);
      return nextCommitSkip(loaded, lastPage.total);
    },
    enabled: Boolean(repoId) && Boolean(repository) && localReposEnabled,
  });

  const aboutQuery = useQuery({
    queryKey: ['local-repository-about', repoId],
    queryFn: () => api.getLocalRepositoryAbout(repoId),
    enabled: Boolean(repoId) && Boolean(repository) && localReposEnabled,
  });

  const gitQuery = useQuery({
    queryKey: ['local-repo-git', repoId],
    queryFn: () => api.getLocalRepoGit(repoId),
    enabled: Boolean(repoId) && Boolean(repository) && localReposEnabled,
    staleTime: 30_000,
    retry: false,
  });

  const diffQuery = useQuery({
    queryKey: ['local-repository-diff', repoId, showWorkingDiff ? 'working' : selectedSha ?? ''],
    queryFn: () =>
      api.getLocalRepositoryDiff(repoId, {
        sha: showWorkingDiff ? null : selectedSha,
        context: DIFF_CONTEXT,
      }),
    enabled:
      Boolean(repoId) &&
      Boolean(repository) &&
      localReposEnabled &&
      (Boolean(selectedSha) || showWorkingDiff),
  });

  const selectedCommitQuery = useQuery({
    queryKey: ['local-repository-commit', repoId, selectedSha],
    queryFn: () => api.getLocalRepositoryCommit(repoId, selectedSha as string),
    enabled: Boolean(repoId) && Boolean(repository) && localReposEnabled && Boolean(selectedSha),
  });

  const branches: Branch[] = branchesQuery.data?.branches ?? [];
  const commits: Commit[] = commitsQuery.data?.pages.flatMap((page) => page.commits) ?? [];
  const about: RepoAbout | null = aboutQuery.data ?? null;
  const diff: StructuredDiff | null = diffQuery.data ?? null;
  const commit: CommitDetail | null = selectedCommitQuery.data ?? null;

  const branchName = about?.current_branch ?? gitQuery.data?.branch ?? null;
  const remoteUrl = about?.remote_url ?? gitQuery.data?.origin ?? null;
  // The verified GitHub owner wins; otherwise parse the remote. A local
  // row's full_name is `local/<hash>-<label>`, which used to masquerade as
  // the owner login "local" and break owner avatar matching on commits.
  const ownerLogin =
    gitQuery.data?.github?.owner ??
    parseGithubRemote(remoteUrl)?.owner ??
    (repository?.full_name?.includes('/') &&
    !repository.full_name.startsWith('local/')
      ? repository.full_name.split('/')[0] || null
      : null);
  const ownerLabel =
    gitQuery.data?.github?.owner ?? ownerLogin ?? repository?.root_label ?? 'local';
  // Same name resolution as the card: the verified remote wins over the label
  // the checkout was registered under, so every surface reads identically.
  const repoLabel =
    gitQuery.data?.github?.repo ??
    parseGithubRemote(remoteUrl)?.repo ??
    repository?.name ??
    'Repository';
  const workingTree = gitQuery.data?.status ?? null;

  const viewer = user
    ? {
        name: user.name,
        email: user.email,
        username: user.github_username ?? null,
        image: user.image ?? null,
      }
    : null;
  const ownerIdentity = {
    login: ownerLogin,
    avatarUrl: gitQuery.data?.github?.avatar_url ?? null,
  };

  const totalCommits = about?.total_commits ?? commitsQuery.data?.pages[0]?.total ?? null;
  // While the git inspection request is in flight the tiles say so, instead of
  // showing em dashes that read like "this checkout has no history".
  const aboutPending = aboutQuery.isPending;
  const aboutFailed = aboutQuery.isError;

  const selectCommit = (sha: string | null) => {
    setSelectedSha(sha);
    setShowWorkingDiff(false);
  };

  const healthConfigured = Boolean(gitQuery.data?.health_check?.url);

  const handleVerify = async () => {
    if (!healthConfigured || verifying) return;
    setVerifying(true);
    try {
      await api.verifyLocalRepoHealth(repoId);
      await queryClient.invalidateQueries({ queryKey: ['local-repo-git', repoId] });
      toast({ title: 'Health check completed', type: 'success' });
    } catch (err) {
      const { response, message } = err as {
        response?: { data?: { detail?: string } };
        message?: string;
      };
      toast({
        title: 'Health check failed',
        description: response?.data?.detail || message || 'Health check failed.',
        type: 'error',
      });
    } finally {
      setVerifying(false);
    }
  };

  // Keep the inspected row visible while stepping through commits in the drawer.
  useEffect(() => {
    if (!selectedSha) return;
    const row = listRef.current?.querySelector<HTMLElement>(
      '[data-commit-row][data-active="true"]',
    );
    if (!row) return;
    const reduceMotion =
      typeof window !== 'undefined' &&
      window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    row.scrollIntoView({ block: 'nearest', behavior: reduceMotion ? 'auto' : 'smooth' });
  }, [selectedSha, commits.length]);

  if (!localReposEnabled) {
    return (
      <div className="mx-auto max-w-5xl px-4 py-10">
        <PageHeader
          title="Local repositories"
          support="Review changes in a checkout on this host."
        />
        <EmptyState
          icon={<ShieldCheck size={20} />}
          title="Local repositories are not enabled"
          description={
            localFeature.message ?? 'This deployment does not expose local repositories.'
          }
        />
      </div>
    );
  }

  return (
    <div className="mx-auto w-full max-w-[1200px] space-y-6 p-4 md:p-6 lg:p-8">
      {!repository ? (
        <>
          <PageHeader
            title="Local repository"
            support="Read-only git explorer and change-set review for this checkout."
          />
          <EmptyState
            icon={<GitCommit size={20} />}
            title={repositoriesQuery.isPending ? 'Loading repository…' : 'Repository not found'}
            description={
              repositoriesQuery.isPending
                ? 'Reading this repository from the connected account.'
                : 'This local repository is not part of the current account.'
            }
            action={
              <button
                type="button"
                onClick={() => router.push('/local-repositories')}
                className={control('primary', 'md')}
              >
                <ArrowLeft size={14} />
                Back to local repositories
              </button>
            }
          />
        </>
      ) : (
        <>
          <header className="admin-hero admin-tick p-5 sm:p-6">
            <nav
              aria-label="Breadcrumb"
              className="mb-4 flex items-center gap-1.5 text-xs text-muted-foreground"
            >
              <Link
                href="/local-repositories"
                className="inline-flex items-center gap-1 rounded transition-colors hover:text-foreground"
              >
                <ArrowLeft size={12} aria-hidden="true" />
                Local repositories
              </Link>
              <span aria-hidden="true">/</span>
              <span className="truncate text-foreground/80">{repository.name}</span>
            </nav>

            <div className="flex flex-wrap items-start justify-between gap-4">
              <div className="min-w-0">
                <RepositoryIdentity
                  owner={ownerLabel}
                  name={repoLabel}
                  identity={
                    gitQuery.data?.github
                      ? `${ownerLabel}/${repoLabel}`
                      : parseGithubRemote(remoteUrl)
                        ? `${parseGithubRemote(remoteUrl)!.owner}/${repoLabel}`
                        : repository.full_name || repoLabel
                  }
                  githubAvatarUrl={gitQuery.data?.github?.avatar_url}
                  isLocal
                  hasGithub={Boolean(gitQuery.data?.github ?? ownerLogin)}
                  visibility={repositoryVisibility({
                    visibility:
                      gitQuery.data?.visibility ?? repository.visibility,
                    is_private:
                      gitQuery.data?.is_private ?? repository.is_private,
                  })}
                  isPrivate={
                    gitQuery.data?.is_private ?? repository.is_private ?? null
                  }
                  fileCount={repository.file_count}
                  headingLevel="h1"
                  titleClassName="text-xl sm:text-2xl"
                  avatarSize="hero"
                  subtitle={
                    repository.description ??
                    (repository.root_label
                      ? `Local checkout in ${repository.root_label}`
                      : 'Local checkout on this host')
                  }
                >
                  <div className="mt-2 flex flex-wrap items-center gap-1.5">
                    <ActiveReviewBadge status={repository.active_review_status} />
                    {branchName ? (
                      <Pill tone="brand">
                        <GitBranch size={11} aria-hidden="true" />
                        {branchName}
                      </Pill>
                    ) : null}
                    <Pill tone="muted">read-only</Pill>
                    <span className="text-[11px] tabular-nums text-muted-foreground">
                      {[
                        totalCommits != null ? `${totalCommits} commits` : null,
                        about?.total_branches != null ? `${about.total_branches} branches` : null,
                        about?.total_contributors != null
                          ? `${about.total_contributors} contributors`
                          : null,
                      ]
                        .filter(Boolean)
                        .join(' · ')}
                    </span>
                  </div>
                  {remoteUrl ? (
                    <p className="mt-2 flex flex-wrap items-center gap-1.5 text-[11px]">
                      <span className="break-all font-mono text-muted-foreground">{remoteUrl}</span>
                      <CopyRemote value={remoteUrl} />
                    </p>
                  ) : null}
                </RepositoryIdentity>
              </div>

              <div className="flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  onClick={() =>
                    void queryClient.invalidateQueries({ queryKey: ['repositories'] })
                  }
                  className={control('ghost', 'sm')}
                  title="Reload repository metadata"
                >
                  <RefreshCw size={13} />
                  Refresh
                </button>
                <button
                  type="button"
                  onClick={() => {
                    selectCommit(null);
                    setShowWorkingDiff((prev) => !prev);
                  }}
                  aria-pressed={showWorkingDiff}
                  className={control(showWorkingDiff ? 'secondary' : 'outline', 'sm')}
                >
                  {showWorkingDiff ? 'Hide working tree' : 'Working tree'}
                </button>
                <button
                  type="button"
                  onClick={() => void handleVerify()}
                  disabled={!healthConfigured || verifying}
                  title={
                    healthConfigured
                      ? 'Verify the configured local application health check'
                      : 'No health check URL configured'
                  }
                  className={control('outline', 'sm')}
                >
                  {verifying ? <LoaderIcon size={13} animate /> : <ShieldCheck size={13} />}
                  {verifying ? 'Verifying…' : 'Verify local app'}
                </button>
                <Link
                  href={`/local-repositories/${repoId}/reviews`}
                  data-reviews-link
                  title="Open this repository's review history"
                  className={control('outline', 'sm')}
                >
                  <History size={13} />
                  Reviews
                </Link>
                <button
                  type="button"
                  data-review-changes
                  onClick={() => setReviewOpen(true)}
                  title="Review the changes in this checkout with the Review Engine"
                  className={control('primary', 'sm')}
                >
                  <ArrowRight size={13} />
                  Review changes
                </button>
              </div>
            </div>
          </header>

          <section aria-label="Repository summary" className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
            <KpiTile
              label="Primary language"
              value={
                about?.language ??
                about?.primary_language ??
                repository.language ??
                (aboutPending ? 'Reading…' : '—')
              }
              sub="From checkout metadata"
            />
            <KpiTile
              label="First commit"
              value={
                about?.first_commit_date
                  ? formatRelativeTime(about.first_commit_date)
                  : aboutPending
                    ? 'Reading…'
                    : '—'
              }
              sub={
                absoluteTimestamp(about?.first_commit_date).slice(0, 10) ||
                (aboutFailed ? 'Git history unavailable' : 'No history')
              }
            />
            <KpiTile
              label="Latest commit"
              value={
                about?.latest_commit_date
                  ? formatRelativeTime(about.latest_commit_date)
                  : aboutPending
                    ? 'Reading…'
                    : '—'
              }
              sub={
                absoluteTimestamp(about?.latest_commit_date).slice(0, 10) ||
                (aboutFailed ? 'Git history unavailable' : 'No history')
              }
            />
            <KpiTile
              label="Working tree"
              value={
                workingTree === 'clean'
                  ? 'Clean'
                  : workingTree === 'dirty'
                    ? 'Modified'
                    : 'Unknown'
              }
              tone={workingTree === 'clean' ? 'success' : workingTree === 'dirty' ? 'warning' : 'muted'}
              sub={branchName ? `On ${branchName}` : 'Branch unknown'}
            />
          </section>

          <div className="grid gap-4 xl:grid-cols-[minmax(0,1fr)_minmax(0,340px)]">
            <section className="admin-frame-elevated overflow-hidden">
              <SectionHeading
                icon={<GitCommit size={14} />}
                title="Commits"
                count={
                  commitsQuery.isPending
                    ? '…'
                    : totalCommits != null
                      ? `${commits.length} of ${totalCommits}`
                      : `${commits.length}`
                }
                actions={
                  <span className="text-[11px] text-muted-foreground">
                    Click a commit to inspect it
                  </span>
                }
              />
              {commitsQuery.isPending ? (
                <div className="p-4">
                  <SkeletonList count={5} height="h-10" />
                </div>
              ) : commitsQuery.isError ? (
                <div className="p-4">
                  <ErrorBanner message="Could not load commits." />
                </div>
              ) : commits.length === 0 ? (
                <EmptyState
                  icon={<GitCommit size={20} />}
                  title="No commits"
                  description="This checkout has no commits to inspect yet."
                />
              ) : (
                <>
                  <ul ref={listRef} className="flex flex-col divide-y divide-border">
                    {commits.map((item) => {
                      const sha = item.sha ?? item.short_sha ?? null;
                      const active =
                        selectedSha != null &&
                        (item.sha === selectedSha || item.short_sha === selectedSha);
                      return (
                        <li
                          key={sha ?? `${item.subject}-${item.author_date}`}
                          data-commit-row
                          data-active={active ? 'true' : 'false'}
                          className={`flex items-center gap-2 px-3 py-2 text-sm transition-colors duration-150 ${
                            active
                              ? 'bg-brand/5 ring-1 ring-inset ring-brand/40'
                              : 'hover:bg-surface-2'
                          }`}
                        >
                          <AuthorAvatar
                            author={item}
                            viewer={viewer}
                            owner={ownerIdentity}
                            size={24}
                          />
                          <button
                            type="button"
                            disabled={!sha}
                            onClick={() => selectCommit(sha)}
                            aria-label={`Inspect commit ${shortHash(item)}`}
                            className="flex min-w-0 flex-1 items-center gap-2 rounded text-left disabled:cursor-default"
                          >
                            <span className="truncate text-foreground">
                              {item.subject ?? '(no subject)'}
                            </span>
                          </button>
                          <span className="hidden shrink-0 text-[11px] tabular-nums text-muted-foreground sm:inline">
                            {item.files_changed} file{item.files_changed === 1 ? '' : 's'}
                          </span>
                          <span className="shrink-0 font-mono text-[11px] tabular-nums text-success">
                            +{item.insertions}
                          </span>
                          <span className="shrink-0 font-mono text-[11px] tabular-nums text-error">
                            −{item.deletions}
                          </span>
                          <time
                            dateTime={item.author_date ?? undefined}
                            title={absoluteTimestamp(item.author_date)}
                            className="hidden shrink-0 text-[11px] tabular-nums text-muted-foreground md:inline"
                          >
                            {formatRelativeTime(item.author_date)}
                          </time>
                          <CopyHash commit={item} />
                        </li>
                      );
                    })}
                  </ul>
                  <div className="flex flex-wrap items-center justify-between gap-2 border-t border-border px-3 py-2 text-[11px] text-muted-foreground">
                    <span className="tabular-nums">
                      Showing {commits.length}
                      {commitsQuery.data?.pages[0]?.total != null
                        ? ` of ${commitsQuery.data.pages[0].total}`
                        : ''}{' '}
                      commit{commits.length === 1 ? '' : 's'}
                    </span>
                    {commitsQuery.hasNextPage ? (
                      <button
                        type="button"
                        onClick={() => void commitsQuery.fetchNextPage()}
                        disabled={commitsQuery.isFetchingNextPage}
                        className={control('outline', 'sm')}
                      >
                        {commitsQuery.isFetchingNextPage ? 'Loading…' : 'Load more'}
                      </button>
                    ) : null}
                  </div>
                </>
              )}
            </section>

            <section className="admin-frame-elevated h-fit overflow-hidden">
              <SectionHeading
                icon={<GitBranch size={14} />}
                title="Branches"
                count={branches.length > 0 ? `${branches.length}` : undefined}
              />
              {branchesQuery.isPending ? (
                <div className="p-4">
                  <SkeletonList count={3} height="h-8" />
                </div>
              ) : branchesQuery.isError ? (
                <div className="p-4">
                  <ErrorBanner message="Could not load branches." />
                </div>
              ) : branches.length === 0 ? (
                <p className="px-4 py-6 text-sm text-muted-foreground">No branches found.</p>
              ) : (
                <ul className="flex flex-col divide-y divide-border">
                  {branches.map((branch) => (
                    <li
                      key={branch.name}
                      className={`flex items-center justify-between gap-2 px-4 py-2.5 text-sm transition-colors hover:bg-surface-2 ${
                        branch.is_current ? 'bg-brand/5' : ''
                      }`}
                    >
                      <span className="flex min-w-0 items-center gap-2">
                        <GitBranch
                          size={13}
                          className={`shrink-0 ${branch.is_current ? 'text-brand' : 'text-muted-foreground'}`}
                        />
                        <span className="truncate font-mono text-xs text-foreground">
                          {branch.name}
                        </span>
                        {branch.is_current ? <Pill tone="brand">current</Pill> : null}
                      </span>
                      <span className="flex shrink-0 items-center gap-2 text-[11px] tabular-nums text-muted-foreground">
                        {branch.upstream ? (
                          <>
                            <span className="text-success">{branch.ahead ?? 0} ahead</span>
                            <span aria-hidden="true">·</span>
                            <span className="text-warning">{branch.behind ?? 0} behind</span>
                          </>
                        ) : (
                          <span>no upstream</span>
                        )}
                      </span>
                    </li>
                  ))}
                </ul>
              )}
            </section>
          </div>

          {showWorkingDiff ? (
            <section className="admin-frame-elevated overflow-hidden">
              <SectionHeading
                icon={<GitCommit size={14} />}
                title="Working tree changes"
                actions={
                  <button
                    type="button"
                    onClick={() => setShowWorkingDiff(false)}
                    className={control('ghost', 'sm')}
                  >
                    Close
                  </button>
                }
              />
              <div className="p-3">
                {diffQuery.isPending ? (
                  <SkeletonList count={4} height="h-40" />
                ) : diffQuery.isError ? (
                  <ErrorBanner message="Could not load the diff." />
                ) : diff ? (
                  <GitDiffViewer diff={diff} />
                ) : null}
              </div>
            </section>
          ) : null}

          <CommitInspector
            open={Boolean(selectedSha)}
            commits={commits}
            selectedSha={selectedSha}
            commit={commit}
            diff={diff}
            isLoading={selectedCommitQuery.isPending}
            isError={selectedCommitQuery.isError}
            diffError={diffQuery.isError}
            onClose={() => setSelectedSha(null)}
            onSelect={selectCommit}
            onSelectParent={(parent) => {
              setSelectedSha(parent);
              setShowWorkingDiff(false);
            }}
            viewer={viewer}
            owner={ownerIdentity}
          />
        </>
      )}

      <LocalReviewDialog
        open={reviewOpen}
        onClose={() => setReviewOpen(false)}
        repositoryId={repoId}
        repositoryName={repository?.name ?? repoLabel}
        branches={branches}
        currentBranch={branchName}
        onStarted={() => router.push(`/local-repositories/${repoId}/reviews`)}
      />
    </div>
  );
}
