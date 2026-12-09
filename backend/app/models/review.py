# ruff: noqa: F821
import uuid
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


#: Exactly one active local review per repository. The predicate drops
#: terminal rows out of the index, so a repository keeps its full history
#: while two concurrent starts can never both insert an active row.
ACTIVE_LOCAL_REVIEW_INDEX = "uq_reviews_active_local_per_repository"


class Review(Base):
    __tablename__ = "reviews"
    __table_args__ = (
        Index(
            ACTIVE_LOCAL_REVIEW_INDEX,
            "repository_id",
            unique=True,
            postgresql_where=text(
                "source = 'local' AND status IN ('queued', 'pending', 'running')"
            ),
            sqlite_where=text(
                "source = 'local' AND status IN ('queued', 'pending', 'running')"
            ),
        ),
    )

    #: GitHub pull-request reviews always carry a pr_id. Local reviews have no
    #: pull request at all and are owned through repository_id instead.
    pr_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("pull_requests.id", ondelete="CASCADE"), index=True, nullable=True
    )
    #: "github" (webhook/PR lifecycle) or "local" (local working-tree review).
    source: Mapped[str] = mapped_column(
        String(16), default="github", server_default="github", nullable=False, index=True
    )
    #: Set for local reviews so ownership resolves without a GitHub installation.
    repository_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("repositories.id", ondelete="CASCADE"), nullable=True, index=True
    )
    status: Mapped[str] = mapped_column(String(50), default="pending", nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    github_check_run_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    # The single top-level GitHub comment holding this review's summary.
    # Reused (edited) on reruns so the PR never accumulates duplicate Revora comments.
    github_comment_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)

    # Relationships
    pull_request: Mapped["PullRequest"] = relationship("PullRequest")
    repository: Mapped["Repository"] = relationship("Repository")
    comments: Mapped[list["ReviewComment"]] = relationship(
        "ReviewComment", back_populates="review", cascade="all, delete-orphan"
    )


class ReviewComment(Base):
    __tablename__ = "review_comments"

    review_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("reviews.id", ondelete="CASCADE"), index=True, nullable=False
    )
    file_path: Mapped[str] = mapped_column(String(500), nullable=False)
    line_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    body: Mapped[str] = mapped_column(String, nullable=False)
    comment_type: Mapped[str] = mapped_column(
        String(50), nullable=False
    )  # e.g. bug, security, performance
    severity: Mapped[str] = mapped_column(
        String(20), nullable=False
    )  # e.g. low, medium, high, critical

    # Relationships
    review: Mapped["Review"] = relationship("Review", back_populates="comments")
