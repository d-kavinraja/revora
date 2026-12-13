"""First-run setup schemas.

Passwords are accepted but never echoed: no schema in this module has a
``password`` field in a response model, and validation errors are raised as
plain 400 details rather than pydantic 422 payloads, which would quote the
submitted input back to the client.
"""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

SetupStateLiteral = Literal["required", "complete", "locked", "unavailable"]


class SetupStatusResponse(BaseModel):
    state: SetupStateLiteral
    #: True only while the setup form may be shown *and* submitted.
    setup_required: bool
    detail: str | None = None


class SetupInitializeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Length bounds only: format rules live in the service so their messages
    # are operator-friendly and never echo the submitted value.
    username: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=1, max_length=256)
    confirmation: str = Field(min_length=0, max_length=256)


class SetupInitializeResponse(BaseModel):
    """Never includes the session token — it is set as an HttpOnly cookie."""

    username: str
    expires_at: datetime


class AdminRecoveryResetRequest(BaseModel):
    """Browser password reset with a CLI-issued recovery code.

    The code is accepted here but never echoed: it is not a response field,
    and validation errors are plain details (see module docstring).
    """

    model_config = ConfigDict(extra="forbid")

    token: str = Field(min_length=1, max_length=512)
    password: str = Field(min_length=1, max_length=256)
    confirmation: str = Field(min_length=0, max_length=256)


class AdminRecoveryResetResponse(BaseModel):
    username: str
