import Link from 'next/link';
import type { Metadata } from 'next';
import { ArrowRight, Boxes, Database, FolderGit2, Monitor, ShieldCheck, UserRoundPlus } from 'lucide-react';
import { FaGithub } from 'react-icons/fa6';

import { DOC_BY_SLUG, DOC_SECTIONS } from '@/lib/docs-content';
import { QuickLaunch } from '@/components/docs/quick-launch';

export const metadata: Metadata = {
  title: 'Documentation',
  description:
    'Setup, workflows and architecture for Revora: self-hosted, repository-aware AI code review for GitHub pull requests and local checkouts.',
};

const FEATURES = [
  {
    title: 'First Run & Admin',
    body: 'Create the administrator, edit environment files from the portal, restart safely, and recover a lost password.',
    href: '/docs/first-run-setup',
    icon: UserRoundPlus,
  },
  {
    title: 'Local Workspace',
    body: 'Connect a checkout on this host, inspect commits, and run a review without a GitHub App. Read-only, zero push.',
    href: '/docs/local-repositories',
    icon: FolderGit2,
  },
  {
    title: 'GitHub App & PR Reviews',
    body: 'Install Revora-PR, sign in with GitHub OAuth, and let webhooks review every pull request.',
    href: '/docs/github-app-setup',
    icon: FaGithub,
  },
  {
    title: 'Providers & kLLM',
    body: 'Bring your own key: Groq, Gemini, OpenAI-compatible endpoints, or local kLLM models.',
    href: '/docs/providers-and-kllm',
    icon: Boxes,
  },
  {
    title: 'Storage & Migrations',
    body: 'Run local-first on SQLite and JSON, move to PostgreSQL when you need it, and keep a backup at every step.',
    href: '/docs/storage-and-migrations',
    icon: Database,
  },
  {
    title: 'Verification',
    body: 'Every finding is re-checked against the source, de-duplicated and ranked before it is shown.',
    href: '/docs/verification-architecture',
    icon: ShieldCheck,
  },
  {
    title: 'Desktop App',
    body: 'Revora Cloud Desktop for Windows, macOS and Linux: downloads, checksums, and per-platform installation guides.',
    href: '/desktop',
    icon: Monitor,
  },
] as const;

const PIPELINE = [
  'Clone / open',
  'Index',
  'Intelligence',
  'Retrieve',
  'Prompt',
  'LLM call',
  'Verify',
  'Publish',
] as const;

export default function DocsHome() {
  return (
    <div>
      <section aria-labelledby="docs-intro">
        <h1 className="font-heading text-[32px] font-semibold leading-tight tracking-tight text-[#0d47a1] sm:text-4xl dark:text-[#e3f2fd]">
          Revora Documentation
        </h1>
        <p className="mt-3 max-w-[62ch] text-pretty text-[17px] leading-relaxed text-muted-foreground">
          Setup, workflows and architecture for self-hosted,
          repository-aware AI code review — for GitHub pull requests and local
          checkouts alike.
        </p>
        <div className="mt-6 flex flex-wrap gap-3">
          <Link
            href="/docs/quickstart"
            className="inline-flex min-h-11 items-center gap-2 rounded-full bg-brand-solid px-5 text-sm font-semibold text-brand-foreground shadow-sm transition-all hover:bg-brand-solid-hover hover:shadow-md active:translate-y-px focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand/60 focus-visible:ring-offset-2 focus-visible:ring-offset-background"
          >
            Start 5-Min Quickstart
            <ArrowRight size={15} aria-hidden="true" />
          </Link>
          <Link
            href="/docs/verification-architecture"
            className="inline-flex min-h-11 items-center rounded-full border border-border bg-card px-5 text-sm font-semibold text-foreground transition-colors hover:border-brand/40 hover:bg-muted focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand/60 focus-visible:ring-offset-2 focus-visible:ring-offset-card dark:border-[#90caf9]/35 dark:bg-white/[0.06] dark:hover:bg-white/[0.1]"
          >
            Explore Architecture
          </Link>
        </div>
      </section>

      <section aria-labelledby="docs-features" className="mt-12">
        <h2 id="docs-features" className="font-heading text-xl font-semibold tracking-tight">
          What you can do
        </h2>
        <ul className="mt-4 grid list-none gap-4 p-0 sm:grid-cols-2">
          {FEATURES.map((feature) => (
            <li key={feature.title} className="m-0">
              <Link
                href={feature.href}
                className="group flex h-full flex-col rounded-2xl border border-border bg-card p-5 no-underline shadow-none transition-[background-color,border-color,transform] duration-150 hover:-translate-y-0.5 hover:border-transparent hover:bg-[#0d47a1] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand/60 dark:hover:bg-[#1565c0]"
              >
                <h3 className="flex items-center gap-2.5 font-heading text-[15px] font-semibold tracking-tight text-foreground transition-colors duration-150 group-hover:text-[#e3f2fd]">
                  <feature.icon
                    size={16}
                    aria-hidden="true"
                    className="shrink-0 text-brand transition-colors duration-150 group-hover:text-[#e3f2fd]"
                  />
                  {feature.title}
                </h3>
                <p className="mt-1.5 flex-1 text-sm leading-relaxed text-muted-foreground transition-colors duration-150 group-hover:text-[#bbdefb]">
                  {feature.body}
                </p>
              </Link>
            </li>
          ))}
        </ul>
      </section>

      <section aria-labelledby="docs-start" className="mt-12 border-t border-border pt-8">
        <h2 id="docs-start" className="font-heading text-[11px] font-semibold uppercase tracking-[0.14em] text-muted-foreground">
          Quick launch & mode comparison
        </h2>
        <div className="mt-3">
          <QuickLaunch />
        </div>
      </section>

      <section aria-labelledby="docs-pipeline" className="mt-10 border-t border-border pt-8">
        <h2 id="docs-pipeline" className="font-heading text-[11px] font-semibold uppercase tracking-[0.14em] text-muted-foreground">
          The review pipeline
        </h2>
        <ol className="mt-4 flex flex-wrap items-center gap-x-2 gap-y-2">
          {PIPELINE.map((stage, index) => (
            <li key={stage} className="flex items-center gap-2">
              <span className="rounded-lg border border-border bg-card px-2.5 py-1.5 font-mono text-xs text-foreground">
                {stage}
              </span>
              {index < PIPELINE.length - 1 ? (
                <span aria-hidden="true" className="text-muted-foreground">→</span>
              ) : null}
            </li>
          ))}
        </ol>
      </section>

      {DOC_SECTIONS.map((section) => (
        <section
          key={section.title}
          aria-labelledby={`docs-section-${section.title.replace(/\s+/g, '-').toLowerCase()}`}
          className="mt-10 border-t border-border pt-8"
        >
          <h2
            id={`docs-section-${section.title.replace(/\s+/g, '-').toLowerCase()}`}
            className="font-heading text-[11px] font-semibold uppercase tracking-[0.14em] text-muted-foreground"
          >
            {section.title}
          </h2>
          <ul className="mt-2 divide-y divide-border">
            {section.slugs.map((slug) => {
              const doc = DOC_BY_SLUG[slug];
              const href = slug === 'intro' ? '/docs' : `/docs/${slug}`;
              return (
                <li key={slug}>
                  <Link
                    href={href}
                    className="group flex items-center gap-4 py-3.5 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand/60 focus-visible:ring-inset"
                  >
                    <span className="min-w-0 flex-1">
                      <span className="block truncate font-heading text-[15px] font-semibold tracking-tight text-foreground transition-colors group-hover:text-brand">
                        {doc.title}
                      </span>
                      <span className="mt-0.5 line-clamp-2 block text-sm leading-relaxed text-muted-foreground">
                        {doc.description}
                      </span>
                    </span>
                    <ArrowRight
                      size={16}
                      aria-hidden="true"
                      className="shrink-0 text-muted-foreground transition-transform group-hover:translate-x-0.5 group-hover:text-brand"
                    />
                  </Link>
                </li>
              );
            })}
          </ul>
        </section>
      ))}
    </div>
  );
}
