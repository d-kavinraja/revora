'use client';

import { ASSETS } from './assets';
import { BloomProviders } from './bloom-providers';
import { Split } from './bloom-split';

/**
 * Fact-derived stats only — no fabricated user metrics. Counts mirror the
 * shipped code: 14 AI integrations (13 seeded provider rows plus xAI/Grok
 * keys), 8 code-graph builders (`app/indexing/indexer.py`), 11
 * repo-intelligence detectors (`app/intelligence/engine.py`), and 9 pipeline
 * stages (`app/pipeline/orchestrator.py`).
 */
const CARDS = [
  { label: 'AI Integrations', to: 14, dec: 0, suf: '', initial: '0' },
  { label: 'Code Graph Modules', to: 8, dec: 0, suf: '', initial: '0' },
  { label: 'Repo Detectors', to: 11, dec: 0, suf: '', initial: '0' },
  { label: 'Pipeline Stages', to: 9, dec: 0, suf: '', initial: '0' },
] as const;

export function BloomStats() {
  return (
    <section className="stats" id="stats">
      <div className="sq-field" data-count="22" aria-hidden="true" />

      <div className="tree-wrap" aria-hidden="true">
        {/* eslint-disable-next-line @next/next/no-img-element -- remote CloudFront watercolor asset */}
        <img id="tree" className="tree" src={ASSETS.TREE} alt="" />
      </div>

      <div className="stats-inner">
        <span className="pill reveal">Open source · Bring your own key</span>

        <Split className="h2 split stats-title">
          Repository-aware review,
          <br />
          before it ships.
        </Split>

        <div className="cards">
          {CARDS.map((card) => (
            <div
              key={card.label}
              className="card"
              data-to={card.to}
              data-dec={card.dec}
              data-suf={card.suf}
            >
              <small>{card.label}</small>
              <b>{card.initial}</b>
            </div>
          ))}
        </div>

        <div className="cards-shadow" aria-hidden="true" />

        <div className="logos-wrap">
          <div className="band" id="band" aria-hidden="true" />
          <BloomProviders />
        </div>
      </div>
    </section>
  );
}
