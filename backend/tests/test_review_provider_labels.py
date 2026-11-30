"""Stable provider labels in review selection snapshots (F-04).

The old normalization matched the substring "cloud", so Ollama Cloud was shown
as kLLM Cloud. Labels now come from stable slugs, and any other provider keeps
the label the caller supplied.
"""

from __future__ import annotations

from app.services import review_selection


def test_ollama_cloud_keeps_its_own_label():
    assert (
        review_selection._normalize_provider_name("ollama_cloud", "Ollama Cloud")
        == "Ollama Cloud"
    )
    # With no display name there is nothing to relabel: never invent a label.
    assert review_selection._normalize_provider_name("ollama_cloud", None) is None
    assert review_selection._normalize_provider_name("ollama_cloud", None) != "kLLM Cloud"


def test_kllm_cloud_variants_map_to_kllm_cloud():
    for slug in ("kllm-cloud", "kllm_cloud", "kllm cloud", "kllm-cloud "):
        assert review_selection._normalize_provider_name(slug, "ignored") == "kLLM Cloud"
    # Legacy snapshots that only stored the display name still normalize.
    assert review_selection._normalize_provider_name(None, "kLLM Cloud") == "kLLM Cloud"
    assert review_selection._normalize_provider_name(None, "kllm cloud") == "kLLM Cloud"


def test_local_kllm_label_is_not_confused_with_cloud():
    assert review_selection._normalize_provider_name("kllm", "kLLM") == "kLLM"
    assert review_selection._normalize_provider_name(None, "kLLM") == "kLLM"


def test_other_cloud_named_providers_are_preserved():
    cases = [
        ("gcp-cloud", "Google Cloud"),
        ("cloudflare_ai", "Cloudflare AI"),
        ("aws-cloud", "AWS Cloud"),
        ("some_cloud_vendor", None),
    ]
    for slug, name in cases:
        assert review_selection._normalize_provider_name(slug, name) == name
        assert review_selection._normalize_provider_name(slug, name) != "kLLM Cloud"


def test_unknown_and_empty_labels_are_preserved():
    assert review_selection._normalize_provider_name(None, None) is None
    assert review_selection._normalize_provider_name(None, "  ") == "  "
    assert (
        review_selection._normalize_provider_name("openrouter", "OpenRouter")
        == "OpenRouter"
    )


def test_selection_projection_does_not_relabel_ollama_cloud():
    snapshot = {
        "selection": {
            "selected_provider": "ollama_cloud",
            "selected_provider_slug": "ollama_cloud",
            "selected_provider_name": "Ollama Cloud",
            "selected_model": "qwen3",
            "selection_source": "repository_mapping",
            "repository_mapping_status": "resolved",
        }
    }
    stats = {"provider": "ollama_cloud", "model": "qwen3"}
    fields = review_selection.selection_api_fields_from_values(
        snapshot, "ollama_cloud", "qwen3", "completed", "2026-01-01T00:00:00Z", stats
    )
    assert fields["selected_provider_name"] == "Ollama Cloud"
    assert fields["actual_execution_provider"] == "ollama_cloud"

    cloud_snapshot = {
        "selection": {
            "selected_provider": "kllm-cloud",
            "selected_provider_slug": "kllm-cloud",
            "selected_provider_name": "kLLM Cloud",
            "selected_model": "qwen3.8-27b",
            "selection_source": "routing_fallback",
        }
    }
    cloud_fields = review_selection.selection_api_fields_from_values(
        cloud_snapshot, "kllm-cloud", "qwen3.8-27b", "completed", "2026-01-01T00:00:00Z", {}
    )
    assert cloud_fields["selected_provider_name"] == "kLLM Cloud"
    assert cloud_fields["actual_execution_provider"] == "kLLM Cloud"

