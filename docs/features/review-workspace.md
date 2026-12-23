# Review workspace

The interactive review workspace extends the existing review detail page. It
reads persisted verification output; it does not create a second review
engine.

## Findings and feedback

`GET /api/v1/reviews/{review_id}/findings` returns findings from the latest
verification execution that has results, plus evidence and the current user's
feedback. Findings are sorted by severity and confidence.

`POST /api/v1/reviews/{review_id}/findings/{finding_id}/feedback` upserts a
verdict (`acknowledged`, `false_positive`, or `resolved`) and an optional note
for the current user. `DELETE` on the same route clears it. Feedback is
owner-scoped and never mutates the underlying verification result.

## Story mode

`GET /api/v1/reviews/{review_id}/story` groups changed files into ordered
chapters with per-chapter additions, deletions, risk, and finding counts.
Changed-file metadata comes from the GitHub API when available. When it is
not available, story mode falls back to the files referenced by findings and
labels the response `findings_only`.

## Test intelligence

`GET /api/v1/reviews/{review_id}/test-intelligence` combines changed files,
findings, and the indexed `test_graph` to report existing test relations,
missing coverage, suggested test paths, and findings on untested code. It is
deterministic and does not run repository tests or install dependencies.

## Review policy

Repository policy is stored in `repository_review_policies` and exposed via
`GET/PUT /api/v1/repositories/{id}/review-policy`. The startup catalog is
available at `GET /api/v1/repositories/review-policy/catalog`. Policy rules
are appended to the existing prompt builder's repository rules. Personas,
agents, and skills are prompt lenses, not a separate agent runtime.

Selected skills add versioned criteria to the repository rules. The
`loading_repository_rules` event includes `skill_versions`, and completed
execution stats store the same map under `review_skills`. Only selected
skills appear there. See [Review skills and detectors](../development/review-skills.md).

## Related

- [Review engine](../architecture/review-engine.md) — the pipeline that produces
  the verification output this workspace reads.
- [Providers and routing](../architecture/providers-and-routing.md) — the
  provider/model resolution used by reviews.

