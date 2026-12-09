"""Groq model discovery adapter.

Groq exposes an OpenAI-compatible ``/openai/v1/models`` endpoint. Each entry
carries the model id and - for current models - the provider's own
``context_window`` and ``max_completion_tokens`` declarations.

Only declared fields are recorded. A model whose payload omits them is stored
with an unknown window and unknown output cap, which the capability resolver
reports as ``assumed`` / unknown. Nothing is inferred from the model name: a
name that looks like a 128k model is not evidence that it has a 128k window.

Discovery is a metadata read. It never issues a generation request, so checking
which models exist cannot spend the user's inference quota.
"""

import datetime
import logging
from typing import Any

import httpx

from app.ai.discovery.base import BaseDiscoveryAdapter
from app.models.discovered_model import DiscoveredModel

logger = logging.getLogger(__name__)

#: Groq serves speech and moderation models from the same catalogue.
_NON_CHAT_TERMS = frozenset(
    {
        "embedding",
        "embed",
        "whisper",
        "tts",
        "guard",
        "moderation",
        "playai-tts",
    }
)


class GroqDiscoveryAdapter(BaseDiscoveryAdapter):
    """Model list for Groq, including its declared context and output limits."""

    GROQ_MODELS_URL = "https://api.groq.com/openai/v1/models"

    @property
    def provider_slug(self) -> str:
        return "groq"

    async def fetch_models(self, api_key: str) -> list[DiscoveredModel]:
        headers = {"Authorization": f"Bearer {api_key}"}

        async with httpx.AsyncClient() as client:
            response = await client.get(
                self.GROQ_MODELS_URL, headers=headers, timeout=15.0
            )
            response.raise_for_status()
            data = response.json()

        models: list[dict[str, Any]] = data.get("data", [])
        discovered: list[DiscoveredModel] = []
        now = datetime.datetime.now(datetime.UTC)

        for entry in models:
            model_id: str = entry.get("id", "")
            if not model_id:
                continue

            name_lower = model_id.lower()
            if any(term in name_lower for term in _NON_CHAT_TERMS):
                logger.debug("Skipping non-chat Groq model: %s", model_id)
                continue

            # Groq declares the window per model. Read it, never derive it.
            context_window: int | None = None
            declared = entry.get("context_window")
            if declared is not None:
                try:
                    candidate = int(declared)
                except (TypeError, ValueError):
                    candidate = 0
                context_window = candidate if candidate > 0 else None

            discovered.append(
                DiscoveredModel(
                    provider_slug=self.provider_slug,
                    model_id=model_id,
                    display_name=str(entry.get("id") or model_id),
                    context_window=context_window,
                    is_free=False,
                    description=f"Groq {model_id} chat model.",
                    # The raw payload keeps the declared fields (including
                    # ``max_completion_tokens``) so the shared capability
                    # resolver can read an output cap without a schema change.
                    raw_metadata=entry,
                    last_synced_at=now,
                )
            )

        logger.info(
            "Discovered %s Groq chat models (filtered from %s total)",
            len(discovered),
            len(models),
        )
        return discovered
