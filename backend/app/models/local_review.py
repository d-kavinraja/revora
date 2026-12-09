"""Immutable change-set snapshot for a Local Review execution.

One row per Local Review execution. The snapshot is the exact change set the
pipeline reviews: if the developer edits, stages or commits files while a
review is running, that execution keeps reviewing what it collected. A rerun
always collects a fresh snapshot and creates a new ReviewExecution.

The snapshot also carries the captured working-tree content of every changed
file, which is what lets an execution materialize an isolated analysis
workspace (app.services.local_review_workspace) instead of reading a checkout
that may have moved on.

Both the diff and the captured file contents are repository-controlled text
that can contain credentials, so they are encrypted at rest with the
application's existing Fernet service. ``diff_digest`` is always the SHA-256
of the *plaintext* diff, so integrity can be re-verified after decryption.

The absolute host filesystem path is deliberately NOT stored here.
"""

import hashlib
import json
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import JSON_TYPE, Base

#: Prefix marking a Fernet-encrypted snapshot payload. Rows written before
#: encryption-at-rest existed hold plaintext and are read back unchanged, so
#: historical snapshots stay reproducible without a data migration.
ENCRYPTED_PREFIX = "fernet:v1:"


def encrypt_snapshot_text(plain_text: str) -> str:
    """Encrypt snapshot text (diff / captured file content) at rest.

    Reuses the application's existing Fernet service — the same mechanism
    that protects API keys and encrypted local repository paths. The key
    never touches the database.
    """
    if not plain_text:
        return plain_text
    from app.core.security import encryption_service

    return ENCRYPTED_PREFIX + encryption_service.encrypt(plain_text)


def decrypt_snapshot_text(stored: str) -> str:
    """Inverse of :func:`encrypt_snapshot_text`; legacy plaintext passes through."""
    if not stored or not stored.startswith(ENCRYPTED_PREFIX):
        return stored or ""
    from app.core.security import encryption_service

    return encryption_service.decrypt(stored[len(ENCRYPTED_PREFIX) :])


def encrypt_json_payload(payload: dict[str, Any]) -> str:
    """Encrypt a JSON payload (captured file contents) for storage at rest."""
    return encrypt_snapshot_text(
        json.dumps(payload, ensure_ascii=False, sort_keys=True)
    )


def decrypt_json_payload(stored: str | None) -> dict[str, Any]:
    """Inverse of :func:`encrypt_json_payload`; tolerant of empty/legacy rows."""
    if not stored:
        return {}
    raw = decrypt_snapshot_text(stored)
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except ValueError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


class LocalReviewSnapshot(Base):
    __tablename__ = "local_review_snapshots"

    review_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("reviews.id", ondelete="CASCADE"), nullable=False, index=True
    )
    execution_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("review_executions.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
        index=True,
    )
    repository_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("repositories.id", ondelete="CASCADE"), nullable=False, index=True
    )

    #: Branch comparison the developer asked for.
    base_ref: Mapped[str] = mapped_column(String(255), nullable=False)
    head_ref: Mapped[str] = mapped_column(String(255), nullable=False)
    base_sha: Mapped[str] = mapped_column(String(64), nullable=False)
    head_sha: Mapped[str] = mapped_column(String(64), nullable=False)
    merge_base_sha: Mapped[str | None] = mapped_column(String(64), nullable=True)
    detached: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    #: Normalized unified diff (bounded by the collector's byte cap), encrypted
    #: at rest with the application's existing Fernet service.
    diff_text: Mapped[str] = mapped_column(Text, nullable=False)
    #: SHA-256 of the PLAINTEXT diff; re-verifiable after decryption.
    diff_digest: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    diff_bytes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    #: Encrypted JSON map of changed path -> captured working-tree content.
    file_contents_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: path -> reason its content was not captured (binary, too large, ...).
    content_omitted: Mapped[dict[str, Any]] = mapped_column(
        JSON_TYPE, nullable=False, default=dict
    )

    #: Changed-file metadata and per-source counts.
    files: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON_TYPE, nullable=False, default=list
    )
    by_source: Mapped[dict[str, Any]] = mapped_column(
        JSON_TYPE, nullable=False, default=dict
    )
    additions: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    deletions: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    changed_files: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    #: Explicit truncation disclosure. A partial diff is never described as
    #: the complete working tree.
    truncated: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    truncation: Mapped[list[str]] = mapped_column(
        JSON_TYPE, nullable=False, default=list
    )

    collected_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )

    @property
    def plaintext_diff(self) -> str:
        """The diff the pipeline reviews (decrypts encrypted rows)."""
        return decrypt_snapshot_text(self.diff_text)

    @property
    def file_contents(self) -> dict[str, Any]:
        """Captured working-tree content per changed path (decrypted)."""
        return decrypt_json_payload(self.file_contents_text)

    def verify_digest(self) -> bool:
        """True when the decrypted diff still matches its stored digest."""
        return (
            hashlib.sha256(self.plaintext_diff.encode("utf-8")).hexdigest()
            == self.diff_digest
        )
