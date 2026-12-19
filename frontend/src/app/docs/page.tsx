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
    href: '/docs/desktop-overview',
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

const SECTION_LABEL = 'font-heading text-[15px] font-semibold tracking-tight text-foreground';

export default function DocsHome() {
  return (
    <div>
      <section aria-labelledby="docs-intro">
        <h1 className="font-heading text-[32px] font-semibold leading-tight tracking-tight text-foreground sm:text-4xl">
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
            className="docs-focus inline-flex min-h-11 items-center gap-2 rounded-full bg-brand-solid px-5 text-sm font-semibold text-brand-foreground shadow-sm transition-[background-color,box-shadow,transform] duration-150 hover:bg-brand-solid-hover hover:shadow-md active:translate-y-px focus-visible:ring-offset-2 focus-visible:ring-offset-background"
          >
            Start 5-Min Quickstart
            <ArrowRight size={15} aria-hidden="true" />
          </Link>
          <Link
            href="/docs/verification-architecture"
            className="docs-focus inline-flex min-h-11 items-center rounded-full border border-[var(--docs-border-strong)] bg-card px-5 text-sm font-semibold text-foreground transition-colors duration-150 hover:border-brand hover:bg-[var(--docs-hover)] active:bg-[var(--docs-accent-soft)] focus-visible:ring-offset-2 focus-visible:ring-offset-background"
          >
            Explore Architecture
          </Link>
        </div>
      </section>

      <section aria-labelledby="docs-features" className="mt-12">
        <h2 id="docs-features" className="font-heading text-xl font-semibold tracking-tight text-foreground">
          What you can do
        </h2>
        <ul className="mt-4 grid list-none gap-4 p-0 sm:grid-cols-2">
          {FEATURES.map((feature) => (
            <li key={feature.title} className="m-0">
              <Link
                href={feature.href}
                className="docs-focus group flex h-full flex-col rounded-2xl border border-[var(--docs-border-strong)] bg-card p-5 no-underline transition-[background-color,border-color,transform,box-shadow] duration-150 hover:-translate-y-0.5 hover:border-brand hover:bg-[var(--docs-hover)] hover:shadow-sm active:translate-y-0 active:bg-[var(--docs-accent-soft)]"
              >
                <h3 className="flex items-center gap-2.5 font-heading text-[15px] font-semibold tracking-tight text-foreground">
                  <feature.icon size={16} aria-hidden="true" className="shrink-0 text-brand" />
                  {feature.title}
                </h3>
                <p className="mt-1.5 flex-1 text-sm leading-relaxed text-muted-foreground">
                  {feature.body}
                </p>
              </Link>
            </li>
          ))}
        </ul>
      </section>

      <section aria-labelledby="docs-start" className="mt-12 border-t border-border pt-8">
        <h2 id="docs-start" className={SECTION_LABEL}>
          Quick launch &amp; mode comparison
        </h2>
        <div className="mt-3">
          <QuickLaunch />
        </div>
      </section>

      <section aria-labelledby="docs-pipeline" className="mt-10 border-t border-border pt-8">
        <h2 id="docs-pipeline" className={SECTION_LABEL}>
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
            className={SECTION_LABEL}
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
                    className="docs-focus group -mx-3 flex items-center gap-4 rounded-xl px-3 py-3.5 transition-colors hover:bg-[var(--docs-hover)] active:bg-[var(--docs-accent-soft)]"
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
