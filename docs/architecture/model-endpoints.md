# Model endpoints

Revora supports provider API keys and OpenAI-compatible custom endpoints
through the existing `api_keys` table and encrypted key store. There is no
second credential store.

A custom key row uses `provider="openai_compatible"`,
`endpoint_kind="openai_compatible"`, a required `base_url`, an optional
encrypted API key, and optional model hints. The base URL must be absolute,
must not contain credentials, fragments, or a query string, and must include
an explicit API prefix such as `/v1`.

## Validation

`validate_model_endpoint()` is deployment-aware:

- credentials, fragments, non-HTTP(S) schemes, and metadata/link-local
  addresses are always rejected;
- `cloud` accepts public HTTPS only; an allowlist never bypasses the private
  address check;
- `self_hosted` and `local` may reach private or loopback endpoints when
  `ALLOW_PRIVATE_MODEL_ENDPOINTS=true` or the host appears in
  `MODEL_ENDPOINT_ALLOWLIST`; plain HTTP is permitted only for those private
  endpoints;
- redirects are bounded and disabled by default; discovery responses are
  size- and time-capped.

## Discovery and use

`POST /api/v1/api-keys/probe` performs a bounded `/models` probe. Discovery
and chat calls pass the configured base URL through the provider registry.
An optional key is supported for unauthenticated local servers; LiteLLM
receives a placeholder only when no key exists. Revora never silently falls
back to another provider or model.

API keys are decrypted only inside the backend request path and are never
included in responses, diagnostics, or frontend state.

## Residual network risk

Endpoint validation resolves the hostname before the request is made. A
malicious DNS server could change the answer between validation and the HTTP
call (DNS rebinding), so deployments should also enforce egress firewall policy
that blocks metadata and internal ranges. Revora deliberately does not install
a custom HTTP transport that pins the validated IP because that would alter
provider TLS/SNI behavior.
