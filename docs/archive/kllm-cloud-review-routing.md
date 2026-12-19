# kLLM Cloud in automatic Review routing (F-09)

> **Archived.** This records the routing behaviour and the open product question
> at the time of writing. It is not a statement about current behaviour; verify
> everything against `backend/app/services/model_router.py` and
> [providers-and-routing.md](../architecture/providers-and-routing.md).

Status at the time of writing: **product decision pending**. The document exists
so the product owner can decide whether automatic Cloud selection is acceptable
before kLLM Cloud is enabled in production.

## Behaviour at the time of writing

1. A Review resolves its provider/model through the existing pipeline, which
   ultimately calls `model_router.route(db, user_id, feature, ...)`.
2. An explicit repository mapping or user routing preference is used when one
   exists and is valid. An explicit `kllm-cloud:<model>` mapping is accepted by
   the repository configuration endpoint; saving it runs the Cloud review gate
   (`ensure_model_ready(..., surface="review")`), so an unapproved, disabled,
   review-disabled, removed, unconfigured or unreachable model is rejected. The
   local kLLM readiness gate is never consulted for Cloud.
3. When no explicit preference resolves, Cloud participates as a normal managed
   candidate when:
   - `KLLM_CLOUD_ENABLED=true` in the backend environment;
   - the seeded `kllm-cloud` provider row is enabled and `available` (it is
     seeded disabled, so an administrator must enable it);
   - at least one model is administrator-approved, not disabled, and has
     `review_enabled=true` (approval is deny-by-default and the Chat/Review
     flags are independent).

   Runtime readiness, relay reachability and current catalogue membership are
   re-checked immediately before the inference call by the same Cloud gate. A
   removed, disabled or unapproved model is a definitive failure; a relay
   outage is transient and fails closed without substituting a different model.
4. Cloud routes are priced with their own explicit rate (default 0.0, or the
   operator-configured per-1K rate) and sorted with every other candidate by
   estimated cost. Because the default cost is zero, an approved Cloud model
   can sort ahead of paid user-key providers when no preference overrides it.
5. If Cloud is disabled or its provider row is unavailable, it contributes no
   candidates and routing continues with the other providers. If the execution
   gate fails, the request fails closed; it never substitutes a different Cloud
   model for a requested one. When the repository has opted into
   `fallback_enabled`, the existing fallback may choose another eligible
   provider only for a definitive failure, never for an ambiguous relay read.

## Approval implications

- Approving a model for Chat alone never makes it eligible for Reviews, and
  vice versa. Enabling Reviews is a separate, explicit admin action.
- Because automatic routing can therefore select Cloud without a per-review
  user choice, enabling `review_enabled` on an approved model is also an
  opt-in to *automatic* Review traffic (and relay quota consumption) for that
  model.
- Revoking approval, disabling the model, or switching off the provider removes
  it from subsequent routing decisions; in-flight requests are unaffected.
- Explicit Cloud **review mappings** are supported: the repository
  configuration endpoint validates the exact namespaced model through the
  Cloud review gate and re-runs that gate before execution. Automatic routing
  and an explicit user/repository preference therefore reach Cloud through the
  same approval and per-surface checks.

## Product decision needed before deployment

Choose one of the following and record it before enabling kLLM Cloud Reviews in
production:

1. **Accept automatic selection.** Cloud is another approved, cost-sorted
   candidate; zero cost makes it a likely default. This is the current
   automatic-routing behaviour.
2. **Require explicit opt-in for automatic routing.** Only route Reviews to
   Cloud when the user or repository explicitly selected a Cloud model.
   Explicit Cloud mappings already work today; this option would require a
   routing change so unsolicited Reviews skip Cloud.
3. **Keep Cloud Reviews off at launch.** Approve models for Chat only until the
   policy above is settled.

No routing change is implied by this document. Today automatic selection is
option 1, while explicit Cloud review mappings are also supported through the
same Cloud gate.

