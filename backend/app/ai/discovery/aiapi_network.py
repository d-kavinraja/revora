"""AI API (aiapi.network) discovery adapter.

AI API is a hosted, OpenAI-compatible API. Its model list needs the user's key
and carries the type, context window, output cap, prices and features of every
model, so nothing has to be looked up in LiteLLM's bundled catalogue.
"""

import datetime
from typing import Any

import httpx
from openai import AsyncOpenAI, Omit

from app.ai.discovery.base import BaseDiscoveryAdapter
from app.models.discovered_model import DiscoveredModel

AIAPI_NETWORK_SLUG = "aiapi-network"
AIAPI_NETWORK_API_BASE = "https://api.aiapi.network/v1"
AIAPI_NETWORK_MODELS_URL = f"{AIAPI_NETWORK_API_BASE}/models"


def aiapi_network_client(api_key: str) -> AsyncOpenAI:
    """Client for LiteLLM without the server's own OpenAI account settings.

    The SDK reads OPENAI_ORG_ID, OPENAI_PROJECT_ID and OPENAI_CUSTOM_HEADERS from
    the environment by itself. They belong to OpenAI and must not be sent here.
    """
    client = AsyncOpenAI(api_key=api_key, base_url=AIAPI_NETWORK_API_BASE)
    # LiteLLM sets the organization again from OPENAI_ORGANIZATION, so clearing it
    # is not enough: leave both headers out.
    client._custom_headers = {"OpenAI-Organization": Omit(), "OpenAI-Project": Omit()}
    return client


def aiapi_network_text_models(data: Any) -> list[dict[str, Any]]:
    """The entries that answer in text; the list also holds image, audio, video
    and embedding models, which reviews and chat cannot use. An entry without a
    type is kept."""
    return [
        entry
        for entry in (data if isinstance(data, list) else [])
        if isinstance(entry, dict)
        and entry.get("id")
        and (entry.get("type") or "text") == "text"
    ]


def aiapi_network_price(entry: dict[str, Any], kind: str) -> float | None:
    """USD per token for ``input`` or ``output``, ``None`` when not published."""
    try:
        return float((entry.get("price_usd") or {}).get(f"{kind}_per_1m")) / 1_000_000
    except (TypeError, ValueError):
        return None


class AiApiNetworkDiscoveryAdapter(BaseDiscoveryAdapter):
    @property
    def provider_slug(self) -> str:
        return AIAPI_NETWORK_SLUG

    async def fetch_models(self, api_key: str) -> list[DiscoveredModel]:
        async with httpx.AsyncClient() as client:
            response = await client.get(
                AIAPI_NETWORK_MODELS_URL,
                headers={"Authorization": f"Bearer {api_key}"},
                timeout=15.0,
            )
            response.raise_for_status()
            data = response.json().get("data")

        now = datetime.datetime.now(datetime.UTC)
        return [
            DiscoveredModel(
                provider_slug=self.provider_slug,
                model_id=entry["id"],
                display_name=entry.get("name") or entry["id"],
                context_window=entry.get("context_length"),
                is_free=(
                    aiapi_network_price(entry, "input") == 0
                    and aiapi_network_price(entry, "output") == 0
                ),
                description=entry.get("description"),
                raw_metadata=entry,
                last_synced_at=now,
            )
            for entry in aiapi_network_text_models(data)
        ]
