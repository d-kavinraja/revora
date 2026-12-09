from typing import Any

from fastapi import APIRouter, HTTPException

from app.services.model_endpoints import (
    ENDPOINT_KIND_OPENAI_COMPATIBLE,
    EndpointValidationError,
    normalize_base_url,
    normalize_model_hints,
)

router = APIRouter()


@router.get("/theme")
async def get_theme_config():
    return {
        "theme": "dark",
        "glassmorphic": True,
        "primary_color": "#6366f1",  # Indigo
        "background_blur": "blur-md",
        "border_opacity": 0.15,
    }


@router.post("/validate-form")
async def validate_form_payload(payload: dict[str, Any]):
    provider = payload.get("provider")
    api_key = payload.get("api_key")
    label = payload.get("label")
    base_url = payload.get("base_url")
    model_hints = payload.get("model_hints")

    if not provider or not label:
        raise HTTPException(status_code=400, detail="Missing required form fields")

    if provider == ENDPOINT_KIND_OPENAI_COMPATIBLE:
        try:
            normalize_base_url(base_url)
            normalize_model_hints(model_hints)
        except EndpointValidationError as exc:
            field = "base_url" if "Base URL" in exc.message else "model_hints"
            return {"valid": False, "errors": {field: exc.message}}
        if api_key is not None and len(str(api_key).strip()) > 2000:
            return {
                "valid": False,
                "errors": {"api_key": "API Key is too long"},
            }
        return {"valid": True, "errors": {}}

    if not api_key:
        raise HTTPException(status_code=400, detail="Missing required form fields")

    if provider == "openai" and not api_key.startswith("sk-"):
        return {
            "valid": False,
            "errors": {"api_key": "OpenAI keys must start with sk-"},
        }
    if provider == "anthropic" and not api_key.startswith("sk-ant-"):
        return {
            "valid": False,
            "errors": {"api_key": "Anthropic keys must start with sk-ant-"},
        }
    if provider == "groq" and not api_key.startswith("gsk_"):
        return {
            "valid": False,
            "errors": {"api_key": "Groq keys must start with gsk_"},
        }
    if provider == "grok" and not api_key.startswith("xai-"):
        return {"valid": False, "errors": {"api_key": "Grok keys must start with xai-"}}
    if provider == "nvidia" and not api_key.startswith("nvapi-"):
        return {
            "valid": False,
            "errors": {"api_key": "NVIDIA NIM keys must start with nvapi-"},
        }
    if len(api_key) < 15:
        return {"valid": False, "errors": {"api_key": "API Key is too short"}}

    return {"valid": True, "errors": {}}
