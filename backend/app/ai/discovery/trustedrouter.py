"""TrustedRouter discovery adapter.

TrustedRouter is an OpenAI-compatible gateway. Its public model list carries
the context window, output cap, prices and capabilities of every model, so
nothing about a model has to be looked up in LiteLLM's bundled catalogue.
"""

import datetime
from typing import Any

import httpx

from app.ai.discovery.base import BaseDiscoveryAdapter
from app.models.discovered_model import DiscoveredModel

TRUSTEDROUTER_API_BASE = "https://api.trustedrouter.com/v1"
#: The full list also holds embedding, image, audio and video models; reviews
#: and chat need text output, so the server is asked for those only.
TRUSTEDROUTER_MODELS_URL = f"{TRUSTEDROUTER_API_BASE}/models?output_modalities=text"
#: Sent with chat requests so usage shows up under the app's name.
TRUSTEDROUTER_APP_HEADERS = {"X-Title": "Revora"}


def trustedrouter_price(entry: dict[str, Any], kind: str) -> float | None:
    """USD per token for ``prompt`` or ``completion``, ``None`` when it varies.

    Models that pick another model per request publish ``-1`` because their
    price depends on the one they pick. That is unknown, not free.
    """
    try:
        price = float((entry.get("pricing") or {}).get(kind))
    except (TypeError, ValueError):
        return None
    return price if price >= 0 else None


def trustedrouter_output_cap(entry: dict[str, Any]) -> Any:
    """The published output token cap, ``None`` when the list has none."""
    return (entry.get("top_provider") or {}).get("max_completion_tokens")


class TrustedRouterDiscoveryAdapter(BaseDiscoveryAdapter):
    @property
    def provider_slug(self) -> str:
        return "trustedrouter"

    async def fetch_models(self, api_key: str) -> list[DiscoveredModel]:
        # The list is public, so no user's credential is sent for it.
        async with httpx.AsyncClient() as client:
            response = await client.get(TRUSTEDROUTER_MODELS_URL, timeout=15.0)
            response.raise_for_status()
            data = response.json()

        discovered = []
        now = datetime.datetime.now(datetime.UTC)

        for m in data.get("data", []):
            model_id = m.get("id", "")
            if not model_id:
                continue

            discovered.append(
                DiscoveredModel(
                    provider_slug=self.provider_slug,
                    model_id=model_id,
                    display_name=m.get("name") or model_id,
                    context_window=m.get("context_length"),
                    is_free=(
                        trustedrouter_price(m, "prompt") == 0
                        and trustedrouter_price(m, "completion") == 0
                    ),
                    description=m.get("description"),
                    # The capability resolver reads the output cap from the top
                    # level of this payload; the list nests it.
                    raw_metadata={
                        **m,
                        "max_completion_tokens": trustedrouter_output_cap(m),
                    },
                    last_synced_at=now,
                )
            )

        return discovered
