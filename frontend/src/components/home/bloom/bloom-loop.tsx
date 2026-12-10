'use client';

import { ASSETS } from './assets';
import { Split } from './bloom-split';

const STEPS = [
  {
    n: '1',
    title: 'Pick your change',
    body: 'Review a GitHub pull request through the Revora-PR app, or start a Local Review on uncommitted changes in your own checkout.',
    cloud: ASSETS.CLOUD_B,
  },
  {
    n: '2',
    title: 'Repo deep-read',
    body: 'Revora indexes the repository — 11 repo-intelligence detectors and 8 code-graph modules — then retrieves the context each finding needs.',
    cloud: ASSETS.CLOUD_A,
  },
  {
    n: '3',
    title: 'Verified findings',
    body: 'Every finding is checked against the code before it is posted to the PR or shown in the review workspace. Re-runs keep a full history.',
    cloud: ASSETS.CLOUD_B,
  },
] as const;

export function BloomLoop() {
  return (
    <section className="loop" id="loop">
      <div className="loop-cloud" data-par="-50" aria-hidden="true">
        {/* eslint-disable-next-line @next/next/no-img-element -- remote CloudFront watercolor asset */}
        <img className="drift-a" src={ASSETS.CLOUD_A} alt="" />
        <div className="glass" style={{ left: '6%', top: '30%', width: '15%' }} />
        <div className="glass" style={{ left: '23%', top: '58%', width: '13%' }} />
        <div className="glass" style={{ left: '38%', top: '24%', width: '13%' }} />
      </div>

      <div className="loop-head">
        <span className="pill reveal">How it works</span>
        <Split className="h2 split">
          Revora reads your whole repo
          <br />
          before it reviews a change.
        </Split>
      </div>

      <div className="track" id="track">
        {STEPS.map((step, index) => (
          <div
            key={step.n}
            className={`panel${index === 0 ? ' is-active' : ''}`}
            tabIndex={0}
            aria-label={`Step ${step.n}: ${step.title}`}
          >
            <div className="panel-in">
              <span className={`num num-${step.n}`}>{step.n}</span>
              <div className="step">
                {/* eslint-disable-next-line @next/next/no-img-element -- remote CloudFront watercolor asset */}
                <img className="mini-cloud" src={step.cloud} alt="" aria-hidden="true" />
                <h3>{step.title}</h3>
                <p>{step.body}</p>
              </div>
            </div>
          </div>
        ))}
      </div>
    </section>
  );
}
