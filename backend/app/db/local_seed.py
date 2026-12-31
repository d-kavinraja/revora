"""Provider catalogue for a local-first install.

Deployments run ``alembic upgrade head`` before the API starts, and the
migrations seed ``provider_registry``. A developer who just clones the repo has
no Alembic step and no PostgreSQL, so the embedded SQLite database would start
with an empty provider table — and then the model-mapping UI has nothing to
offer. This module inserts the same catalogue the migrations do, once, only
when the table is empty.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.provider import ProviderRegistry

#: Fields the mapping UI and the resolver read. Kept in step with the
#: ``20260716_1100_provider_registry`` / ``20261120_1200_kllm01_managed_provider``
#: seeds; defaults mirror the migration values.
PROVIDER_CATALOGUE: tuple[dict[str, Any], ...] = (
    {
        "name": "openai",
        "display_name": "OpenAI",
        "slug": "openai",
        "litellm_provider": "openai",
        "api_key_prefix": "sk-",
        "default_model": "gpt-4o",
        "priority": 1,
        "supports_streaming": True,
        "supports_vision": True,
        "supports_function_calling": True,
        "supports_reasoning": True,
    },
    {
        "name": "anthropic",
        "display_name": "Claude",
        "slug": "anthropic",
        "litellm_provider": "anthropic",
        "api_key_prefix": "sk-ant-",
        "default_model": "claude-3-5-sonnet-20241022",
        "priority": 2,
        "supports_streaming": True,
        "supports_vision": True,
        "supports_function_calling": True,
        "supports_reasoning": True,
    },
    {
        "name": "gemini",
        "display_name": "Gemini",
        "slug": "gemini",
        "litellm_provider": "gemini",
        "api_key_prefix": "AIza",
        "default_model": "gemini-2.0-flash",
        "priority": 3,
        "supports_streaming": True,
        "supports_vision": True,
        "supports_function_calling": True,
        "supports_reasoning": True,
    },
    {
        "name": "groq",
        "display_name": "Groq",
        "slug": "groq",
        "litellm_provider": "groq",
        "api_key_prefix": "gsk_",
        "default_model": "llama-3.3-70b-versatile",
        "priority": 4,
        "supports_streaming": True,
    },
    {
        "name": "deepseek",
        "display_name": "DeepSeek",
        "slug": "deepseek",
        "litellm_provider": "deepseek",
        "api_key_prefix": "sk-",
        "default_model": "deepseek-chat",
        "priority": 5,
        "supports_streaming": True,
        "supports_reasoning": True,
    },
    {
        "name": "openrouter",
        "display_name": "OpenRouter",
        "slug": "openrouter",
        "litellm_provider": "openrouter",
        "api_key_prefix": "sk-or-",
        "default_model": "openai/gpt-4o",
        "priority": 6,
        "supports_streaming": True,
        "supports_function_calling": True,
    },
    {
        "name": "azure_openai",
        "display_name": "Azure OpenAI",
        "slug": "azure_openai",
        "litellm_provider": "azure",
        "api_key_prefix": None,
        "default_model": "gpt-4o",
        "priority": 7,
        "supports_streaming": True,
        "supports_function_calling": True,
    },
    {
        "name": "ollama",
        "display_name": "Ollama",
        "slug": "ollama",
        "litellm_provider": "ollama",
        "api_key_prefix": None,
        "api_key_min_length": 0,
        "base_url_template": "http://localhost:11434",
        "default_model": "llama3.2",
        "priority": 8,
        "supports_streaming": True,
    },
    {
        "name": "cohere",
        "display_name": "Cohere",
        "slug": "cohere",
        "litellm_provider": "cohere",
        "api_key_prefix": None,
        "default_model": "command-r-plus",
        "priority": 9,
        "supports_streaming": True,
    },
    {
        "name": "mistral",
        "display_name": "Mistral",
        "slug": "mistral",
        "litellm_provider": "mistral",
        "api_key_prefix": None,
        "default_model": "mistral-large-latest",
        "priority": 10,
        "supports_streaming": True,
    },
    {
        "name": "trustedrouter",
        "display_name": "TrustedRouter",
        "slug": "trustedrouter",
        "litellm_provider": "openai",
        "api_key_prefix": "sk-tr-",
        "base_url_template": "https://api.trustedrouter.com/v1",
        "default_model": "deepseek/deepseek-v4-flash",
        "priority": 12,
        "supports_streaming": True,
        "supports_vision": True,
        "supports_function_calling": True,
        "supports_reasoning": True,
    },
    {
        "name": "aiapi-network",
        "display_name": "AI API (aiapi.network)",
        "slug": "aiapi-network",
        "litellm_provider": "openai",
        "api_key_prefix": "aiapi_",
        "base_url_template": "https://api.aiapi.network/v1",
        "default_model": "deepseek-v4.1-flash",
        "priority": 13,
        "supports_streaming": True,
        "supports_vision": True,
        "supports_function_calling": True,
        "supports_reasoning": True,
    },
    {
        # Server-owned runtime. Disabled until the developer connects it in
        # Settings → kLLM, and it never accepts a user API key.
        "name": "kllm",
        "display_name": "kLLM",
        "slug": "kllm",
        "litellm_provider": "openai",
        "api_key_prefix": None,
        "api_key_min_length": 0,
        "default_model": "qwen3.8-27b",
        "priority": 11,
        "is_enabled": False,
        "status": "disabled",
        "allow_key_addition": False,
        "is_managed": True,
        "supports_streaming": True,
        "supports_vision": True,
        "supports_function_calling": True,
        "supports_reasoning": True,
    },
)


async def seed_local_providers(db: AsyncSession) -> int:
    """Insert the catalogue when ``provider_registry`` is empty.

    Returns the number of rows inserted. An existing registry is left untouched,
    so a migrated database and this path never disagree.
    """
    existing = await db.execute(select(func.count()).select_from(ProviderRegistry))
    if int(existing.scalar() or 0) > 0:
        return 0

    inserted = 0
    for entry in PROVIDER_CATALOGUE:
        db.add(ProviderRegistry(**entry))
        inserted += 1
    await db.commit()
    return inserted
