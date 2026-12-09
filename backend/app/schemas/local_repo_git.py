"""Schemas for local repository Git introspection and health checks.

Local paths are never included in these payloads.
"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field


class GitHubIdentity(BaseModel):
    owner: str
    repo: str
    avatar_url: str | None = None
    # GitHub repo visibility: public | private | internal | unknown
    visibility: str = "unknown"
    is_private: bool | None = None


class HealthCheckState(BaseModel):
    url: str
    last_checked_at: str | None = None
    last_ok: bool | None = None
    last_status_code: int | None = None
    last_error_type: str | None = None


class LocalGitInfo(BaseModel):
    has_remote: bool
    origin: str | None = None
    branch: str | None = None
    latest_commit: str | None = None
    status: str | None = None
    github: GitHubIdentity | None = None
    health_check: HealthCheckState | None = None
    # Best-known visibility: public | private | internal | unknown
    visibility: str = "unknown"
    is_private: bool | None = None


class LocalHealthConfigUpdate(BaseModel):
    url: str | None = None


class LocalHealthCheckRequest(BaseModel):
    url: str | None = None


class HealthCheckResult(BaseModel):
    ok: bool
    status_code: int | None = None
    error_type: str | None = None
    latency_ms: float | None = None
    checked_at: datetime = Field(default_factory=datetime.now)
