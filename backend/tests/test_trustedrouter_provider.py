"""TrustedRouter provider tests.

TrustedRouter is OpenAI-compatible and borrows LiteLLM's ``openai`` prefix, so
these tests pin what could silently go wrong: requests must go to its own base
URL, ids that already start with ``openai/`` must survive the prefix, and a key
check must never run a paid completion.

All credentials below are fake/mocked. Never use a real key in tests.
"""

import asyncio
import importlib.util
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
import litellm
import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.discovery.engine import discovery_engine
from app.ai.discovery.trustedrouter import TrustedRouterDiscoveryAdapter
from app.ai.model_registry import canonical_registry, resolve_model_capabilities
from app.core.security import encryption_service
from app.db.local_seed import PROVIDER_CATALOGUE
from app.models.api_key import ApiKey
from app.models.discovered_model import DiscoveredModel
from app.models.provider import ProviderRegistry
from app.services.model_discovery import (
    ModelDiscoveryEngine,
    ProviderAuthError,
    ProviderBusyError,
    ProviderUnavailableError,
)

_FAKE_KEY = "sk-tr-v1-test-key-000000000000"
_KEY_URL = "https://api.trustedrouter.com/v1/key"
_MODELS_URL = "https://api.trustedrouter.com/v1/models?output_modalities=text"

_CATALOGUE = [
    {
        "id": "openai/gpt-5.5",
        "name": "OpenAI: GPT-5.5",
        "description": "A model",
        "context_length": 1050000,
        "architecture": {"input_modalities": ["image", "text"]},
        "pricing": {"prompt": "0.000005", "completion": "0.00003"},
        "top_provider": {"max_completion_tokens": 128000},
        "supported_parameters": ["tools", "reasoning"],
    },
    {
        # The id-based Gemini exclusion must not hide this one.
        "id": "google/gemini-2.5-flash",
        "name": "Google: Gemini 2.5 Flash",
        "context_length": 1048576,
        "architecture": {"input_modalities": ["text"]},
        "pricing": {"prompt": "0.0000003", "completion": "0.0000025"},
        "top_provider": {"max_completion_tokens": None},
        "supported_parameters": [],
    },
    {
        # Picks a model per request, so its price varies.
        "id": "trustedrouter/auto",
        "name": "Auto",
        "context_length": None,
        "pricing": {"prompt": "-1", "completion": "-1"},
    },
    {
        "id": "trustedrouter/free",
        "name": "Free",
        "context_length": 131072,
        "pricing": {"prompt": "0", "completion": "0"},
    },
]


class _FakeClient:
    """httpx.AsyncClient double: serves ``routes`` and records every GET."""

    def __init__(self, routes):
        self._routes = routes
        self.calls: list[tuple[str, dict]] = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def get(self, url, headers=None, **kwargs):
        self.calls.append((url, headers or {}))
        outcome = self._routes[url]
        if isinstance(outcome, Exception):
            raise outcome
        status, payload = outcome
        return httpx.Response(status, json=payload, request=httpx.Request("GET", url))


def _routes(key=(200, {"data": {"limit": None, "limit_remaining": None}})):
    return {_KEY_URL: key, _MODELS_URL: (200, {"data": _CATALOGUE})}


@pytest.fixture(autouse=True)
def _clean_model_state():
    from app.services import model_discovery

    model_discovery._MODEL_CACHE.clear()
    yield
    model_discovery._MODEL_CACHE.clear()
    canonical_registry._registry.pop("trustedrouter", None)


async def _discover(client, provider="trustedrouter", key=_FAKE_KEY, **kwargs):
    with patch("httpx.AsyncClient", return_value=client):
        return await ModelDiscoveryEngine.get_available_models(provider, key, **kwargs)


async def _add_provider(test_db, user, slug, raw=_FAKE_KEY):
    test_db.add(
        ProviderRegistry(
            name=slug,
            display_name=slug,
            slug=slug,
            litellm_provider="openai",
            default_model="deepseek/deepseek-v4-flash",
            status="available",
            is_enabled=True,
            allow_key_addition=True,
        )
    )
    key = ApiKey(
        user_id=user.id,
        provider=slug,
        label=slug,
        encrypted_key=encryption_service.encrypt(raw),
        is_valid=True,
        is_enabled=True,
    )
    test_db.add(key)
    await test_db.commit()
    return key


# --- Key check and model list ------------------------------------------------


@pytest.mark.asyncio
async def test_key_check_spends_no_completion_and_lists_every_model():
    client = _FakeClient(_routes())
    with patch.object(litellm, "completion") as completion:
        models = await _discover(client)

    completion.assert_not_called()
    assert [m["canonical_model_name"] for m in models] == [m["id"] for m in _CATALOGUE]
    assert all(m["accessible"] for m in models)
    # The key goes to the key endpoint only; the model list is public.
    assert client.calls == [
        (_KEY_URL, {"Authorization": f"Bearer {_FAKE_KEY}"}),
        (_MODELS_URL, {}),
    ]


@pytest.mark.asyncio
async def test_models_carry_the_published_limits_prices_and_capabilities():
    models = {
        m["canonical_model_name"]: m for m in await _discover(_FakeClient(_routes()))
    }

    gpt = models["openai/gpt-5.5"]
    assert gpt["context_window"] == 1050000
    assert gpt["context_window_source"] == "metadata"
    assert gpt["max_output_tokens"] == 128000
    assert gpt["input_cost"] == pytest.approx(0.000005)
    assert gpt["output_cost"] == pytest.approx(0.00003)
    assert gpt["supports_vision"] is True
    assert gpt["supports_function_calling"] is True
    assert gpt["supports_reasoning"] is True

    assert models["google/gemini-2.5-flash"]["max_output_tokens"] is None
    auto = models["trustedrouter/auto"]
    assert auto["context_window"] is None
    assert auto["context_window_source"] is None
    assert auto["input_cost"] == 0.0


@pytest.mark.parametrize(
    ("outcome", "error", "error_type"),
    [
        ((401, {}), ProviderAuthError, "invalid_key"),
        ((403, {}), ProviderAuthError, "authorization_error"),
        ((429, {}), ProviderBusyError, "rate_limited"),
        ((503, {}), ProviderBusyError, "provider_unavailable"),
        ((404, {}), ProviderUnavailableError, "provider_unavailable"),
        (httpx.ReadTimeout("slow"), ProviderBusyError, "timeout"),
        (httpx.ConnectError("down"), ProviderBusyError, "provider_unavailable"),
        (
            (200, {"data": {"limit": 5, "limit_remaining": 0}}),
            ProviderBusyError,
            "insufficient_credits",
        ),
    ],
)
@pytest.mark.asyncio
async def test_key_verdicts(outcome, error, error_type):
    client = _FakeClient(_routes(key=outcome))
    with pytest.raises(error) as exc_info:
        await _discover(client)
    assert exc_info.value.error_type == error_type
    # A failed check is never cached as a success.
    assert await _discover(_FakeClient(_routes()))


@pytest.mark.asyncio
async def test_a_cached_trustedrouter_key_does_not_pass_as_an_openai_key():
    await _discover(_FakeClient(_routes()))

    openai = _FakeClient({"https://api.openai.com/v1/models": (401, {})})
    with pytest.raises(ProviderAuthError):
        await _discover(openai, provider="openai")

    # Cached under its own slug until it is invalidated.
    unused = _FakeClient({})
    assert await _discover(unused)
    ModelDiscoveryEngine.invalidate_cache("trustedrouter", _FAKE_KEY)
    again = _FakeClient(_routes())
    await _discover(again)
    assert len(again.calls) == 2


@pytest.mark.asyncio
async def test_key_can_be_added_and_tested(
    client: TestClient, test_db: AsyncSession, mock_user
):
    from tests.operation_helpers import job_items, run_operation_job_inline

    key = await _add_provider(test_db, mock_user, "trustedrouter")
    with patch("httpx.AsyncClient", return_value=_FakeClient(_routes())):
        response = client.post(f"/api/v1/api-keys/{key.id}/test")
        assert response.status_code == 202
        job = await run_operation_job_inline(client, test_db, response.json()["id"])
    assert job_items(job)[str(key.id)]["status"] == "success"


# --- Chat requests -----------------------------------------------------------


@pytest.mark.parametrize("discovered_first", [True, False])
@pytest.mark.parametrize(
    "model", ["openai/gpt-5.5", "google/gemini-2.5-flash", "trustedrouter/auto"]
)
@pytest.mark.asyncio
async def test_chat_requests_reach_trustedrouter_with_the_full_model_id(
    model, discovered_first, monkeypatch
):
    """Workers start with an empty registry, so both resolution paths matter."""
    from app.ai import llm

    if discovered_first:
        await _discover(_FakeClient(_routes()))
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

    async def call(provider, model):
        await service._call_provider(
            None,
            provider,
            [{"role": "user", "content": "hi"}],
            model,
            api_key_id=None,
            timeout=30,
            cancel_check=None,
            max_tokens=50,
        )
        return acompletion.await_args.kwargs

    sent = await call("trustedrouter", model)
    assert sent["api_key"] == _FAKE_KEY
    assert sent["extra_headers"] == {"X-Title": "Revora"}
    # What LiteLLM itself makes of the prefixed id and base URL.
    wire_model, adapter, _, base = litellm.get_llm_provider(
        sent["model"], api_base=sent["api_base"]
    )
    assert (wire_model, adapter) == (model, "openai")
    assert base == "https://api.trustedrouter.com/v1"

    # The header is for TrustedRouter only.
    assert "extra_headers" not in await call("groq", "llama-3.3-70b-versatile")


# --- Stored catalogue --------------------------------------------------------


@pytest.mark.asyncio
async def test_synced_rows_give_reviews_their_token_limits(
    test_db: AsyncSession, mock_user
):
    await _add_provider(test_db, mock_user, "trustedrouter")
    client = _FakeClient(_routes())
    with patch("httpx.AsyncClient", return_value=client):
        rows = await discovery_engine.sync_provider_models(test_db, "trustedrouter")

    # No user's key is used to read the public list.
    assert client.calls == [(_MODELS_URL, {})]
    assert {row.model_id for row in rows} == {m["id"] for m in _CATALOGUE}
    assert [row.model_id for row in rows if row.is_free] == ["trustedrouter/free"]

    caps = await resolve_model_capabilities(test_db, "trustedrouter", "openai/gpt-5.5")
    assert (caps.input_window, caps.max_output_tokens) == (1050000, 128000)
    assert caps.input_verified
    assert caps.output_verified


@pytest.mark.asyncio
async def test_available_models_reads_both_synced_catalogues(
    client: TestClient, test_db: AsyncSession, mock_user
):
    """Two catalogues share one DB session, so they must not sync at once."""
    await _add_provider(test_db, mock_user, "trustedrouter")
    await _add_provider(test_db, mock_user, "openrouter", raw="sk-or-test-000000000")
    running = 0

    async def sync(_db, provider, force=False):
        nonlocal running
        running += 1
        assert running == 1
        # Yield so an unguarded second branch would start here.
        await asyncio.sleep(0)
        running -= 1
        return [
            DiscoveredModel(
                provider_slug=provider,
                model_id=f"{provider}-model",
                display_name=provider,
                context_window=1000,
                is_free=False,
            )
        ]

    with patch.object(discovery_engine, "sync_provider_models", side_effect=sync):
        response = client.get("/api/v1/repositories/available-models")
    assert response.status_code == 200
    body = response.json()
    assert body["trustedrouter"][0]["model_name"] == "trustedrouter-model"
    assert body["trustedrouter"][0]["metadata"]["context_window"] == 1000
    assert body["openrouter"][0]["model_name"] == "openrouter-model"


@pytest.mark.asyncio
async def test_adapter_reports_a_failed_list_request():
    client = _FakeClient({_MODELS_URL: (503, {})})
    with (
        patch("httpx.AsyncClient", return_value=client),
        pytest.raises(httpx.HTTPStatusError),
    ):
        await TrustedRouterDiscoveryAdapter().fetch_models(_FAKE_KEY)


# --- Seeding -----------------------------------------------------------------


def test_migration_row_matches_the_local_seed_and_is_reversible():
    versions = Path(__file__).parents[1] / "alembic" / "versions"
    spec = importlib.util.spec_from_file_location(
        "trustedrouter001", versions / "20261227_1200_trustedrouter001_provider.py"
    )
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)

    def rows():
        result = conn.execute(
            text("SELECT * FROM provider_registry WHERE slug = 'trustedrouter'")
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

    seed = next(e for e in PROVIDER_CATALOGUE if e["slug"] == "trustedrouter")
    assert {field: row[field] for field in seed} == seed
    assert row["status"] == "available"
    assert row["is_enabled"] and row["allow_key_addition"] and not row["is_managed"]
