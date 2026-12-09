"""Review workspace persistence: per-repository review policies and finding feedback."""

import uuid

from sqlalchemy import ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import JSON_TYPE, Base


class RepositoryReviewPolicy(Base):
    """Configuration-driven review persona and skill selection for one repository."""

    __tablename__ = "repository_review_policies"
    __table_args__ = (
        UniqueConstraint("repo_id", name="uq_repository_review_policies_repo_id"),
    )

    repo_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("repositories.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    persona: Mapped[str] = mapped_column(String(40), default="balanced", nullable=False)
    strictness: Mapped[str] = mapped_column(
        String(20), default="standard", nullable=False
    )
    custom_instructions: Mapped[str | None] = mapped_column(Text, nullable=True)
    enabled_agents: Mapped[list[str]] = mapped_column(
        JSON_TYPE, default=list, nullable=False
    )
    enabled_skills: Mapped[list[str]] = mapped_column(
        JSON_TYPE, default=list, nullable=False
    )
    enabled_categories: Mapped[list[str]] = mapped_column(
        JSON_TYPE, default=list, nullable=False
    )
    ignore_patterns: Mapped[list[str]] = mapped_column(
        JSON_TYPE, default=list, nullable=False
    )
    updated_by: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )


class ReviewFindingFeedback(Base):
    """One reviewer annotation per finding and user."""

    __tablename__ = "review_finding_feedback"
    __table_args__ = (
        UniqueConstraint(
            "review_id",
            "finding_id",
            "user_id",
            name="uq_review_finding_feedback_review_finding_user",
        ),
    )

    review_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("reviews.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    finding_id: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True)
    user_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    verdict: Mapped[str] = mapped_column(String(20), nullable=False)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
