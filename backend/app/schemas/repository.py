"""Repository source request/response contracts.

Local paths are accepted on input but never echoed on output.
"""

from __future__ import annotations

import uuid
from typing import Any

from pydantic import BaseModel, Field


class LocalRepositoryCreate(BaseModel):
    path: str = Field(..., min_length=1, max_length=4096)
    label: str | None = Field(None, max_length=100)


class RepositorySourceMetadata(BaseModel):
    source_kind: str
    root_label: str | None = None
    is_git: bool | None = None
    file_count: int | None = None
    total_bytes: int | None = None
    last_analyzed_at: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class LocalRepositoryRead(BaseModel):
    id: uuid.UUID
    name: str
    full_name: str
    description: str | None = None
    language: str | None = None
    # Null until a GitHub remote is verified; never a defaulted boolean.
    is_private: bool | None = None
    visibility: str = "unknown"
    source_kind: str
    root_label: str | None = None
    is_git: bool | None = None
    file_count: int | None = None
    total_bytes: int | None = None
    reviews_enabled: bool
    fallback_enabled: bool = False
    total_reviews: int = 0
    active_review_status: str | None = None
    last_reviewed_at: str | None = None
    settings: dict[str, Any] = Field(default_factory=dict)
    created_at: str | None = None
    last_analyzed_at: str | None = None
    analysis_status: str | None = None
    analysis_error: str | None = None
    analysis_duration_ms: float | None = None


class RepositoryWorkspaceRead(BaseModel):
    repository_id: uuid.UUID
    source_kind: str
    display_name: str
    read_only: bool
    root_label: str | None = None
    is_git: bool | None = None
    file_count: int | None = None
    total_bytes: int | None = None
    path_hash: str | None = None


class LocalBrowseEntry(BaseModel):
    """One folder inside the host directory picker."""

    name: str
    path: str
    is_git_repo: bool = False
    is_already_connected: bool = False


class LocalBrowseRoot(BaseModel):
    """An operator-configured root, offered as a quick-browse shortcut."""

    label: str
    path: str


class LocalBrowseResponse(BaseModel):
    """One directory listing from the sandboxed host folder browser.

    ``current_path`` is null for the roots overview. ``parent_path`` is null
    when the current directory is already a root (so "up" returns to the
    overview). Absolute paths are returned on purpose: the picker exists so a
    user can select a checkout inside an operator-approved root.
    """

    current_path: str | None = None
    parent_path: str | None = None
    is_git_repo: bool = False
    can_select: bool = False
    entries: list[LocalBrowseEntry] = Field(default_factory=list)
    roots: list[LocalBrowseRoot] = Field(default_factory=list)
