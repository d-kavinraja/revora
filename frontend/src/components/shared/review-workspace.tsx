'use client';

import { useMemo, useState, type ReactNode } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  BookOpenIcon,
  CheckCircle2,
  ChevronDownIcon,
  CircleAlertIcon,
  FileCode2Icon,
  FlaskConicalIcon,
  MessageSquareIcon,
  RotateCcwIcon,
  SearchIcon,
  ShieldAlertIcon,
  XCircleIcon,
} from 'lucide-react';
import {
  api,
  type FindingVerdict,
  type ReviewFinding,
  type ReviewFindingFeedback,
  type ReviewStoryChapter,
} from '@/lib/api';

type WorkspaceTab = 'findings' | 'story' | 'tests';

const SEVERITY_STYLES: Record<string, string> = {
  CRITICAL: 'border-error/40 bg-error/10 text-error',
  HIGH: 'border-warning/40 bg-warning/10 text-warning',
  MEDIUM: 'border-info/35 bg-info/10 text-info',
  LOW: 'border-border bg-surface-2 text-muted-foreground',
};

const RISK_STYLES: Record<string, string> = {
  critical: 'bg-error/10 text-error border-error/30',
  high: 'bg-warning/10 text-warning border-warning/30',
  medium: 'bg-info/10 text-info border-info/25',
  low: 'bg-success/10 text-success border-success/25',
};

function severityRank(severity: string): number {
  return ({ CRITICAL: 0, HIGH: 1, MEDIUM: 2, LOW: 3 } as Record<string, number>)[severity] ?? 9;
}

function verdictLabel(verdict: string): string {
  return verdict.replace(/_/g, ' ');
}

function feedbackFor(finding: ReviewFinding): ReviewFindingFeedback[] {
  return finding.feedback ?? [];
}

function latestVerdict(finding: ReviewFinding): string | null {
  const entries = feedbackFor(finding);
  return entries.length ? entries[entries.length - 1]?.verdict ?? null : null;
}

function FeedbackButtons({
  finding,
  reviewId,
}: {
  finding: ReviewFinding;
  reviewId: string;
}) {
  const queryClient = useQueryClient();
  const [note, setNote] = useState('');
  const currentVerdict = latestVerdict(finding);

  const mutation = useMutation({
    mutationFn: (payload: { verdict: FindingVerdict; note?: string | null }) =>
      api.submitFindingFeedback(reviewId, finding.id, payload),
    onSuccess: () => {
      setNote('');
      queryClient.invalidateQueries({ queryKey: ['review-findings', reviewId] });
    },
  });

  const clearMutation = useMutation({
    mutationFn: () => api.clearFindingFeedback(reviewId, finding.id),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['review-findings', reviewId] });
    },
  });

  const save = (verdict: FindingVerdict) => mutation.mutate({ verdict, note: note.trim() || null });

  return (
    <div className="mt-4 rounded-lg border border-border bg-surface-2/40 p-3 space-y-2.5">
      <div className="flex flex-wrap items-center gap-1.5">
        <button
          type="button"
          onClick={() => save('acknowledged')}
          disabled={mutation.isPending}
          className="inline-flex items-center gap-1.5 rounded-md border border-border bg-surface-1 px-2.5 py-1.5 text-[11px] font-semibold text-foreground hover:bg-surface-2 disabled:opacity-50"
        >
          <CheckCircle2 size={12} /> Acknowledge
        </button>
        <button
          type="button"
          onClick={() => save('false_positive')}
          disabled={mutation.isPending}
          className="inline-flex items-center gap-1.5 rounded-md border border-border bg-surface-1 px-2.5 py-1.5 text-[11px] font-semibold text-foreground hover:bg-surface-2 disabled:opacity-50"
        >
          <XCircleIcon size={12} /> False positive
        </button>
        <button
          type="button"
          onClick={() => save('resolved')}
          disabled={mutation.isPending}
          className="inline-flex items-center gap-1.5 rounded-md border border-border bg-surface-1 px-2.5 py-1.5 text-[11px] font-semibold text-foreground hover:bg-surface-2 disabled:opacity-50"
        >
          <RotateCcwIcon size={12} /> Resolved
        </button>
        {currentVerdict && (
          <span className="ml-1 inline-flex items-center gap-1 rounded-full border border-info/30 bg-info/10 px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-info">
            {verdictLabel(currentVerdict)}
          </span>
        )}
        {currentVerdict && (
          <button
            type="button"
            onClick={() => clearMutation.mutate()}
            disabled={clearMutation.isPending}
            className="ml-auto text-[10px] text-muted-foreground hover:text-foreground underline underline-offset-2 disabled:opacity-50"
          >
            Clear
          </button>
        )}
      </div>
      <div className="flex items-center gap-2">
        <MessageSquareIcon size={13} className="text-muted-foreground shrink-0" />
        <input
          value={note}
          onChange={(event) => setNote(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === 'Enter' && !event.shiftKey) {
              event.preventDefault();
              save((currentVerdict as FindingVerdict) ?? 'acknowledged');
            }
          }}
          maxLength={2000}
          placeholder="Reply with context for your team…"
          className="h-8 min-w-0 flex-1 rounded-md border border-border bg-background px-2.5 text-xs text-foreground outline-none placeholder:text-muted-foreground focus:border-brand/50"
        />
        <button
          type="button"
          onClick={() => save((currentVerdict as FindingVerdict) ?? 'acknowledged')}
          disabled={mutation.isPending}
          className="h-8 rounded-md border border-brand/30 bg-brand/10 px-2.5 text-[11px] font-semibold text-brand hover:bg-brand/15 disabled:opacity-50"
        >
          Save
        </button>
      </div>
      {feedbackFor(finding).length > 0 && (
        <div className="space-y-1 border-t border-border/70 pt-2">
          {feedbackFor(finding).map((entry) => (
            <p key={entry.id} className="text-[11px] leading-relaxed text-muted-foreground">
              <span className="font-semibold text-foreground/80">{verdictLabel(entry.verdict)}</span>
              {entry.note ? ` · ${entry.note}` : ''}
            </p>
          ))}
        </div>
      )}
      {mutation.isError && <p className="text-[11px] text-error">Could not save feedback.</p>}
    </div>
  );
}

function FindingCard({
  finding,
  reviewId,
}: {
  finding: ReviewFinding;
  reviewId: string;
}) {
  const [open, setOpen] = useState(false);
  const hasEvidence = (finding.evidence?.length ?? 0) > 0;
  return (
    <article className="rounded-xl border border-border bg-surface-1 overflow-hidden">
      <button
        type="button"
        onClick={() => setOpen((value) => !value)}
        className="w-full px-4 py-3 text-left hover:bg-surface-2/60"
      >
        <div className="flex items-start gap-3">
          <span className={`mt-0.5 shrink-0 rounded-md border px-1.5 py-0.5 text-[10px] font-bold uppercase tracking-wide ${SEVERITY_STYLES[finding.severity] ?? SEVERITY_STYLES.LOW}`}>
            {finding.severity}
          </span>
          <div className="min-w-0 flex-1">
            <p className="text-sm font-semibold text-foreground leading-snug">{finding.title || finding.description}</p>
            <p className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 text-[11px] text-muted-foreground">
              <span className="font-mono truncate max-w-full">{finding.file_path}{finding.line_number ? `:${finding.line_number}` : ''}</span>
              <span>·</span>
              <span>{finding.category}</span>
              <span>·</span>
              <span>{Math.round((finding.confidence ?? 0) * 100)}% confidence</span>
              {finding.is_verified ? (
                <span className="text-success">· verified</span>
              ) : (
                <span className="text-warning">· unverified (not published)</span>
              )}
              {finding.introduced_by_pr === true && <span>· introduced by PR</span>}
              {finding.introduced_by_pr === false && <span>· pre-existing/context</span>}
            </p>
          </div>
          <ChevronDownIcon size={15} className={`mt-0.5 shrink-0 text-muted-foreground transition-transform ${open ? 'rotate-180' : ''}`} />
        </div>
      </button>
      {open && (
        <div className="border-t border-border px-4 py-3 space-y-3">
          <p className="text-xs leading-relaxed text-muted-foreground whitespace-pre-wrap">{finding.description}</p>
          {finding.suggested_fix && (
            <div>
              <p className="mb-1 text-[10px] font-bold uppercase tracking-wide text-muted-foreground">Suggested fix</p>
              <p className="rounded-lg border border-success/20 bg-success/5 px-3 py-2 text-xs leading-relaxed text-foreground/85 whitespace-pre-wrap">{finding.suggested_fix}</p>
            </div>
          )}
          {hasEvidence && (
            <div className="space-y-1.5">
              <p className="text-[10px] font-bold uppercase tracking-wide text-muted-foreground">Evidence</p>
              {finding.evidence.map((entry, index) => (
                <pre key={`${entry.evidence_type}-${index}`} className="overflow-x-auto rounded-lg border border-border bg-surface-2 p-2.5 text-[11px] leading-relaxed text-foreground/80 whitespace-pre-wrap">{entry.content}</pre>
              ))}
            </div>
          )}
          {finding.rejection_reason && (
            <p className="text-[11px] text-warning">Verification note: {finding.rejection_reason}</p>
          )}
          <FeedbackButtons finding={finding} reviewId={reviewId} />
        </div>
      )}
    </article>
  );
}

function FindingsPanel({ reviewId }: { reviewId: string }) {
  const { data: findings, isLoading, isError } = useQuery({
    queryKey: ['review-findings', reviewId],
    queryFn: () => api.getReviewFindings(reviewId),
    staleTime: 10_000,
  });
  const [severity, setSeverity] = useState('ALL');
  const [query, setQuery] = useState('');

  const counts = useMemo(() => {
    const next: Record<string, number> = { ALL: findings?.length ?? 0 };
    for (const finding of findings ?? []) {
      next[finding.severity] = (next[finding.severity] ?? 0) + 1;
    }
    return next;
  }, [findings]);

  const filtered = useMemo(() => {
    const needle = query.trim().toLowerCase();
    return (findings ?? [])
      .filter((finding) => severity === 'ALL' || finding.severity === severity)
      .filter((finding) =>
        !needle
        || finding.file_path.toLowerCase().includes(needle)
        || (finding.title ?? '').toLowerCase().includes(needle)
        || finding.description.toLowerCase().includes(needle),
      )
      .sort((a, b) => severityRank(a.severity) - severityRank(b.severity) || b.confidence - a.confidence);
  }, [findings, query, severity]);

  if (isLoading) {
    return <p className="py-8 text-center text-xs text-muted-foreground">Loading findings…</p>;
  }
  if (isError) {
    return <p className="py-8 text-center text-xs text-error">Findings could not be loaded.</p>;
  }
  if (!findings || findings.length === 0) {
    return (
      <div className="rounded-xl border border-border bg-surface-1 px-5 py-10 text-center">
        <ShieldAlertIcon size={24} className="mx-auto mb-2 text-success" />
        <p className="text-sm font-semibold text-foreground">No structured findings</p>
        <p className="mt-1 text-xs text-muted-foreground">This execution produced no findings, or it is still running.</p>
      </div>
    );
  }

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <div className="flex items-center gap-1 rounded-lg border border-border bg-surface-1 p-1">
          {['ALL', 'CRITICAL', 'HIGH', 'MEDIUM', 'LOW'].map((level) => (
            <button
              key={level}
              type="button"
              onClick={() => setSeverity(level)}
              className={`rounded-md px-2 py-1 text-[10px] font-bold tracking-wide transition-colors ${severity === level ? 'bg-brand/15 text-brand' : 'text-muted-foreground hover:text-foreground'}`}
            >
              {level} {counts[level] ?? 0}
            </button>
          ))}
        </div>
        <div className="relative ml-auto min-w-[190px] flex-1 max-w-xs">
          <SearchIcon size={13} className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 text-muted-foreground" />
          <input
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder="Filter by file or title"
            className="h-8 w-full rounded-lg border border-border bg-surface-1 pl-8 pr-2 text-xs text-foreground outline-none placeholder:text-muted-foreground focus:border-brand/50"
          />
        </div>
      </div>
      {filtered.length === 0 ? (
        <p className="rounded-xl border border-border bg-surface-1 px-4 py-8 text-center text-xs text-muted-foreground">No findings match this filter.</p>
      ) : (
        filtered.map((finding) => <FindingCard key={finding.id} finding={finding} reviewId={reviewId} />)
      )}
    </div>
  );
}

function ChapterCard({ chapter }: { chapter: ReviewStoryChapter }) {
  return (
    <section className="relative rounded-xl border border-border bg-surface-1 p-4 md:p-5">
      <div className="flex items-start gap-3">
        <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full border border-brand/30 bg-brand/10 text-xs font-bold text-brand">{chapter.order}</span>
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <h3 className="text-sm font-bold text-foreground">{chapter.title}</h3>
            <span className={`rounded-full border px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wide ${RISK_STYLES[chapter.risk] ?? RISK_STYLES.medium}`}>{chapter.risk}</span>
            <span className="text-[11px] text-muted-foreground">+{chapter.additions} / -{chapter.deletions}</span>
          </div>
          <p className="mt-1.5 text-xs leading-relaxed text-muted-foreground">{chapter.narrative}</p>
          <div className="mt-2.5 divide-y divide-border rounded-lg border border-border bg-surface-2/40">
            {chapter.files.map((file) => (
              <div key={file.path} className="flex items-center gap-2 px-2.5 py-1.5 text-[11px]">
                <FileCode2Icon size={12} className="shrink-0 text-muted-foreground" />
                <span className="min-w-0 flex-1 truncate font-mono text-foreground/80">{file.path}</span>
                <span className="shrink-0 text-muted-foreground">{file.status}</span>
                <span className="shrink-0 font-mono text-success/80">+{file.additions}</span>
                <span className="shrink-0 font-mono text-error/80">-{file.deletions}</span>
                {file.finding_count > 0 && <span className="shrink-0 rounded-full bg-warning/10 px-1.5 text-warning">{file.finding_count}</span>}
              </div>
            ))}
          </div>
        </div>
      </div>
    </section>
  );
}

function StoryPanel({ reviewId }: { reviewId: string }) {
  const { data, isLoading, isError } = useQuery({
    queryKey: ['review-story', reviewId],
    queryFn: () => api.getReviewStory(reviewId),
    staleTime: 30_000,
  });

  if (isLoading) return <p className="py-8 text-center text-xs text-muted-foreground">Building the review story…</p>;
  if (isError) return <p className="py-8 text-center text-xs text-error">Story mode could not be loaded.</p>;
  if (!data) return null;

  return (
    <div className="space-y-3">
      <div className="rounded-xl border border-border bg-surface-1 px-4 py-3">
        <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-muted-foreground">
          <span className="inline-flex items-center gap-1.5 font-semibold text-foreground"><BookOpenIcon size={14} /> {data.chapters.length} chapters</span>
          <span>{data.total_files} changed files</span>
          <span className="font-mono">+{data.total_additions} / -{data.total_deletions}</span>
          <span>{data.finding_count} findings</span>
          {!data.github_available && <span className="rounded-full border border-warning/30 bg-warning/10 px-2 py-0.5 text-[10px] font-semibold text-warning">Findings only</span>}
        </div>
      </div>
      {data.chapters.length === 0 ? (
        <p className="rounded-xl border border-border bg-surface-1 px-4 py-8 text-center text-xs text-muted-foreground">No changed files or findings are available yet.</p>
      ) : (
        data.chapters.map((chapter) => <ChapterCard key={`${chapter.order}-${chapter.title}`} chapter={chapter} />)
      )}
    </div>
  );
}

function TestsPanel({ reviewId }: { reviewId: string }) {
  const { data, isLoading, isError } = useQuery({
    queryKey: ['review-tests', reviewId],
    queryFn: () => api.getReviewTestIntelligence(reviewId),
    staleTime: 30_000,
  });

  if (isLoading) return <p className="py-8 text-center text-xs text-muted-foreground">Analyzing test coverage…</p>;
  if (isError) return <p className="py-8 text-center text-xs text-error">Test intelligence could not be loaded.</p>;
  if (!data) return null;

  const percent = Math.round((data.coverage_estimate ?? 0) * 100);
  return (
    <div className="space-y-3">
      <div className="rounded-xl border border-border bg-surface-1 p-4">
        <div className="flex items-center justify-between gap-3">
          <div>
            <p className="text-[10px] font-bold uppercase tracking-wide text-muted-foreground">Estimated changed-file coverage</p>
            <p className="mt-1 text-2xl font-bold text-foreground">{percent}%</p>
          </div>
          <div className="text-right text-[11px] text-muted-foreground">
            <p>{data.changed_source_files} changed source files</p>
            <p>{data.indexed_test_relations} indexed test relations</p>
          </div>
        </div>
        <div className="mt-3 h-1.5 overflow-hidden rounded-full bg-surface-2">
          <div className={`h-full rounded-full ${percent >= 70 ? 'bg-success' : percent >= 40 ? 'bg-warning' : 'bg-error'}`} style={{ width: `${percent}%` }} />
        </div>
        <p className="mt-3 text-xs leading-relaxed text-muted-foreground">{data.summary}</p>
      </div>

      {data.missing_tests.length > 0 && (
        <div className="rounded-xl border border-warning/25 bg-warning/5 p-4">
          <p className="mb-2 flex items-center gap-1.5 text-xs font-bold text-warning"><FlaskConicalIcon size={14} /> Missing coverage</p>
          <div className="space-y-2">
            {data.missing_tests.map((item) => (
              <div key={item.source_file} className="rounded-lg border border-border bg-surface-1 px-3 py-2">
                <p className="font-mono text-[11px] text-foreground/85">{item.source_file}</p>
                <p className="mt-1 text-[11px] text-muted-foreground">Suggested: {item.suggested_test_files.join(' or ')}</p>
                <p className="mt-0.5 text-[10px] text-muted-foreground">{item.reason}</p>
              </div>
            ))}
          </div>
        </div>
      )}

      {data.existing_tests.length > 0 && (
        <div className="rounded-xl border border-border bg-surface-1 p-4">
          <p className="mb-2 flex items-center gap-1.5 text-xs font-bold text-foreground"><CheckCircle2 size={14} className="text-success" /> Existing coverage</p>
          <div className="space-y-2">
            {data.existing_tests.map((item) => (
              <div key={item.source_file} className="rounded-lg border border-border bg-surface-2/40 px-3 py-2">
                <p className="font-mono text-[11px] text-foreground/85">{item.source_file}</p>
                <p className="mt-1 text-[11px] text-muted-foreground">{item.tests.join(', ')}</p>
              </div>
            ))}
          </div>
        </div>
      )}

      {data.findings_without_tests.length > 0 && (
        <div className="rounded-xl border border-border bg-surface-1 p-4">
          <p className="mb-2 flex items-center gap-1.5 text-xs font-bold text-foreground"><CircleAlertIcon size={14} className="text-warning" /> Findings on untested code</p>
          <div className="flex flex-wrap gap-1.5">
            {data.findings_without_tests.map((finding) => (
              <span key={finding.finding_id} className={`rounded-md border px-2 py-1 font-mono text-[10px] ${SEVERITY_STYLES[finding.severity] ?? SEVERITY_STYLES.LOW}`}>{finding.file_path}</span>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}

export function ReviewWorkspace({ reviewId }: { reviewId: string }) {
  const [tab, setTab] = useState<WorkspaceTab>('findings');
  const tabs: Array<{ id: WorkspaceTab; label: string; icon: ReactNode }> = [
    { id: 'findings', label: 'Findings', icon: <ShieldAlertIcon size={14} /> },
    { id: 'story', label: 'Story', icon: <BookOpenIcon size={14} /> },
    { id: 'tests', label: 'Test intelligence', icon: <FlaskConicalIcon size={14} /> },
  ];

  return (
    <section className="mt-5 rounded-xl border border-border bg-surface-1 overflow-hidden">
      <div className="flex flex-wrap items-center gap-1 border-b border-border px-3 py-2">
        {tabs.map((item) => (
          <button
            key={item.id}
            type="button"
            onClick={() => setTab(item.id)}
            className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold transition-colors ${tab === item.id ? 'bg-brand/15 text-brand' : 'text-muted-foreground hover:bg-surface-2 hover:text-foreground'}`}
          >
            {item.icon}
            {item.label}
          </button>
        ))}
        <span className="ml-auto pr-1 text-[10px] uppercase tracking-wide text-muted-foreground">Interactive review</span>
      </div>
      <div className="p-4 md:p-5">
        {tab === 'findings' && <FindingsPanel reviewId={reviewId} />}
        {tab === 'story' && <StoryPanel reviewId={reviewId} />}
        {tab === 'tests' && <TestsPanel reviewId={reviewId} />}
      </div>
    </section>
  );
}
