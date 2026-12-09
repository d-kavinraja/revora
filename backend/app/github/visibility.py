"""Visibility helpers shared by every repository surface.

``Repository.visibility`` is the single source of truth:
``public`` | ``private`` | ``internal`` | ``unknown``.

GitHub payloads report it explicitly (``visibility``) or as a boolean
(``private``); organization-internal repositories report ``internal``. Nothing
here guesses: a payload with neither field yields ``unknown``.
"""

from __future__ import annotations

from typing import Any

VISIBILITY_VALUES = ("public", "private", "internal", "unknown")


def github_visibility(payload: dict[str, Any] | None) -> str:
    """Return the authoritative visibility from a GitHub repository payload."""
    if not isinstance(payload, dict):
        return "unknown"
    raw = payload.get("visibility")
    if isinstance(raw, str) and raw.strip().lower() in VISIBILITY_VALUES:
        return raw.strip().lower()
    private = payload.get("private")
    if isinstance(private, bool):
        return "private" if private else "public"
    return "unknown"


def is_private_for_visibility(visibility: str | None) -> bool | None:
    """Derive the legacy boolean from visibility; unknown stays ``None``."""
    if visibility == "private":
        return True
    if visibility in ("public", "internal"):
        return False
    return None


def repository_privacy_payload(visibility: str | None) -> dict[str, Any]:
    """Privacy fields for a webhook-shaped repository payload.

    The "visibility" key is always present so a prompt or log can distinguish
    "internal" from "public". The legacy "private" boolean is included only
    when the visibility is known: an unknown repository must not be presented
    to a model as public.
    """
    resolved = visibility if visibility in VISIBILITY_VALUES else "unknown"
    payload: dict[str, Any] = {"visibility": resolved}
    derived = is_private_for_visibility(resolved)
    if derived is not None:
        payload["private"] = derived
    return payload
