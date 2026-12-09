# ruff: noqa: F821
import uuid
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import JSON_TYPE, Base


class Installation(Base):
    __tablename__ = "installations"

    installation_id: Mapped[int] = mapped_column(
        BigInteger, unique=True, index=True, nullable=False
    )
    account_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    account_login: Mapped[str] = mapped_column(String(100), nullable=False)
    account_type: Mapped[str] = mapped_column(String(20), nullable=False)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id"), nullable=False, index=True
    )
    repository_selection: Mapped[str] = mapped_column(String(20), nullable=False)
    permissions: Mapped[dict[str, Any]] = mapped_column(JSON_TYPE, nullable=False)
    events: Mapped[dict[str, Any]] = mapped_column(JSON_TYPE, nullable=False)
    suspended_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # True while the installation has every permission Revora needs to review.
    # When False, repos under this installation are gated (status "permission_required").
    permissions_ok: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    # GitHub App that owns this installation. NULL means "legacy / not yet probed".
    app_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True, index=True)
    # Authentication lifecycle state for sync/API token gating.
    lifecycle_status: Mapped[str] = mapped_column(
        String(32), default="active", server_default="active", nullable=False
    )
    last_auth_checked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_auth_success_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_auth_error_category: Mapped[str | None] = mapped_column(String(40), nullable=True)
    auth_failure_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    retry_after: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # Last sync pass state for this installation (powers the UI "last synchronized" line).
    last_sync_started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_sync_completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_sync_status: Mapped[str | None] = mapped_column(String(20), nullable=True)
    last_sync_error: Mapped[str | None] = mapped_column(String, nullable=True)
    last_sync_reason: Mapped[str | None] = mapped_column(String(20), nullable=True)

    # Relationships
    user: Mapped["User"] = relationship("User")
    repositories: Mapped[list["Repository"]] = relationship(
        "Repository", back_populates="installation"
    )


class Repository(Base):
    __tablename__ = "repositories"
    __table_args__ = (
        UniqueConstraint(
            "owner_id",
            "local_path_hash",
            name="uq_repositories_owner_local_path_hash",
        ),
    )

    # GitHub repositories carry a github_id. Local-filesystem and future Git
    # URL sources do not, so the identifier is nullable and ownership is
    # recorded directly on the row.
    github_id: Mapped[int | None] = mapped_column(
        BigInteger, unique=True, index=True, nullable=True
    )
    owner_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), index=True, nullable=True
    )
    source_kind: Mapped[str] = mapped_column(
        String(32), default="github", server_default="github", nullable=False
    )
    # Local filesystem sources never store the path in plaintext. The hash is
    # used only for owner-scoped duplicate detection.
    local_path_encrypted: Mapped[str | None] = mapped_column(Text, nullable=True)
    local_path_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    local_root_label: Mapped[str | None] = mapped_column(String(100), nullable=True)
    source_metadata: Mapped[dict[str, Any]] = mapped_column(
        JSON_TYPE, default=dict, server_default="{}", nullable=False
    )
    last_analyzed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    full_name: Mapped[str] = mapped_column(String(500), index=True, nullable=False)
    description: Mapped[str | None] = mapped_column(String, nullable=True)
    language: Mapped[str | None] = mapped_column(String(50), nullable=True)
    # GitHub reports this explicitly; a local checkout has no such answer, so the
    # column is nullable and NULL means "not verified" (never "public").
    is_private: Mapped[bool | None] = mapped_column(
        Boolean, nullable=True, default=None
    )
    # Single source of truth for visibility: public | private | internal | unknown.
    # GitHub rows are set from the API; local rows stay "unknown" until a GitHub
    # remote is verified and cached (visibility_fetched_at).
    visibility: Mapped[str] = mapped_column(
        String(16), default="unknown", server_default="unknown", nullable=False
    )
    visibility_fetched_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    installation_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("installations.id", ondelete="SET NULL"), index=True, nullable=True
    )
    org_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("organizations.id", ondelete="SET NULL"), index=True, nullable=True
    )
    reviews_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    settings: Mapped[dict[str, Any]] = mapped_column(
        JSON_TYPE, default=dict, server_default="{}"
    )
    last_synced_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # Set when the repository is removed from the GitHub App installation.
    # The row and all history (PRs, reviews, executions) are preserved.
    removed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # Mirrors GitHub's archived flag; archived repos are skipped for new reviews.
    is_archived: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    # Relationships
    installation: Mapped[Optional["Installation"]] = relationship(
        "Installation", back_populates="repositories"
    )
    pull_requests: Mapped[list["PullRequest"]] = relationship(
        "PullRequest", back_populates="repository", cascade="all, delete-orphan"
    )


class PullRequest(Base):
    __tablename__ = "pull_requests"

    repo_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("repositories.id", ondelete="CASCADE"), index=True, nullable=False
    )
    pr_number: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    author: Mapped[str] = mapped_column(String(100), nullable=False)
    head_sha: Mapped[str] = mapped_column(String(40), nullable=False)
    base_branch: Mapped[str] = mapped_column(String(255), nullable=False)
    head_branch: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="open", nullable=False)
    additions: Mapped[int] = mapped_column(Integer, default=0)
    deletions: Mapped[int] = mapped_column(Integer, default=0)
    changed_files: Mapped[int] = mapped_column(Integer, default=0)
    github_created_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    # Relationships
    repository: Mapped["Repository"] = relationship(
        "Repository", back_populates="pull_requests"
    )
