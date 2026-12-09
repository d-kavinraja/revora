"""PostgreSQL home for the artefacts that live in the local workspace.

Analysis runs and usage events are written to ``~/.revora/local-workspace`` in
*every* mode, because they describe work that actually ran on this machine:
``local_telemetry.py`` appends to ``usage_events.json`` and one
``analysis_runs/<id>.json`` document per run, whether or not a database is
configured.

Those two shapes had no relational home, which is what made a JSON → PostgreSQL
upgrade lossy. These tables give them one, with the identifiers preserved:

* the local document's id becomes the row id (a UUID), so the upgrade is an
  upsert and re-running it can never duplicate a run;
* the original document is kept verbatim in ``payload`` so a later downgrade
  exports back exactly what was written, including fields added later.

They deliberately carry **no foreign keys**: an analysis run must stay readable
after its checkout is disconnected or its owner is removed, otherwise a JSON →
PostgreSQL upgrade could silently drop history.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, Index, String
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import JSON_TYPE, Base


class LocalAnalysisRun(Base):
    """One mirrored ``analysis_runs/<id>.json`` document."""

    __tablename__ = "local_analysis_runs"
    __table_args__ = (
        Index("ix_local_analysis_runs_repository", "repository_id", "started_at"),
        Index("ix_local_analysis_runs_owner", "owner_id", "started_at"),
    )

    repository_id: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), nullable=True
    )
    owner_id: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), nullable=True
    )
    started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    finished_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    status: Mapped[str] = mapped_column(
        String(32), default="unknown", server_default="unknown", nullable=False
    )
    payload: Mapped[dict[str, Any]] = mapped_column(
        JSON_TYPE, default=dict, server_default="{}", nullable=False
    )


class LocalUsageEvent(Base):
    """One mirrored ``usage_events.json`` entry.

    The id is derived deterministically from the event content
    (:func:`app.storage.json_pg_migrate.usage_event_id`), so importing the same
    file twice updates rows instead of doubling them.
    """

    __tablename__ = "local_usage_events"
    __table_args__ = (
        Index("ix_local_usage_events_occurred_at", "occurred_at"),
        Index("ix_local_usage_events_repository", "repository_id", "occurred_at"),
    )

    occurred_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    kind: Mapped[str] = mapped_column(
        String(48), default="usage", server_default="usage", nullable=False
    )
    repository_id: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), nullable=True
    )
    payload: Mapped[dict[str, Any]] = mapped_column(
        JSON_TYPE, default=dict, server_default="{}", nullable=False
    )
