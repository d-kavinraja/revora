"""AI API (aiapi.network) provider tests.

AI API is OpenAI-compatible and borrows LiteLLM's ``openai`` prefix, so these
tests pin what could silently go wrong: requests must go to its own base URL,
only text models are offered, and a key check must never run a completion.

All credentials below are fake/mocked. Never use a real key in tests.
"""

import importlib.util
import json
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
import litellm
import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.discovery.engine import discovery_engine
from app.ai.model_registry import canonical_registry, resolve_model_capabilities
from app.core.security import encryption_service
from app.db.local_seed import PROVIDER_CATALOGUE
from app.models.api_key import ApiKey
from app.models.provider import ProviderRegistry
from app.services.model_discovery import (
    ModelDiscoveryEngine,
    ProviderAuthError,
    ProviderBusyError,
    ProviderUnavailableError,
)

_FAKE_KEY = "aiapi_fake-key-for-tests"
_MODELS_URL = "https://api.aiapi.network/v1/models"
_AUTH = {"Authorization": f"Bearer {_FAKE_KEY}"}

_CATALOGUE = [
    {
        "id": "deepseek-v4.1-flash",
        "name": "DeepSeek V4.1 Flash",
        "type": "text",
        "context_length": 1000000,
        "max_output_tokens": 64000,
        "price_usd": {"input_per_1m": 2, "output_per_1m": 8},
        "features": ["tools", "reasoning"],
    },
    {
        "id": "gpt-6.1-terra",
        "name": "GPT-6.1 Terra",
        "type": "text",
        "context_length": None,
        "price_usd": {},
        "features": ["vision"],
    },
    {"id": "an-image-model", "name": "Image", "type": "image", "price_usd": {}},
    {"id": "an-embedding-model", "name": "Embedding", "type": "embeddings"},
]


class _FakeClient:
    """httpx.AsyncClient double: answers the model list and records every GET."""

    def __init__(self, outcome=(200, {"data": _CATALOGUE})):
        self._outcome = outcome
        self.calls: list[tuple[str, dict]] = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def get(self, url, headers=None, **kwargs):
        self.calls.append((url, headers or {}))
        if isinstance(self._outcome, Exception):
            raise self._outcome
        status, payload = self._outcome
        return httpx.Response(status, json=payload, request=httpx.Request("GET", url))


@pytest.fixture(autouse=True)
def _clean_model_state():
    from app.services import model_discovery

    model_discovery._MODEL_CACHE.clear()
    yield
    model_discovery._MODEL_CACHE.clear()
    canonical_registry._registry.pop("aiapi-network", None)


async def _discover(client, provider="aiapi-network"):
    with patch("httpx.AsyncClient", return_value=client):
        return await ModelDiscoveryEngine.get_available_models(provider, _FAKE_KEY)


@pytest.mark.asyncio
async def test_key_check_spends_no_completion_and_lists_text_models():
    client = _FakeClient()
    with patch.object(litellm, "completion") as completion:
        models = await _discover(client)

    completion.assert_not_called()
    assert client.calls == [(_MODELS_URL, _AUTH)]
    flash, terra = models
    assert flash["canonical_model_name"] == "deepseek-v4.1-flash"
    assert flash["litellm_model_name"] == "openai/deepseek-v4.1-flash"
    assert (flash["context_window"], flash["max_output_tokens"]) == (1000000, 64000)
    assert flash["input_cost"] == pytest.approx(0.000002)
    assert flash["output_cost"] == pytest.approx(0.000008)
    assert flash["supports_function_calling"] and flash["supports_reasoning"]
    assert not flash["supports_vision"]
    assert terra["canonical_model_name"] == "gpt-6.1-terra"
    assert terra["context_window"] is None
    assert terra["supports_vision"] and not terra["supports_function_calling"]


@pytest.mark.asyncio
async def test_models_without_a_type_are_kept():
    data = [{"id": "no-type"}, {"id": "null-type", "type": None}, _CATALOGUE[2]]
    models = await _discover(_FakeClient((200, {"data": data})))
    assert [m["canonical_model_name"] for m in models] == ["no-type", "null-type"]


@pytest.mark.parametrize(
    ("outcome", "error", "error_type"),
    [
        ((401, {}), ProviderAuthError, "invalid_key"),
        ((403, {}), ProviderAuthError, "authorization_error"),
        ((429, {}), ProviderBusyError, "rate_limited"),
        ((503, {}), ProviderBusyError, "provider_unavailable"),
        ((200, {"data": []}), ProviderUnavailableError, "provider_unavailable"),
        (httpx.ReadTimeout("slow"), ProviderBusyError, "timeout"),
    ],
)
@pytest.mark.asyncio
async def test_key_verdicts(outcome, error, error_type):
    with pytest.raises(error) as exc_info:
        await _discover(_FakeClient(outcome))
    assert exc_info.value.error_type == error_type
    # A failed check is never cached as a success.
    assert await _discover(_FakeClient())


@pytest.mark.asyncio
async def test_a_cached_key_does_not_pass_as_an_openai_key():
    await _discover(_FakeClient())
    with pytest.raises(ProviderAuthError):
        await _discover(_FakeClient((401, {})), provider="openai")

    unused = _FakeClient((500, {}))
    assert await _discover(unused)
    assert unused.calls == []
    ModelDiscoveryEngine.invalidate_cache("aiapi-network", _FAKE_KEY)
    again = _FakeClient()
    await _discover(again)
    assert len(again.calls) == 1


@pytest.mark.parametrize("discovered_first", [True, False])
@pytest.mark.asyncio
async def test_chat_requests_reach_aiapi_network(discovered_first, monkeypatch):
    """Workers start with an empty registry, so both resolution paths matter."""
    from app.ai import llm

    if discovered_first:
        await _discover(_FakeClient())
    acompletion = AsyncMock(
        return_value=SimpleNamespace(
            choices=[
                SimpleNamespace(
                    message=SimpleNamespace(content="ok"), finish_reason="stop"
                )
            ],
            usage=SimpleNamespace(prompt_tokens=1, completion_tokens=1),
        )
    )
    monkeypatch.setattr(llm, "acompletion", acompletion)
    service = llm.LLMService()
    monkeypatch.setattr(service, "_is_managed", AsyncMock(return_value=False))
    monkeypatch.setattr(service, "_resolve_api_key", AsyncMock(return_value=_FAKE_KEY))
    await service._call_provider(
        None,
        "aiapi-network",
        [{"role": "user", "content": "hi"}],
        "deepseek-v4.1-flash",
        api_key_id=None,
        timeout=30,
        cancel_check=None,
        max_tokens=50,
    )
    sent = acompletion.await_args.kwargs
    assert sent["api_key"] == _FAKE_KEY
    # What LiteLLM itself makes of the prefixed id and base URL.
    wire_model, adapter, _, base = litellm.get_llm_provider(
        sent["model"], api_base=sent["api_base"]
    )
    assert (wire_model, adapter) == ("deepseek-v4.1-flash", "openai")
    assert base == "https://api.aiapi.network/v1"


@pytest.mark.asyncio
async def test_the_servers_openai_settings_are_not_sent(monkeypatch):
    """The OpenAI SDK and LiteLLM read these by themselves; a local server sees what is sent."""
    from app.ai import llm
    from app.ai.discovery import aiapi_network

    monkeypatch.setenv("OPENAI_ORG_ID", "org-other")
    monkeypatch.setenv("OPENAI_ORGANIZATION", "org-other")
    monkeypatch.setenv("OPENAI_PROJECT_ID", "proj-other")
    monkeypatch.setenv("OPENAI_CUSTOM_HEADERS", "X-Other-Service: other-secret")
    seen: list[tuple[str, dict[str, str]]] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            seen.append((self.path, {k.lower(): v for k, v in self.headers.items()}))
            message = {"role": "assistant", "content": "ok"}
            choice = {"index": 0, "message": message, "finish_reason": "stop"}
            body = json.dumps(
                {
                    "id": "1",
                    "object": "chat.completion",
                    "created": 1,
                    "model": "deepseek-v4.1-flash",
                    "choices": [choice],
                }
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_port}/v1"
    monkeypatch.setattr(llm, "AIAPI_NETWORK_API_BASE", base)
    monkeypatch.setattr(aiapi_network, "AIAPI_NETWORK_API_BASE", base)
    service = llm.LLMService()
    monkeypatch.setattr(service, "_is_managed", AsyncMock(return_value=False))
    monkeypatch.setattr(service, "_resolve_api_key", AsyncMock(return_value=_FAKE_KEY))
    try:
        await service._call_provider(
            None,
            "aiapi-network",
            [{"role": "user", "content": "hi"}],
            "deepseek-v4.1-flash",
            api_key_id=None,
            timeout=30,
            cancel_check=None,
            max_tokens=50,
        )
    finally:
        server.shutdown()
        server.server_close()

    ((path, headers),) = seen
    assert path == "/v1/chat/completions"
    assert headers["authorization"] == f"Bearer {_FAKE_KEY}"
    assert "openai-organization" not in headers
    assert "openai-project" not in headers
    assert "x-other-service" not in headers


@pytest.mark.asyncio
async def test_synced_rows_give_reviews_their_token_limits(
    test_db: AsyncSession, mock_user
):
    test_db.add(
        ApiKey(
            user_id=mock_user.id,
            provider="aiapi-network",
            label="aiapi-network",
            encrypted_key=encryption_service.encrypt(_FAKE_KEY),
            is_valid=True,
            is_enabled=True,
        )
    )
    await test_db.commit()
    client = _FakeClient()
    with patch("httpx.AsyncClient", return_value=client):
        rows = await discovery_engine.sync_provider_models(test_db, "aiapi-network")

    assert client.calls == [(_MODELS_URL, _AUTH)]
    assert {row.model_id for row in rows} == {"deepseek-v4.1-flash", "gpt-6.1-terra"}
    # A missing price is unknown, not free.
    assert not any(row.is_free for row in rows)
    caps = await resolve_model_capabilities(
        test_db, "aiapi-network", "deepseek-v4.1-flash"
    )
    assert (caps.input_window, caps.max_output_tokens) == (1000000, 64000)


def test_migration_row_matches_the_local_seed_and_is_reversible():
    versions = Path(__file__).parents[1] / "alembic" / "versions"
    spec = importlib.util.spec_from_file_location(
        "aiapinetwork001", versions / "20261231_1200_aiapinetwork001_provider.py"
    )
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)

    def rows():
        result = conn.execute(
            text("SELECT * FROM provider_registry WHERE slug = 'aiapi-network'")
        )
        return [dict(row) for row in result.mappings()]

    engine = create_engine("sqlite://")
    with engine.connect() as conn:
        ProviderRegistry.__table__.create(conn)
        with Operations.context(MigrationContext.configure(conn)):
            migration.upgrade()
            migration.upgrade()
            (row,) = rows()
            migration.downgrade()
            assert rows() == []

    seed = next(e for e in PROVIDER_CATALOGUE if e["slug"] == "aiapi-network")
    assert {field: row[field] for field in seed} == seed
    assert row["is_enabled"] and row["allow_key_addition"] and not row["is_managed"]
