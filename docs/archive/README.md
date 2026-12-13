# Historical plans

These documents record design intent at a point in time. They are kept for
context and archaeology, not as current behavior. The code, the as-built docs
under `docs/architecture/`, `docs/features/`, `docs/operations/`,
`docs/development/`, and `docs/reference/`, and `docs/README.md` are the source
of truth.

| Document | Status |
| --- | --- |
| [BYOK LLM Orchestrator plan](byok-orchestrator-plan.md) | Historical. The provider registry, encrypted keys, routing, health, and observability it describes are now implemented; use [providers-and-routing.md](../architecture/providers-and-routing.md). |
| [Prompt Builder Engine plan](prompt-builder-engine-plan.md) | Historical. The `prompt_engine/` module exists and has evolved; use [review-engine.md](../architecture/review-engine.md) and the module source. |
| [kLLM Cloud in automatic Review routing](kllm-cloud-review-routing.md) | Archived. Records the routing behaviour and an open product question; verify against `model_router.py` and [providers-and-routing.md](../architecture/providers-and-routing.md). |

Rules:

- Do not copy examples from these plans into code or current docs without
  verifying them against the source.
- Do not link to them as if they describe the current implementation.
- Historical plans may contain outdated vendor names, file layouts, or APIs.
