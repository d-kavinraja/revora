"""Review workspace contracts: findings, feedback, policies and intelligence."""

from __future__ import annotations

import uuid
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

FeedbackVerdict = Literal["acknowledged", "false_positive", "resolved"]


class FindingEvidenceRead(BaseModel):
    evidence_type: str
    content: str
    metadata: dict[str, Any] = Field(default_factory=dict)


class FindingFeedbackRead(BaseModel):
    id: uuid.UUID
    finding_id: str
    user_id: uuid.UUID
    verdict: str
    note: str | None = None
    created_at: str | None = None
    updated_at: str | None = None


class ReviewFindingRead(BaseModel):
    id: str
    execution_id: str | None = None
    file_path: str
    line_number: int | None = None
    category: str
    severity: str
    title: str | None = None
    description: str
    suggested_fix: str | None = None
    is_verified: bool
    introduced_by_pr: bool | None = None
    confidence: float
    rejection_reason: str | None = None
    evidence: list[FindingEvidenceRead] = Field(default_factory=list)
    feedback: list[FindingFeedbackRead] = Field(default_factory=list)


class FindingFeedbackCreate(BaseModel):
    verdict: FeedbackVerdict
    note: str | None = Field(None, max_length=4000)


class ReviewPolicyUpdate(BaseModel):
    persona: Literal[
        "balanced",
        "security",
        "performance",
        "maintainability",
        "mentor",
    ] = "balanced"
    strictness: Literal["lenient", "standard", "strict"] = "standard"
    custom_instructions: str | None = Field(None, max_length=4000)
    enabled_agents: list[str] = Field(default_factory=list, max_length=20)
    enabled_skills: list[str] = Field(default_factory=list, max_length=20)
    enabled_categories: list[str] = Field(default_factory=list, max_length=30)
    ignore_patterns: list[str] = Field(default_factory=list, max_length=50)


class ReviewPolicyRead(ReviewPolicyUpdate):
    repository_id: uuid.UUID
    updated_by: uuid.UUID | None = None
    created_at: str | None = None
    updated_at: str | None = None


class CatalogEntry(BaseModel):
    id: str
    label: str
    description: str
    focus: list[str] = Field(default_factory=list)


_Criterion = Annotated[str, StringConstraints(min_length=1, max_length=240)]
_Glob = Annotated[str, StringConstraints(min_length=1, max_length=128)]


class ReviewSkill(CatalogEntry):
    """Trusted, declarative review guidance. Skills cannot execute callbacks."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, strict=True)

    id: str = Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")
    version: str = Field(pattern=r"^[0-9]+\.[0-9]+\.[0-9]+$", max_length=32)
    label: str = Field(min_length=1, max_length=80)
    description: str = Field(min_length=1, max_length=400)
    focus: list[str] = Field(min_length=1, max_length=12)
    criteria: list[_Criterion] = Field(min_length=1, max_length=4)
    globs: list[_Glob] = Field(default_factory=list, max_length=8)


class ReviewPolicyCatalog(BaseModel):
    personas: list[CatalogEntry]
    agents: list[CatalogEntry]
    skills: list[ReviewSkill]
    categories: list[str]
    strictness_levels: list[str]
