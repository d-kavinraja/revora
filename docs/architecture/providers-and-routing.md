# Providers and routing

Revora is bring-your-own-key. Every review and chat request executes under a
provider, model, and key that the user or repository resolved. There is no
Revora-hosted quota and no silent model switching.

Source modules:

- `backend/app/services/provider_registry.py` — seeded provider catalogue.
- `backend/app/services/model_router.py` — candidate resolution.
- `backend/app/services/model_discovery.py` — model catalog sync.
- `backend/app/services/model_endpoints.py` — OpenAI-compatible endpoints.
- `backend/app/api/v1/endpoints/{api_keys,providers,routing}.py` — management API.
- `backend/app/ai/llm.py` — LiteLLM call and provider-specific normalization.

This page absorbs the former `model-endpoints.md`.

## Provider catalogue

Seeded by migrations:

| Provider | Notes |
| --- | --- |
| OpenAI | BYOK |
| Anthropic / Claude | BYOK |
| Google Gemini | BYOK |
| Groq | BYOK, first-class |
| DeepSeek | BYOK |
| OpenRouter | BYOK |
| TrustedRouter | BYOK, OpenAI-compatible, keys checked without a completion |
| AI API (aiapi.network) | BYOK, OpenAI-compatible, keys checked without a completion |
| Cohere | BYOK |
| Mistral | BYOK |
| Ollama | BYOK/local endpoint |
| Ollama Cloud | BYOK |
| NVIDIA NIM | BYOK |
| kLLM | Managed, server-owned, disabled by default |
| kLLM Cloud | Managed relay, disabled by default, per-model approval |

Grok/xAI keys use the supported key provider `grok`; LiteLLM calls are
normalized to the `xai/` model prefix. It is not a separate seeded provider row
in the original registry migration.

The in-app **Providers** page is the source of truth for what a deployment
actually offers. A provider row can be disabled, marked unavailable, or
restricted to specific features.

## Keys

- Stored encrypted at rest with `ENCRYPTION_KEY` (Fernet).
- Never returned by any API, log, diagnostic, or frontend state.
- Support create, rotate, enable/disable, and per-key health checks.
- Provider keys are **not** read from `.env`. Add them in the running app under
  **Settings → Providers** and **Settings → API keys**.
- No provider key is required to start Revora; at least one usable provider is
  required before a review or chat request can execute.

API: `backend/app/api/v1/endpoints/api_keys.py`. Supported key providers are
validated there (for example OpenAI `sk-`, Anthropic `sk-ant-`, Groq `gsk_`,
Grok `xai-`, NVIDIA `nvapi-`).

## Routing

`model_router.route(db, user_id, feature, ...)` returns ranked `ModelRoute`
candidates. The execution context is resolved once per run.

| Mode | Behavior |
| --- | --- |
| Explicit repository mapping | Provider/model/key pinned per repository; fail-fast, zero fallback |
| User routing preference | One resolved provider per feature; transient-only retries |
| Nothing configured | The review stops with an actionable error; no model is guessed |

Optional repository fallback (`fallback_enabled`) tries up to two ranked
alternatives, one attempt each. It never rewrites the saved mapping.

Feature requirements and per-model overrides are applied before candidates are
returned. A disabled model is skipped without disabling its provider.

Routing API (`backend/app/api/v1/endpoints/routing.py`):

- `GET /api/v1/routing/routes`
- `GET /api/v1/routing/models-per-provider`
- `GET /api/v1/routing/recommend/{feature}`
- `GET /api/v1/routing/preferences`
- `PUT /api/v1/routing/preferences`

The frontend pages are `/settings/routing` and `/settings/providers`.

## Managed inference

### kLLM

- Server-owned provider (`is_managed=true`), never accepts a user API key.
- Requires both `KLLM_ENABLED=true` and an admin enabling the seeded `kllm`
  provider.
- Runs on the operator's machine (default `http://127.0.0.1:8080`); loopback
  needs no gateway key.
- Model readiness/autoload, telemetry, and activity are managed by the backend.
- Primary managed-inference path; optional.

### kLLM Cloud

- Independent managed relay in front of a pool of kLLM backends.
- Requires `KLLM_CLOUD_ENABLED=true`, the seeded `kllm-cloud` provider enabled by
  an admin, and per-model approval.
- Approval is deny-by-default; Chat and Review eligibility are independent
  per-model flags.
- Only `/v1/models`, `/health`, and `/v1/chat/completions` are used.
- Readiness is pool-wide ("some backend warm"); requests may queue.
- Never required for local kLLM or BYOK.

Automatic Review routing through kLLM Cloud is documented separately because it
is an open product decision; the archived analysis is
[kllm-cloud-review-routing.md](../archive/kllm-cloud-review-routing.md).

## OpenAI-compatible endpoints

A custom key row uses:

- `provider="openai_compatible"`
- `endpoint_kind="openai_compatible"`
- required `base_url` with an explicit API prefix such as `/v1`
- optional encrypted API key (for unauthenticated local servers)

Validation (`app/security/url_validator.py`, `app/services/model_endpoints.py`):

- Credentials, fragments, non-HTTP(S) schemes, and metadata/link-local addresses
  are always rejected.
- Cloud accepts public HTTPS only; an allowlist never bypasses the private
  address check.
- Self-hosted/local may use private or loopback endpoints when
  `ALLOW_PRIVATE_MODEL_ENDPOINTS=true` or the host is in
  `MODEL_ENDPOINT_ALLOWLIST`.
- Plain HTTP is permitted only for those private endpoints.
- Redirects are bounded and disabled by default; discovery responses are
  size- and time-capped.
- `POST /api/v1/api-keys/probe` performs a bounded `/models` probe.

Residual risk: DNS can change between validation and the HTTP call. Deployments
should also enforce egress firewall policy that blocks metadata and internal
ranges.

## Provider-authoring checklist

Before adding a provider:

1. Confirm LiteLLM supports it and choose the correct `litellm_provider`.
2. Add a seed migration (or extend the local seed) with name, slug, display
   name, default model, and capability flags.
3. Add key validation/prefix rules in `api_keys.py` only if the provider has a
   recognizable key format.
4. Add model discovery/normalization in `model_discovery.py` if the provider
   needs a prefix or catalog endpoint.
5. Do not hardcode it in the review pipeline, prompt builder, or frontend.
6. Do not make it mandatory; a deployment may enable any subset.

## Provider independence checks

- No active provider key belongs in `.env.example`.
- No docs may say a single provider is required.
- Managed providers (kLLM / kLLM Cloud) are optional and disabled by default.
- BYOK-only deployments are valid and must not claim managed availability.
