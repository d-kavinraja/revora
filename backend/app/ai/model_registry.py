import logging
from dataclasses import dataclass
from datetime import UTC, datetime

from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)

#: LiteLLM model-cost keys that describe how many tokens a model can *read*.
#: ``max_input_tokens`` is the current key; ``max_tokens`` is the legacy one and
#: is consulted only as a fallback, because in older catalogues it meant the
#: total window rather than an output limit.
_INPUT_WINDOW_KEYS: tuple[str, ...] = ("max_input_tokens", "context_window", "max_tokens")
#: LiteLLM model-cost key that describes how many tokens a model can *emit*.
_OUTPUT_WINDOW_KEYS: tuple[str, ...] = ("max_output_tokens", "max_completion_tokens")


def _positive_int(value: object) -> int | None:
    """Coerce a catalogue value to a usable token count, or ``None``.

    Catalogues are third-party data: a value may be a string, a float, a bool,
    ``None`` or a negative number. Anything that is not a strictly positive
    integer token count is treated as unknown rather than guessed, so no
    consumer can be handed a nonsensical window.
    """
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, str):
        value = value.strip()
        if not value:
            return None
    elif isinstance(value, float):
        # ``128000.0`` is the same token count; ``1.5`` is not a token count.
        if not value.is_integer():
            return None
    try:
        number = int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError, OverflowError):
        return None
    return number if number > 0 else None


def resolve_token_limits(
    metadata: object,
    *,
    context_window_override: int | None = None,
    max_output_override: int | None = None,
) -> tuple[int | None, int | None]:
    """Return ``(context_window, max_output_tokens)`` for one model.

    Precedence for the input/context window:

    1. an explicit application override (provider/model configuration),
    2. ``max_input_tokens`` (the current LiteLLM key),
    3. legacy ``max_tokens`` (compatibility only),
    4. ``None`` - unknown. Never a guessed value.

    Precedence for the output limit is the same shape: the explicit override,
    then ``max_output_tokens``, then ``None``. The two are never conflated: an
    output cap is not an input window, and the input window is never filled
    from an output-only key.
    """
    window = _positive_int(context_window_override)
    output = _positive_int(max_output_override)

    if not isinstance(metadata, dict):
        return window, output

    if window is None:
        for key in _INPUT_WINDOW_KEYS:
            window = _positive_int(metadata.get(key))
            if window is not None:
                break
    if output is None:
        for key in _OUTPUT_WINDOW_KEYS:
            output = _positive_int(metadata.get(key))
            if output is not None:
                break
    return window, output


class CanonicalModel(BaseModel):
    """
    Unified Source of Truth for an LLM Model across the entire platform.
    """

    provider: str
    provider_model_name: str
    canonical_model_name: str
    litellm_model_name: str
    model_name: str  # alias for canonical_model_name for backward compatibility

    accessible: bool = True
    deprecated: bool = False
    preview: bool = False
    experimental: bool = False
    enterprise_only: bool = False
    region_supported: bool = True

    #: Tokens the model can read for one request. ``None`` means unknown.
    context_window: int | None = None
    #: Tokens the model can emit for one request. ``None`` means unknown.
    #: Never conflated with ``context_window``.
    max_output_tokens: int | None = None
    input_cost: float = 0.0
    output_cost: float = 0.0

    supports_streaming: bool = True
    supports_function_calling: bool = False
    supports_vision: bool = False
    supports_reasoning: bool = False

    #: Where ``context_window`` came from: ``"metadata"`` (the LiteLLM
    #: catalogue), ``"override"`` (provider/model configuration) or ``None``
    #: (unknown). Downstream code must never present an unknown window as
    #: verified.
    context_window_source: str | None = None

    status: str = "available"
    validation_timestamp: str = Field(
        default_factory=lambda: datetime.now(UTC).isoformat()
    )


class CanonicalModelRegistry:
    """
    In-memory singleton registry to store and resolve models.
    Provides standard O(1) lookups by provider/canonical_name.
    """

    def __init__(self):
        # Nested dictionary mapping: dict[provider][canonical_model_name] -> CanonicalModel
        self._registry: dict[str, dict[str, CanonicalModel]] = {}

    def register(self, model: CanonicalModel) -> None:
        """Register a normalized model into the registry."""
        provider = model.provider.lower()
        if provider not in self._registry:
            self._registry[provider] = {}

        self._registry[provider][model.canonical_model_name] = model

    def resolve(self, provider: str, model_name: str) -> CanonicalModel | None:
        """
        Resolve a model name to its CanonicalModel.
        Tries canonical name first, then litellm name, then provider name.
        """
        provider = provider.lower()
        if provider not in self._registry:
            return None

        provider_models = self._registry[provider]

        # 1. Exact match on canonical name
        if model_name in provider_models:
            return provider_models[model_name]

        # 2. Match by litellm_model_name or provider_model_name
        for m in provider_models.values():
            if (
                m.litellm_model_name == model_name
                or m.provider_model_name == model_name
            ):
                return m

        # 3. Handle prefix stripping explicitly (e.g. if the user assigned gemini/gemini-2.5-flash)
        stripped_name = model_name
        if stripped_name.startswith(f"{provider}/"):
            stripped_name = stripped_name[len(f"{provider}/") :]
            if stripped_name in provider_models:
                return provider_models[stripped_name]

        return None

    def get_all_for_provider(self, provider: str) -> list[CanonicalModel]:
        """Return all models currently registered for a given provider."""
        provider = provider.lower()
        if provider not in self._registry:
            return []
        return list(self._registry[provider].values())

    def clear(self):
        """Clear the registry."""
        self._registry.clear()

    def discover_models(self):
        """Automatically discover and register models from LiteLLM's model cost dictionary."""
        import litellm

        if not hasattr(litellm, "model_cost"):
            logger.warning("litellm.model_cost not found. Cannot auto-discover models.")
            return

        logger.info(
            f"Discovering models from litellm (found {len(litellm.model_cost)} entries)..."
        )
        discovered_count = 0

        for model_key, metadata in litellm.model_cost.items():
            if not isinstance(metadata, dict):
                continue

            provider = metadata.get("litellm_provider", "")
            if not provider:
                if "/" in model_key:
                    provider = model_key.split("/")[0]
                else:
                    if model_key.startswith("gemini"):
                        provider = "gemini"
                    elif model_key.startswith("gpt"):
                        provider = "openai"
                    elif model_key.startswith("claude"):
                        provider = "anthropic"
                    else:
                        continue

            provider = provider.lower()

            canonical_name = model_key
            canonical_name = canonical_name.removeprefix(f"{provider}/")

            input_cost = metadata.get("input_cost_per_token", 0.0)
            output_cost = metadata.get("output_cost_per_token", 0.0)
            # Keep input window and output cap separate: older catalogues use
            # max_tokens as the total/input window, while current entries expose
            # max_input_tokens and max_output_tokens independently.
            context_window, max_output_tokens = resolve_token_limits(metadata)

            c_model = CanonicalModel(
                provider=provider,
                provider_model_name=canonical_name,
                canonical_model_name=canonical_name,
                litellm_model_name=model_key,
                model_name=canonical_name,
                context_window=context_window,
                max_output_tokens=max_output_tokens,
                input_cost=input_cost * 1000,
                output_cost=output_cost * 1000,
                status="available",
                accessible=True,
            )
            self.register(c_model)
            discovered_count += 1

        logger.info(
            f"Successfully auto-discovered and registered {discovered_count} models."
        )


# Global Singleton
canonical_registry = CanonicalModelRegistry()


# ---------------------------------------------------------------------------
# Capability contract (B9): provider-scoped, per-field provenance
# ---------------------------------------------------------------------------
#
# One place answers "what can this provider/model actually do?" for the whole
# product. Every value carries its own provenance, because a verified input
# window says nothing about the output cap and neither of them may be invented.
#
# The curated kLLM Cloud catalogue is scoped to the kLLM Cloud *provider*: a
# model id that happens to match a cloud catalogue entry must never hand its
# window to Ollama, an OpenAI-compatible endpoint or a custom provider (Batch 9
# finding F1). A bare identifier never implies a cloud provider identity.

#: The capability value came from catalogue/provider metadata that knows it.
CAPABILITY_SOURCE_METADATA = "metadata"
#: The capability value came from an explicit operator override.
CAPABILITY_SOURCE_OVERRIDE = "override"
#: No trustworthy value exists; a documented conservative fallback stands in and
#: is always disclosed as an assumption.
CAPABILITY_SOURCE_ASSUMED = "assumed"
#: No value and no fallback policy applies (e.g. no provider/model selected).
CAPABILITY_SOURCE_UNKNOWN = "unknown"

#: Metadata keys an operator may set on a discovered-model row to pin a
#: capability. They live in the existing JSON column, so no migration is needed.
_OVERRIDE_CONTEXT_WINDOW_KEYS: tuple[str, ...] = ("context_window_override",)
_OVERRIDE_OUTPUT_KEYS: tuple[str, ...] = (
    "max_output_tokens_override",
    "max_completion_tokens_override",
)

#: Namespace prefixes a selectable model key may carry in front of the bare id.
_MODEL_KEY_PREFIXES: tuple[str, ...] = (
    "openai/",
    "ollama/",
    "nvidia_nim/",
    "groq/",
    "anthropic/",
    "deepseek/",
    "xai/",
    "openrouter/",
    "gemini/",
    "cohere_chat/",
    "mistral/",
)


def is_kllm_cloud_provider(provider: object) -> bool:
    """Whether *provider* positively identifies the kLLM Cloud relay.

    Accepted forms are the catalogue slug (``kllm-cloud``), its display name
    (``kLLM Cloud``) and the obvious underscore/space variants. The local
    ``kllm`` relay provider is deliberately **not** accepted: it is a different
    provider with its own models, and a bare id on it must never inherit a
    cloud catalogue value.
    """
    try:
        from app.services.kllm_cloud_catalog import (
            CLOUD_PROVIDER_NAME,
            CLOUD_PROVIDER_SLUG,
        )

        accepted = {CLOUD_PROVIDER_SLUG, CLOUD_PROVIDER_NAME.lower(), "kllmcloud"}
    except Exception:  # pragma: no cover - catalogue optional
        accepted = {"kllm-cloud", "kllm cloud", "kllmcloud"}
    text = str(provider or "").strip().lower()
    if not text:
        return False
    return text in accepted or text.replace("_", "-").replace(" ", "-") in accepted


def canonical_model_candidates(
    model: str | None, provider: str | None = None
) -> tuple[str, ...]:
    """Every identifier form one model selection may be stored under.

    Order is significant: the identifier as given comes first, then its bare
    form, then - and only for a kLLM Cloud selection - the composed cloud key,
    so a caller reading ``[0]`` gets what was asked for and ``[-1]`` the most
    canonical form. A bare identifier never *creates* a cloud identity: the
    composed key is added only when the provider already is kLLM Cloud.
    """
    raw = str(model or "").strip()
    if not raw:
        return ()
    forms: list[str] = [raw]
    bare = raw
    from app.services.kllm_cloud_catalog import is_cloud_key, parse_cloud_key

    if is_cloud_key(raw):
        try:
            bare = parse_cloud_key(raw) or raw
        except Exception:
            # An invalid cloud key stays as given; the catalogue lookup simply
            # will not match, which is the honest outcome for a bad id.
            bare = raw
    elif is_kllm_cloud_provider(provider):
        # Bare id on a cloud selection: the selectable key is the composed form.
        try:
            from app.services.kllm_cloud_catalog import cloud_key

            composed = cloud_key(raw)
            if composed not in forms:
                forms.append(composed)
        except Exception:  # pragma: no cover - catalogue optional
            pass
    if bare != raw and bare not in forms:
        forms.append(bare)
    if bare == raw:
        for prefix in _MODEL_KEY_PREFIXES:
            if raw.startswith(prefix):
                stripped = raw[len(prefix) :]
                if stripped and stripped not in forms:
                    forms.append(stripped)
                break
    return tuple(dict.fromkeys(forms))


def bare_model_id(model: str | None, provider: str | None = None) -> str:
    """The model id a catalogue row is stored under (no provider namespace)."""
    candidates = canonical_model_candidates(model, provider)
    if not candidates:
        return ""
    raw = candidates[0]
    try:
        from app.services.kllm_cloud_catalog import is_cloud_key, parse_cloud_key

        if is_cloud_key(raw):
            return parse_cloud_key(raw) or raw
    except Exception:  # pragma: no cover - catalogue optional
        pass
    for prefix in _MODEL_KEY_PREFIXES:
        if raw.startswith(prefix):
            return raw[len(prefix) :]
    return raw


@dataclass(frozen=True)
class CanonicalIdentifiers:
    """The identity forms one (provider, model) selection may be stored under."""

    provider: str
    provider_aliases: tuple[str, ...]
    model: str
    model_candidates: tuple[str, ...]
    bare_model: str = ""


def canonical_identifiers(
    provider: str | None, model: str | None, *, aliases: tuple[str, ...] = ()
) -> CanonicalIdentifiers:
    """Identity of one selection: the provider forms and the model forms."""
    provider_text = str(provider or "").strip()
    alias_forms = [provider_text] if provider_text else []
    for alias in aliases:
        text = str(alias or "").strip()
        if text and text not in alias_forms:
            alias_forms.append(text)
    model_text = str(model or "").strip()
    return CanonicalIdentifiers(
        provider=provider_text,
        provider_aliases=tuple(alias_forms),
        model=model_text,
        model_candidates=canonical_model_candidates(model_text, provider_text),
        bare_model=bare_model_id(model_text, provider_text),
    )


async def _provider_aliases(db: object, provider: str) -> tuple[str, ...]:
    """Slug and display name for a provider, when the registry knows it.

    Best effort: a registry that is unavailable (or a test double that does not
    implement it) must not stop capability resolution - it only means the
    provider is matched by the string it was given.
    """
    aliases = [provider] if provider else []
    try:
        from app.services.provider_registry import provider_registry_service

        row = await provider_registry_service.get_by_identifier(  # type: ignore[arg-type]
            db, provider
        )
        if row is not None:
            for value in (getattr(row, "slug", None), getattr(row, "name", None)):
                text = str(value or "").strip()
                if text and text not in aliases:
                    aliases.append(text)
    except Exception:
        pass
    return tuple(aliases)


def _override_value(metadata: dict, keys: tuple[str, ...]) -> int | None:
    for key in keys:
        value = _positive_int(metadata.get(key))
        if value is not None:
            return value
    return None


async def _capability_row(db: object, provider_slug: str, model_id: str):
    """One ``(context_window, raw_metadata)`` row, or ``None``."""
    if not provider_slug or not model_id:
        return None
    try:
        from sqlalchemy import select

        from app.models.discovered_model import DiscoveredModel

        result = await db.execute(  # type: ignore[attr-defined]
            select(DiscoveredModel.context_window, DiscoveredModel.raw_metadata)
            .where(DiscoveredModel.provider_slug == provider_slug)
            .where(DiscoveredModel.model_id == model_id)
            .limit(1)
        )
        return result.first()
    except Exception:
        return None


def _curated_cloud_window(model_id: str) -> int | None:
    """The curated kLLM Cloud context window for a **chat** model id.

    Only ``CHAT_MODELS`` may answer here. Media and swarm entries describe a
    different capability with different limits, so an id that only exists in
    those catalogues yields ``None`` and the caller falls back to the documented
    assumption instead of a borrowed number.
    """
    try:
        from app.services.kllm_cloud_catalog import (
            CHAT_MODELS,
            alias_target,
        )

        entry = CHAT_MODELS.get(model_id)
        if entry is None:
            target = alias_target(model_id)
            entry = CHAT_MODELS.get(target) if target else None
    except Exception:  # pragma: no cover - catalogue is optional
        return None
    if entry is None:
        return None
    return _positive_int(entry.context_window)


@dataclass(frozen=True)
class ModelCapabilities:
    """What a provider/model can do, with a source for every field."""

    provider: str
    model: str
    input_window: int | None
    input_source: str
    max_output_tokens: int | None
    output_source: str
    #: True when two stored identities disagreed: no value is chosen from an
    #: ambiguous match, because picking one would be a guess.
    ambiguous: bool = False
    matched_identifiers: tuple[str, ...] = ()

    @property
    def input_verified(self) -> bool:
        return self.input_source in (
            CAPABILITY_SOURCE_METADATA,
            CAPABILITY_SOURCE_OVERRIDE,
        )

    @property
    def output_verified(self) -> bool:
        return self.output_source in (
            CAPABILITY_SOURCE_METADATA,
            CAPABILITY_SOURCE_OVERRIDE,
        )


async def resolve_model_capabilities(
    db: object,
    provider: str | None,
    model: str | None,
    *,
    fallback_window: int | None = None,
) -> ModelCapabilities:
    """Resolve a model's input window and output cap, each with its provenance.

    Precedence, per field and independently:

    1. an explicit operator override on the discovered-model row,
    2. verified catalogue/provider metadata for a matching identity,
    3. the curated kLLM Cloud catalogue - **only when the provider itself is
       kLLM Cloud** and the bare id names a supported chat model,
    4. a documented conservative fallback (``fallback_window``), labelled
       ``assumed``; ``unknown`` when no fallback is offered.

    An ambiguous match (two stored identities that disagree) yields no value
    instead of an arbitrary one. Provider identity is decided here, in the
    capability layer; the budget allocation never branches on a provider name.
    """
    identifiers = canonical_identifiers(
        provider, model, aliases=await _provider_aliases(db, str(provider or ""))
    )
    matched: list[str] = []
    windows: set[int] = set()
    override_window: int | None = None
    metadata_window: int | None = None
    metadata_output: int | None = None
    override_output: int | None = None

    for alias in identifiers.provider_aliases:
        for candidate in identifiers.model_candidates:
            row = await _capability_row(db, alias, candidate)
            if row is None:
                continue
            matched.append(f"{alias}/{candidate}")
            stored_window = _positive_int(row[0])
            metadata = row[1] if isinstance(row[1], dict) else {}
            if stored_window is not None:
                windows.add(stored_window)
            override_window = override_window or _override_value(
                metadata, _OVERRIDE_CONTEXT_WINDOW_KEYS
            )
            override_output = override_output or _override_value(
                metadata, _OVERRIDE_OUTPUT_KEYS
            )
            if metadata_output is None or metadata_window is None:
                # A row written before the column existed keeps its raw payload;
                # the shared resolver still reads ``max_input_tokens`` and the
                # legacy ``max_tokens`` out of it, so nothing needs a re-sync.
                resolved_window, resolved_output = resolve_token_limits(metadata)
                metadata_window = metadata_window or resolved_window
                metadata_output = metadata_output or resolved_output

    input_window: int | None = None
    input_source = CAPABILITY_SOURCE_UNKNOWN
    ambiguous = len(windows) > 1

    if ambiguous:
        # Two identities disagree: report the conflict, choose neither.
        input_window = None
    elif override_window is not None:
        input_window = override_window
        input_source = CAPABILITY_SOURCE_OVERRIDE
    elif windows:
        input_window = next(iter(windows))
        input_source = CAPABILITY_SOURCE_METADATA
    elif metadata_window is not None:
        # A legacy row with a NULL column but a usable raw payload.
        input_window = metadata_window
        input_source = CAPABILITY_SOURCE_METADATA
    elif is_kllm_cloud_provider(
        identifiers.provider
    ) or any(is_kllm_cloud_provider(alias) for alias in identifiers.provider_aliases):
        # Provider-scoped curated catalogue (Batch 9, F1): only a kLLM Cloud
        # selection may borrow a window from the cloud catalogue, and only for
        # a supported chat model. Any other provider with the same bare id
        # keeps the conservative fallback and its ``assumed`` provenance.
        curated_window = _curated_cloud_window(identifiers.bare_model)
        if curated_window is not None:
            input_window = curated_window
            input_source = CAPABILITY_SOURCE_METADATA
            matched.append(f"catalogue/{identifiers.bare_model}")
    if input_window is None and not ambiguous and fallback_window:
        input_window = int(fallback_window)
        input_source = CAPABILITY_SOURCE_ASSUMED

    if override_output is not None:
        max_output, output_source = override_output, CAPABILITY_SOURCE_OVERRIDE
    elif metadata_output is not None:
        max_output, output_source = metadata_output, CAPABILITY_SOURCE_METADATA
    else:
        max_output, output_source = None, CAPABILITY_SOURCE_UNKNOWN

    return ModelCapabilities(
        provider=identifiers.provider,
        model=identifiers.model,
        input_window=input_window,
        input_source=input_source,
        max_output_tokens=max_output,
        output_source=output_source,
        ambiguous=ambiguous,
        matched_identifiers=tuple(dict.fromkeys(matched)),
    )
