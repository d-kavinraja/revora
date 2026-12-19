'use client';

import { useRef, useState, type KeyboardEvent } from 'react';
import Link from 'next/link';
import { Apple, Monitor, Terminal } from 'lucide-react';

const PLATFORMS = [
  {
    id: 'windows',
    label: 'Windows',
    icon: Monitor,
    prompt: '>',
    command: '.\\run.bat',
    alternate: '.\\run.ps1 -Check',
    note: 'Run in cmd.exe or PowerShell; run.bat hands over to run.ps1 in the same window.',
  },
  {
    id: 'macos',
    label: 'macOS',
    icon: Apple,
    prompt: '$',
    command: './run.sh',
    alternate: './run.command',
    note: 'or double-click run.command in Finder',
  },
  {
    id: 'linux',
    label: 'Linux',
    icon: Terminal,
    prompt: '$',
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
 * OS quick-start switcher and the Local vs GitHub mode comparison. Tabs use
 * roving focus: Left/Right moves selection, Enter/Space selects.
 */
export function QuickLaunch() {
  const [platform, setPlatform] = useState<PlatformId>('windows');
  const tabRefs = useRef<Record<PlatformId, HTMLButtonElement | null>>({
    windows: null,
    macos: null,
    linux: null,
  });
  const current = PLATFORMS.find((item) => item.id === platform) ?? PLATFORMS[0];

  const onTabKeyDown = (event: KeyboardEvent<HTMLButtonElement>, index: number) => {
    const keys = ['ArrowRight', 'ArrowLeft', 'Home', 'End'];
    if (!keys.includes(event.key)) return;
    event.preventDefault();
    let next = index;
    if (event.key === 'ArrowRight') next = (index + 1) % PLATFORMS.length;
    if (event.key === 'ArrowLeft') next = (index - 1 + PLATFORMS.length) % PLATFORMS.length;
    if (event.key === 'Home') next = 0;
    if (event.key === 'End') next = PLATFORMS.length - 1;
    const id = PLATFORMS[next].id;
    setPlatform(id);
    tabRefs.current[id]?.focus();
  };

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
          {PLATFORMS.map((item, index) => {
            const Icon = item.icon;
            const active = item.id === platform;
            return (
              <button
                key={item.id}
                ref={(node) => {
                  tabRefs.current[item.id] = node;
                }}
                type="button"
                role="tab"
                id={`platform-tab-${item.id}`}
                aria-selected={active}
                aria-controls="platform-panel"
                tabIndex={active ? 0 : -1}
                onClick={() => setPlatform(item.id)}
                onKeyDown={(event) => onTabKeyDown(event, index)}
                className={`docs-focus inline-flex min-h-9 items-center gap-1.5 rounded-lg border px-2.5 text-[13px] transition-colors duration-150 ${
                  active
                    ? 'border-brand bg-[var(--docs-accent-soft)] font-semibold text-brand'
                    : 'border-[var(--docs-border-strong)] text-muted-foreground hover:bg-[var(--docs-hover)] hover:text-foreground active:bg-[var(--docs-accent-soft)]'
                }`}
              >
                <Icon size={13} aria-hidden="true" />
                {item.label}
              </button>
            );
          })}
        </div>
        <div
          id="platform-panel"
          role="tabpanel"
          aria-labelledby={`platform-tab-${current.id}`}
          className="mt-3 rounded-xl border border-border bg-[var(--docs-code-bg)] p-3"
        >
          <code className="block overflow-x-auto whitespace-nowrap font-mono text-[13px] font-semibold text-[var(--docs-code-fg)]">
            <span aria-hidden="true" className="mr-1.5 select-none text-brand">
              {current.prompt}
            </span>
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
          className="docs-focus mt-3 inline-flex rounded-sm text-[13px] font-semibold text-brand transition-colors hover:underline active:text-[var(--docs-accent-solid)]"
        >
          Launcher reference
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
              <Link
                href={mode.href}
                className="docs-focus rounded-sm font-heading text-[13px] font-semibold tracking-tight text-brand hover:underline active:text-[var(--docs-accent-solid)]"
              >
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
