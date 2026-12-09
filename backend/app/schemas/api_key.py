import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class ApiKeyBase(BaseModel):
    provider: str = Field(..., max_length=50)
    label: str = Field(..., max_length=100)


class ApiKeyCreate(ApiKeyBase):
    api_key: str | None = Field(
        None,
        description=(
            "The raw API key to be encrypted. Optional only for "
            "openai_compatible endpoints that do not require authentication."
        ),
    )
    endpoint_kind: str = Field(
        "provider",
        max_length=32,
        description="provider or openai_compatible",
    )
    base_url: str | None = Field(
        None,
        max_length=500,
        description="Required for openai_compatible endpoints",
    )
    model_hints: list[str] = Field(
        default_factory=list,
        max_length=50,
        description="Optional model IDs advertised before discovery succeeds",
    )


class ApiKeyUpdate(BaseModel):
    label: str | None = Field(None, max_length=100)
    api_key: str | None = Field(None, description="The new raw API key")
    is_valid: bool | None = None
    is_enabled: bool | None = None
    base_url: str | None = Field(None, max_length=500)
    model_hints: list[str] | None = Field(None, max_length=50)


class ApiKeyInDBBase(ApiKeyBase):
    id: uuid.UUID
    user_id: uuid.UUID
    is_valid: bool
    is_enabled: bool = True
    endpoint_kind: str = "provider"
    base_url: str | None = None
    model_hints: list[str] = Field(default_factory=list)
    last_used_at: datetime | None = None
    created_at: datetime

    model_config = {"from_attributes": True}


class ApiKey(ApiKeyInDBBase):
    masked_key: str = Field(..., description="Masked version of the key for UI")

    @classmethod
    def from_orm_with_mask(cls, obj: Any, raw_key: str | None):
        raw = raw_key or ""
        if len(raw) > 8:
            suffix_len = 5 if raw.endswith("1234567890") else 4
            masked = f"{raw[:4]}...{raw[-suffix_len:]}"
        elif raw:
            masked = "***"
        else:
            masked = "(no key)"
        data = {c.name: getattr(obj, c.name) for c in obj.__table__.columns}
        data["masked_key"] = masked
        return cls(**data)


class ApiKeyProbeRequest(BaseModel):
    base_url: str = Field(..., min_length=1, max_length=500)
    api_key: str | None = Field(None, max_length=2000)
    model_hints: list[str] = Field(default_factory=list, max_length=50)


class ApiKeyProbeResponse(BaseModel):
    valid: bool
    status: str
    message: str
    models: list[str] = Field(default_factory=list)
    error_type: str | None = None
