---
id: providers-and-kllm
title: AI Providers & kLLM Configuration
slug: /providers-and-kllm
section: Core Workflows
order: 7
description: Connect BYOK providers, OpenAI-compatible endpoints, local kLLM models, and manage API keys and routing.
---

# AI Providers & kLLM Configuration

Revora is provider-neutral: nothing is hardcoded, and keys are entered in the
app, encrypted at rest (`ENCRYPTION_KEY`), and never returned by the API.

## Connect a provider

1. Open **Settings → Providers**.
2. Enable a provider and save the API key in **Settings → API keys** (keys can be
   rotated, disabled and health-checked).
3. Open **Settings → Routing** to choose which model serves reviews, chat and
   other features, or map a model per repository.

Seeded providers include OpenAI, Anthropic, Gemini, Groq, DeepSeek, OpenRouter,
TrustedRouter, AI API (aiapi.network), Cohere, Mistral, Ollama / Ollama Cloud,
NVIDIA NIM, kLLM and kLLM Cloud.

No provider key is required to start Revora; one is required before the first
review or chat request.

### TrustedRouter

[TrustedRouter](https://trustedrouter.com/docs?utm_source=revora) is an
OpenAI-compatible gateway to models from many providers. Pick **TrustedRouter**
in **Settings → API keys** and paste a key from the
[TrustedRouter console](https://trustedrouter.com/console/api-keys?utm_source=revora).

- The model picker lists every model with text output from the
  [public model list](https://api.trustedrouter.com/v1/models), with its context
  window. Model ids look like `anthropic/claude-sonnet-5.5` or
  `deepseek/deepseek-v4-flash`.
- Checking a key uses `GET /v1/key` and never runs a completion.
- Reviews use the output limit the list publishes for the chosen model.

### AI API (aiapi.network)

[AI API (aiapi.network)](https://docs.aiapi.network/quickstart) is a hosted,
OpenAI-compatible API to models from several labs. Pick **AI API
(aiapi.network)** in **Settings → API keys** and paste a key from the
[keys page](https://aiapi.network/keys).

- The model picker lists every text model the key can use, with its context
  window. Model ids look like `deepseek-v4.1-flash` or `glm-5.3-flash`.
- Checking a key uses `GET /v1/models` and never runs a completion.
- Reviews use the output limit the list publishes for the chosen model.

## OpenAI-compatible endpoints

BYOK credentials can target a custom `base_url` (LAN Ollama, a gateway, or any
OpenAI-compatible server). Configure in `backend/.env`:

```ini
OPENAI_COMPATIBLE_ENABLED=true
# Self-hosted only: allow private/loopback targets
ALLOW_PRIVATE_MODEL_ENDPOINTS=true
# MODEL_ENDPOINT_ALLOWLIST=ollama.internal,gateway.example.com
MODEL_ENDPOINT_TIMEOUT_S=10
```

The endpoint must be an absolute URL without credentials, query or fragment.
Cloud deployments always refuse private, loopback and metadata hosts; redirects
are disabled unless explicitly enabled.

Revora lists the first 200 models an endpoint returns.

## Local inference with kLLM

[kLLM](https://github.com/d-kavinraja/kllm) is Revora’s managed local inference
path (a server-owned provider). It needs **both** a server flag and an admin
enabling the seeded provider:

```ini
# backend/.env
KLLM_ENABLED=true
KLLM_SERVER_URL=http://127.0.0.1:8080
# KLLM_GATEWAY_API_KEY=        # only if your gateway requires one
```

Then an admin enables the `kllm` provider in **Settings → Providers** (or
**Admin → Providers**). The URL and key are server-side only. Local requests to
`127.0.0.1` need no gateway key. The app tracks model readiness and can autoload
models.

## kLLM Cloud (optional relay)

`kLLM Cloud` is a separate, optional managed relay in front of a pool of kLLM
backends. It is never required. Enabling needs the server flag **and** an admin
approving individual models (deny by default):

```ini
KLLM_CLOUD_ENABLED=false
KLLM_CLOUD_BASE_URL=
# KLLM_CLOUD_API_KEY=
```

Per approved model, Chat and Review can be toggled. Only the relay’s
`/v1/models`, `/health` and `/v1/chat/completions` are used.

## What the prompt receives

The prompt builder combines the repository context with the review policy:
persona, strictness, specialist agents, skills, categories, ignore patterns and
custom instructions. Bundled skills are library content shipped with the
backend; enabling one in the policy is what activates it for a review.

## Cost and usage

Usage is recorded per model call in the local workspace `usage_events.json`
(and PostgreSQL when configured). The **Usage** and **Analytics** pages show it;
in local mode they read local telemetry. For kLLM Cloud, cost rates default to
zero unless configured.

## Troubleshooting

- **Model not listed** — press **Sync models** for that provider in the admin console.
- **Review refused with no model** — map a model to the repository or set a routing preference.
- **401 from a provider** — rotate the key in **Settings → API keys** and check its health.
- **kLLM not ready** — confirm `KLLM_ENABLED=true`, the server URL is reachable, and the provider is enabled by an admin.
