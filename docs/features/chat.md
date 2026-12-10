# Chat

Revora ships two chat modes. Both use the same provider/model routing and key
store as reviews; neither introduces a second LLM pipeline.

## Temporary chat

- Fully in-memory: prompts, responses, and metadata are never persisted.
- Session-only history.
- Endpoints: `GET /api/v1/chat/models`, `POST /api/v1/chat/completions`.
- Streaming responses are parsed by the frontend SSE client.

## Persistent chat

- Owner-scoped conversations stored in the active storage backend (SQLite or
  PostgreSQL).
- Supports rename, delete, message edit, regenerate, and revisions.
- Limits (`backend/app/services/persistent_chat_service.py`):
  - 100 conversations per user
  - 500 messages per conversation
  - 20 MB stored text per user
- Endpoints (`backend/app/api/v1/endpoints/persistent_chat.py`):
  - `GET /api/v1/persistent-chat/conversations`
  - `POST /api/v1/persistent-chat/conversations`
  - `GET /api/v1/persistent-chat/conversations/{id}`
  - `PATCH /api/v1/persistent-chat/conversations/{id}`
  - `DELETE /api/v1/persistent-chat/conversations/{id}`
  - `POST /api/v1/persistent-chat/conversations/{id}/messages`
  - `PUT /api/v1/persistent-chat/conversations/{id}/messages/{message_id}`
  - `POST /api/v1/persistent-chat/conversations/{id}/messages/{message_id}/regenerate`

## Behavior

- **Context trimming** — history is trimmed against the selected model's window
  before the call.
- **Model picker** — the chat model catalog is filtered by the providers the
  deployment actually offers.
- **Provider status** — per-provider status banners surface unavailable or
  degraded providers; the request fails closed rather than switching silently.
- **Managed inference** — kLLM and kLLM Cloud appear only when enabled and, for
  Cloud, approved per model.
- **Chat modes** — an administrator can disable chat or make it read-only. The
  public mode state is exposed by the platform endpoint and enforced by the
  backend, not only hidden in the UI.

## Flags

- `chat` feature flag gates the chat surface (backend and navigation).
- `kllm_page` / `kllm_cloud_page` gate the corresponding settings pages only;
  the backend access is gated by the provider flags and per-model approval.
- A missing feature-flag row means **enabled** (default-tolerant).

## Provider neutrality

Chat never hardcodes a provider or model. It resolves through
`app/services/model_router.py` and the encrypted key store. A BYOK-only
deployment works without kLLM or kLLM Cloud.

## Source

- `backend/app/api/v1/endpoints/chat.py`
- `backend/app/api/v1/endpoints/persistent_chat.py`
- `backend/app/services/persistent_chat_service.py`
- `backend/app/models/persistent_chat.py`
- `frontend/src/app/(dashboard)/chat/`
