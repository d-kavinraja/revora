'use client';

import { useEffect, useState } from 'react';

import type { DocHeading } from '@/lib/docs-toc';

/**
 * "On this page" navigation with scroll-spy, styled after the reference:
 * a quiet vertical rail where subsections join with a short horizontal tick.
 */
export function DocsToc({ headings }: { headings: DocHeading[] }) {
  const [activeId, setActiveId] = useState<string | null>(headings[0]?.id ?? null);

  useEffect(() => {
    if (headings.length === 0) return;
    const observer = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) {
          if (entry.isIntersecting) {
            setActiveId(entry.target.id);
          }
        }
      },
      { rootMargin: '-96px 0px -70% 0px', threshold: 0 },
    );
    for (const heading of headings) {
      const el = document.getElementById(heading.id);
      if (el) observer.observe(el);
    }
    return () => observer.disconnect();
  }, [headings]);

  if (headings.length < 2) return null;

  return (
    <nav aria-label="On this page" className="text-[13px]">
      <p className="flex items-center gap-1.5 font-medium text-foreground">
        <span aria-hidden="true" className="text-muted-foreground">☰</span>
        On this page
      </p>
      <ol className="mt-3 space-y-0.5 border-l border-border">
        {headings.map((heading) => {
          const active = activeId === heading.id;
          return (
            <li key={heading.id} className="relative">
              <a
                href={`#${heading.id}`}
                aria-current={active ? 'true' : undefined}
                onClick={() => setActiveId(heading.id)}
                className={`docs-focus -ml-px block truncate border-l py-1 pr-2 transition-colors duration-150 ${
                  heading.level === 4
                    ? 'pl-10 before:absolute before:left-0 before:top-1/2 before:h-px before:w-7 before:bg-border'
                    : heading.level === 3
                      ? 'pl-7 before:absolute before:left-0 before:top-1/2 before:h-px before:w-4 before:bg-border'
                      : 'pl-3.5'
                } ${
                  active
                    ? 'border-brand bg-[var(--docs-accent-soft)] font-semibold text-brand'
                    : 'border-transparent text-muted-foreground hover:bg-[var(--docs-hover)] hover:text-foreground active:bg-[var(--docs-accent-soft)]'
                }`}
              >
                {heading.text}
              </a>
            </li>
          );
        })}
      </ol>
    </nav>
  );
}
