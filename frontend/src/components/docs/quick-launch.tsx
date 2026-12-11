'use client';

import { useState } from 'react';
import Link from 'next/link';
import { Apple, Monitor, Terminal } from 'lucide-react';

const PLATFORMS = [
  {
    id: 'windows',
    label: 'Windows',
    icon: Monitor,
    command: '.\\run.bat',
    alternate: '.\\run.ps1 -Check',
    note: 'cmd.exe hands over to run.ps1 in the same window',
  },
  {
    id: 'macos',
    label: 'macOS',
    icon: Apple,
    command: './run.sh',
    alternate: './run.command',
    note: 'or double-click run.command in Finder',
  },
  {
    id: 'linux',
    label: 'Linux',
    icon: Terminal,
    command: './run.sh',
    alternate: './run.sh --check',
    note: 'chmod +x run.sh first if the shell refuses',
  },
] as const;

type PlatformId = (typeof PLATFORMS)[number]['id'];

const MODES = [
  {
    title: 'Local Workspace',
    href: '/docs/local-repositories',
    points: ['Host checkout, read-only', 'Zero push, no GitHub App', 'Optional zero sign-in'],
  },
  {
    title: 'GitHub App',
    href: '/docs/github-app-setup',
    points: ['Revora-PR installation', 'Webhook-driven PR reviews', 'Summary + inline findings'],
  },
] as const;

/**
 * Product-specific replacement for a generic numbered card row: an OS
 * quick-start switcher and the Local vs GitHub mode comparison.
 */
export function QuickLaunch() {
  const [platform, setPlatform] = useState<PlatformId>('windows');
  const current = PLATFORMS.find((item) => item.id === platform) ?? PLATFORMS[0];

  return (
    <div className="grid gap-y-7 lg:grid-cols-2 lg:divide-x lg:divide-border">
      <section aria-labelledby="quick-launch-title" className="lg:pr-8">
        <h3
          id="quick-launch-title"
          className="font-heading text-[15px] font-semibold tracking-tight text-foreground"
        >
          Quick launch
        </h3>
        <div
          role="tablist"
          aria-label="Operating system"
          className="mt-3 flex flex-wrap gap-1.5"
        >
          {PLATFORMS.map((item) => {
            const Icon = item.icon;
            const active = item.id === platform;
            return (
              <button
                key={item.id}
                type="button"
                role="tab"
                aria-selected={active}
                onClick={() => setPlatform(item.id)}
                className={`inline-flex min-h-9 items-center gap-1.5 rounded-lg border px-2.5 text-[13px] font-medium transition-colors duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand/60 ${
                  active
                    ? 'border-brand/40 bg-brand/10 text-brand-solid'
                    : 'border-border text-muted-foreground hover:text-foreground'
                }`}
              >
                <Icon size={13} aria-hidden="true" />
                {item.label}
              </button>
            );
          })}
        </div>
        <div className="mt-3 rounded-xl bg-[#f8fafc] p-3 dark:bg-[#0b2447]">
          <code className="block overflow-x-auto whitespace-nowrap font-mono text-[13px] font-semibold text-foreground">
            <span aria-hidden="true" className="mr-1.5 select-none text-brand">$</span>
            {current.command}
          </code>
          <p className="mt-1.5 font-mono text-[12px] text-muted-foreground">
            {current.alternate}
          </p>
        </div>
        <p className="mt-3 text-[13px] leading-relaxed text-muted-foreground">{current.note}</p>
        <p className="mt-2 font-mono text-[12px] text-muted-foreground">
          UI <span className="text-brand">:3000</span> · API <span className="text-brand">:8000</span> · Docs{' '}
          <span className="text-brand">:3001</span>
        </p>
        <Link
          href="/docs/launcher-reference"
          className="mt-3 inline-flex text-[13px] font-semibold text-brand transition-colors hover:underline"
        >
          Launcher reference →
        </Link>
      </section>

      <section aria-labelledby="mode-compare-title" className="lg:pl-8">
        <h3
          id="mode-compare-title"
          className="font-heading text-[15px] font-semibold tracking-tight text-foreground"
        >
          Local Workspace or GitHub App
        </h3>
        <div className="mt-3 grid gap-x-6 gap-y-4 sm:grid-cols-2">
          {MODES.map((mode) => (
            <div key={mode.title}>
              <Link href={mode.href} className="font-heading text-[13px] font-semibold tracking-tight text-brand hover:underline">
                {mode.title}
              </Link>
              <ul className="mt-2 space-y-1.5 text-[13px] leading-relaxed text-muted-foreground">
                {mode.points.map((point) => (
                  <li key={point} className="flex gap-1.5">
                    <span aria-hidden="true" className="mt-1.5 h-1 w-1 shrink-0 rounded-full bg-brand" />
                    {point}
                  </li>
                ))}
              </ul>
            </div>
          ))}
        </div>
        <p className="mt-4 border-t border-border pt-3 text-[13px] leading-relaxed text-muted-foreground">
          Both modes share one backend, one review engine and one history. Local
          checkouts are read-only.
        </p>
      </section>
    </div>
  );
}
