'use client';

import Link from 'next/link';

import { REVORA } from '@/lib/site';
import { ASSETS } from './assets';
import { Split } from './bloom-split';

/**
 * Setup section. Answers "how do I run it?" for both supported paths without
 * inventing a new visual language: it reuses the `models` grid, cards, lists
 * and action links, and the project-root `.env` / `backend/.env` split that
 * `docker-compose.yml` and the launchers actually implement.
 */
const DOC_LINKS = [
  { label: 'Documentation index', href: REVORA.github.docs },
  { label: 'Architecture', href: `${REVORA.github.blob}/docs/architecture/overview.md` },
  { label: 'Local Review', href: `${REVORA.github.blob}/docs/features/local-review.md` },
  { label: 'Troubleshooting', href: `${REVORA.github.blob}/docs/operations/troubleshooting.md` },
  { label: 'Security policy', href: REVORA.github.security },
] as const;

export function BloomSetup() {
  return (
    <section className="setup" id="setup">
      <div className="sq-field" data-count="16" aria-hidden="true" />

      <div className="setup-cloud" aria-hidden="true">
        {/* eslint-disable-next-line @next/next/no-img-element -- remote CloudFront watercolor asset */}
        <img className="drift-b" src={ASSETS.CLOUD_A} alt="" />
        <div className="glass" style={{ left: '16%', top: '30%', width: '15%' }} />
        <div className="glass" style={{ left: '42%', top: '58%', width: '12%' }} />
        <div className="glass" style={{ left: '66%', top: '22%', width: '13%' }} />
      </div>

      <div className="section-head">
        <span className="pill reveal">Get started</span>
        <Split className="h2 split">Run it yourself in minutes.</Split>
      </div>

      <div className="models-grid">
        <article className="model-card">
          <span className="glass model-glass" aria-hidden="true" />
          <span className="pill">Docker Compose</span>
          <h3>One command, full stack.</h3>
          <p>
            Clone the repository, copy <code>compose.env.example</code> to the project-root{' '}
            <code>.env</code>, add your secrets, then run{' '}
            <code>docker compose up --build</code>.
          </p>
          <ul className="model-list" aria-label="Docker Compose setup facts">
            <li>Root .env</li>
            <li>PostgreSQL + Redis</li>
            <li>UI :3000, API /readyz</li>
          </ul>
          <a
            className="model-action"
            href={`${REVORA.github.repo}#quick-start`}
            target="_blank"
            rel="noopener noreferrer"
          >
            Compose quick start →
          </a>
        </article>

        <article className="model-card">
          <span className="glass model-glass" aria-hidden="true" />
          <span className="pill">Local launcher</span>
          <h3>No Docker, no database server.</h3>
          <p>
            Run <code>./run.sh</code> on macOS or Linux, or <code>run.bat</code> on Windows.
            The launcher creates <code>backend/.env</code>, installs dependencies, runs
            migrations and starts both services.
          </p>
          <ul className="model-list" aria-label="Launcher setup facts">
            <li>backend/.env</li>
            <li>SQLite + JSON default</li>
            <li>PostgreSQL optional</li>
          </ul>
          <a
            className="model-action"
            href={`${REVORA.github.repo}#quick-start`}
            target="_blank"
            rel="noopener noreferrer"
          >
            Launcher quick start →
          </a>
        </article>

        <article className="model-card">
          <span className="glass model-glass" aria-hidden="true" />
          <span className="pill">Then configure</span>
          <h3>Add a key and review.</h3>
          <p>
            Open Settings → Providers to add any supported key and route a model per
            repository. Then open a pull request, or enable local repositories on the host
            and start a read-only Local Review.
          </p>
          <ul className="model-list" aria-label="Included product surfaces">
            <li>Temporary &amp; persistent Chat</li>
            <li>Usage analytics &amp; admin console</li>
            <li>Keys encrypted at rest</li>
          </ul>
          <Link className="model-action" href="/settings/providers">
            Provider setup →
          </Link>
        </article>
      </div>

      <div className="models-actions">
        {DOC_LINKS.map((doc) => (
          <a
            key={doc.label}
            href={doc.href}
            target="_blank"
            rel="noopener noreferrer"
          >
            {doc.label} ↗
          </a>
        ))}
      </div>
    </section>
  );
}
