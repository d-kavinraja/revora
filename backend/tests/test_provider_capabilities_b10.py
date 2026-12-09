"""B10.1: provider-scoped model capability resolution.

The production defect these tests prevent: one provider's metadata being lent to
another provider's model because the *identifier* looked similar, and a declared
output cap being confused with an input window.

Every case here is offline: the database is a fake that answers one row per
(provider, model) lookup, and no provider is contacted.
"""

from __future__ import annotations

import pytest

from app.ai import model_registry as registry
from app.ai.model_registry import (
    CAPABILITY_SOURCE_ASSUMED,
    CAPABILITY_SOURCE_METADATA,
    CAPABILITY_SOURCE_OVERRIDE,
    CAPABILITY_SOURCE_UNKNOWN,
    resolve_model_capabilities,
)


class _Row:
    def __init__(self, value):
        self._value = value

    def first(self):
        return self._value

    def scalars(self):
        return self

    def all(self):
        return [] if self._value is None else [self._value]


class _FakeDb:
    """Answers a discovered-model lookup from a (provider, model) table."""

    def __init__(self, rows: dict[tuple[str, str], tuple[int | None, dict | None]]):
        self._rows = rows
        self.lookups: list[tuple[str, str]] = []

    async def execute(self, statement):
        # The statement's bound parameters name the provider and model.
        params = statement.compile().params
        values = list(params.values())
        provider = str(values[0]) if values else ""
        model = str(values[1]) if len(values) > 1 else ""
        self.lookups.append((provider, model))
        return _Row(self._rows.get((provider, model)))


async def _resolve(db, provider, model, fallback=8192):
    return await resolve_model_capabilities(db, provider, model, fallback_window=fallback)


# ---------------------------------------------------------------------------
# provider identity decides whose metadata answers
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_same_model_id_resolves_differently_per_provider():
    """A window discovered for one provider is never lent to another."""
    db = _FakeDb({("groq", "openai/gpt-oss-20b"): (131072, None)})

    groq = await _resolve(db, "groq", "openai/gpt-oss-20b")
    ollama = await _resolve(db, "ollama", "openai/gpt-oss-20b")
    compatible = await _resolve(db, "openai_compatible", "openai/gpt-oss-20b")

    assert groq.input_window == 131072
    assert groq.input_source == CAPABILITY_SOURCE_METADATA
    assert ollama.input_window == 8192
    assert ollama.input_source == CAPABILITY_SOURCE_ASSUMED
    assert compatible.input_window == 8192
    assert compatible.input_source == CAPABILITY_SOURCE_ASSUMED


@pytest.mark.asyncio
async def test_groq_without_discovered_metadata_is_assumed_not_invented():
    """No discovery row means an explicit assumption, never a guessed window."""
    db = _FakeDb({})
    caps = await _resolve(db, "groq", "openai/gpt-oss-20b")
    assert caps.input_window == 8192
    assert caps.input_source == CAPABILITY_SOURCE_ASSUMED
    assert caps.max_output_tokens is None


@pytest.mark.asyncio
async def test_kllm_cloud_keeps_its_curated_window_and_others_do_not():
    db = _FakeDb({})
    cloud = await _resolve(db, "kllm-cloud", "qwen3.8-27b")
    other = await _resolve(db, "openai_compatible", "qwen3.8-27b")
    assert cloud.input_window == 131072
    assert cloud.input_source == CAPABILITY_SOURCE_METADATA
    assert other.input_window == 8192
    assert other.input_source == CAPABILITY_SOURCE_ASSUMED


@pytest.mark.asyncio
async def test_a_media_identifier_never_answers_a_chat_window():
    """Media catalogue entries describe a different capability."""
    db = _FakeDb({})
    caps = await _resolve(db, "kllm-cloud", "fastwan2.2-ti2v-5b")
    assert caps.input_window == 8192
    assert caps.input_source == CAPABILITY_SOURCE_ASSUMED


# ---------------------------------------------------------------------------
# declared output caps are separate from input windows
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_declared_output_cap_is_read_and_kept_separate():
    """Groq declares max_completion_tokens; it is an output cap, not a window."""
    db = _FakeDb(
        {("groq", "openai/gpt-oss-20b"): (131072, {"max_completion_tokens": 32768})}
    )
    caps = await _resolve(db, "groq", "openai/gpt-oss-20b")
    assert caps.input_window == 131072
    assert caps.input_source == CAPABILITY_SOURCE_METADATA
    assert caps.max_output_tokens == 32768


@pytest.mark.asyncio
async def test_an_output_only_payload_never_becomes_an_input_window():
    """A metadata payload with an output cap but no window stays window-unknown."""
    db = _FakeDb({("groq", "some-model"): (None, {"max_completion_tokens": 4096})})
    caps = await _resolve(db, "groq", "some-model", fallback=None)
    assert caps.input_window is None
    assert caps.input_source == CAPABILITY_SOURCE_UNKNOWN
    assert caps.max_output_tokens == 4096


# ---------------------------------------------------------------------------
# overrides, ambiguity and garbage input
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_an_operator_override_wins_over_provider_metadata():
    db = _FakeDb(
        {
            ("groq", "openai/gpt-oss-20b"): (
                131072,
                {"context_window_override": 65536, "max_output_tokens_override": 8192},
            )
        }
    )
    caps = await _resolve(db, "groq", "openai/gpt-oss-20b")
    assert caps.input_window == 65536
    assert caps.input_source == CAPABILITY_SOURCE_OVERRIDE
    assert caps.max_output_tokens == 8192


@pytest.mark.asyncio
async def test_conflicting_stored_identities_are_reported_not_guessed():
    """Two identities that disagree yield no value and say so."""
    # Both candidate identities of "openai/gpt-oss-20b" are stored and disagree.
    db = _FakeDb(
        {
            ("groq", "openai/gpt-oss-20b"): (131072, None),
            ("groq", "gpt-oss-20b"): (32768, None),
        }
    )
    caps = await _resolve(db, "groq", "openai/gpt-oss-20b", fallback=None)
    assert caps.ambiguous is True
    assert caps.input_window is None
    assert caps.input_source == CAPABILITY_SOURCE_UNKNOWN


@pytest.mark.asyncio
@pytest.mark.parametrize("stored", ["lots", -1, 0, 3.5, True])
async def test_unusable_catalogue_values_are_treated_as_unknown(stored):
    """Third-party data is untrusted: only a positive int is a token count."""
    db = _FakeDb({("groq", "weird-model"): (stored, {"max_completion_tokens": stored})})
    caps = await _resolve(db, "groq", "weird-model", fallback=None)
    assert caps.input_window is None
    assert caps.max_output_tokens is None


@pytest.mark.asyncio
async def test_a_prefixed_selection_matches_the_bare_discovered_id():
    """The UI shows ``groq/openai/gpt-oss-20b``; discovery stores the bare id."""
    db = _FakeDb({("groq", "openai/gpt-oss-20b"): (131072, None)})
    caps = await _resolve(db, "groq", "groq/openai/gpt-oss-20b")
    assert caps.input_window == 131072
    assert caps.input_source == CAPABILITY_SOURCE_METADATA


# ---------------------------------------------------------------------------
# the Groq discovery adapter itself
# ---------------------------------------------------------------------------


def test_groq_adapter_is_registered_for_its_own_slug():
    from app.ai.discovery.engine import DiscoveryEngineService

    engine = DiscoveryEngineService()
    adapter = engine.adapters["groq"]
    assert adapter.provider_slug == "groq"
    # And it must not be borrowable by another provider's slug.
    assert engine.adapters["openai"].provider_slug == "openai"


@pytest.mark.asyncio
async def test_groq_discovery_records_only_declared_values(monkeypatch):
    import httpx

    from app.ai.discovery.groq import GroqDiscoveryAdapter

    payload = {
        "data": [
            {
                "id": "openai/gpt-oss-20b",
                "context_window": 131072,
                "max_completion_tokens": 32768,
            },
            {"id": "llama-3.1-8b-instant", "context_window": 131072},
            # No declared limits at all: must stay unknown, not invented.
            {"id": "some-new-model"},
            # Non-chat entries are filtered.
            {"id": "whisper-large-v3", "context_window": 448},
        ]
    }

    class _Response:
        def raise_for_status(self):
            return None

        def json(self):
            return payload

    class _Client:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def get(self, url, headers=None, timeout=None):
            assert url == GroqDiscoveryAdapter.GROQ_MODELS_URL
            assert headers["Authorization"] == "Bearer test-key"
            return _Response()

    monkeypatch.setattr(httpx, "AsyncClient", lambda *a, **k: _Client())
    models = await GroqDiscoveryAdapter().fetch_models("test-key")
    by_id = {model.model_id: model for model in models}

    assert "whisper-large-v3" not in by_id
    assert by_id["openai/gpt-oss-20b"].context_window == 131072
    assert by_id["openai/gpt-oss-20b"].raw_metadata["max_completion_tokens"] == 32768
    assert by_id["some-new-model"].context_window is None
    assert by_id["some-new-model"].provider_slug == "groq"
    assert all(model.last_synced_at is not None for model in models)


@pytest.mark.asyncio
async def test_a_discovered_groq_row_resolves_through_the_shared_contract(monkeypatch):
    """End to end: adapter output -> discovered row -> capability resolution."""
    import httpx

    from app.ai.discovery.groq import GroqDiscoveryAdapter

    payload = {
        "data": [
            {
                "id": "openai/gpt-oss-20b",
                "context_window": 131072,
                "max_completion_tokens": 32768,
            }
        ]
    }

    class _Response:
        def raise_for_status(self):
            return None

        def json(self):
            return payload

    class _Client:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def get(self, url, headers=None, timeout=None):
            return _Response()

    monkeypatch.setattr(httpx, "AsyncClient", lambda *a, **k: _Client())
    models = await GroqDiscoveryAdapter().fetch_models("test-key")
    row = models[0]

    db = _FakeDb({("groq", "openai/gpt-oss-20b"): (row.context_window, row.raw_metadata)})
    caps = await _resolve(db, "groq", "groq/openai/gpt-oss-20b")
    assert caps.input_window == 131072
    assert caps.input_source == CAPABILITY_SOURCE_METADATA
    assert caps.max_output_tokens == 32768


def test_token_limit_keys_do_not_conflate_input_and_output():
    """The key lists stay disjoint: a window key never doubles as an output cap."""
    assert "context_window" in registry._INPUT_WINDOW_KEYS
    assert "max_completion_tokens" in registry._OUTPUT_WINDOW_KEYS
    assert not set(registry._INPUT_WINDOW_KEYS) & set(registry._OUTPUT_WINDOW_KEYS)
