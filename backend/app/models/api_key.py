# ruff: noqa: F821
import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import JSON_TYPE, Base


class ApiKey(Base):
    __tablename__ = "api_keys"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    provider: Mapped[str] = mapped_column(String(50), nullable=False)
    encrypted_key: Mapped[str] = mapped_column(Text, nullable=False)
    label: Mapped[str] = mapped_column(String(100), nullable=False)
    is_valid: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    # Admin control plane (schema migrated in adm1n_sch3ma; enforcement in
    # phase 4 — selection helpers exclude disabled credentials).
    is_enabled: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default="true", nullable=False
    )
    # OpenAI-compatible credentials carry the endpoint they belong to in the
    # same encrypted credential row: one owner, one endpoint, one key. This is
    # deliberately not a second credential store.
    endpoint_kind: Mapped[str] = mapped_column(
        String(32), default="provider", server_default="provider", nullable=False
    )
    base_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    model_hints: Mapped[list[str]] = mapped_column(
        JSON_TYPE, default=list, server_default="[]", nullable=False
    )
    last_used_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    # Relationships
    user: Mapped["User"] = relationship("User", back_populates="api_keys")
