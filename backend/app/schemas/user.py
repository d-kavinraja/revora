import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, EmailStr, Field


class UserBase(BaseModel):
    name: str = Field(..., max_length=100)
    email: EmailStr


class UserCreate(UserBase):
    password: str = Field(..., min_length=8)


class UserUpdate(BaseModel):
    name: str | None = None
    avatar_url: str | None = None
    default_provider: str | None = None
    settings: dict[str, Any] | None = None
    onboarding_completed: bool | None = None


class UserInDBBase(UserBase):
    id: uuid.UUID
    github_id: int | None = None
    github_username: str | None = None
    avatar_url: str | None = None
    role: str
    is_verified: bool
    default_provider: str | None = None
    onboarding_completed: bool = False
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class User(UserInDBBase):
    pass


class AuthMe(User):
    """Session identity plus how the session was established.

    ``is_local_mode`` lets the client render the local-only workspace without
    guessing from the account's email.
    """

    is_local_mode: bool = False
