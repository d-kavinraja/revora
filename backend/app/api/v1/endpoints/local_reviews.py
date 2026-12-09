"""Local Review endpoints.

Thin HTTP adapters over services.local_review_service. Starting a local
review runs the SAME review engine as a GitHub pull request; these routes only
collect changes, create the review/execution rows and expose the snapshot.
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_current_user
from app.core.deps_flags import require_feature
from app.db.session import get_db
from app.models.user import User
from app.services.local_review_service import (
    LocalReviewError,
    local_review_service,
)

router = APIRouter()


class LocalReviewCreate(BaseModel):
    """Request body for starting a local review."""

    base_ref: str | None = Field(
        default=None,
        max_length=255,
        description="Base branch to compare against. Inferred when omitted.",
    )
    title: str | None = Field(default=None, max_length=255)


def _handle(exc: LocalReviewError) -> HTTPException:
    return HTTPException(
        status_code=exc.status_code,
        detail={"code": exc.code, "message": exc.message},
    )


@router.get(
    "/repositories/local/{repo_id}/changes",
    response_model=dict[str, Any],
)
async def preview_local_changes(
    repo_id: uuid.UUID,
    base_ref: str | None = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _: None = Depends(require_feature("reviews")),
):
    """Describe the local change set that a review would cover.

    Read-only: nothing is staged, committed or queued.
    """
    try:
        return await local_review_service.preview(
            db, current_user, repo_id, base_ref
        )
    except LocalReviewError as exc:
        raise _handle(exc) from exc


@router.get(
    "/repositories/local/{repo_id}/reviews",
    response_model=dict[str, Any],
)
async def list_local_reviews(
    repo_id: uuid.UUID,
    status: str | None = None,
    limit: int = 20,
    offset: int = 0,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _: None = Depends(require_feature("reviews")),
):
    """Repository-scoped review history, newest first.

    Reads the persisted ``Review``/``ReviewExecution``/snapshot rows that the
    Review Engine already writes. Nothing is created, mutated or queued, and
    the repository is resolved through ownership so another tenant's history
    is never reachable.
    """
    bounded_limit = max(1, min(int(limit), 100))
    bounded_offset = max(0, int(offset))
    try:
        return await local_review_service.history(
            db,
            current_user,
            repo_id,
            limit=bounded_limit,
            offset=bounded_offset,
            status=status,
        )
    except LocalReviewError as exc:
        raise _handle(exc) from exc


@router.post(
    "/repositories/local/{repo_id}/reviews",
    response_model=dict[str, Any],
    status_code=202,
)
async def start_local_review(
    repo_id: uuid.UUID,
    payload: LocalReviewCreate | None = None,
    request: Request = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _: None = Depends(require_feature("reviews")),
):
    """Collect local changes and run the existing Review Engine on them."""
    body = payload or LocalReviewCreate()
    try:
        return await local_review_service.start(
            db,
            current_user,
            repo_id,
            body.base_ref,
            ip_address=request.client.host if request and request.client else None,
            user_agent=request.headers.get("user-agent") if request else None,
        )
    except LocalReviewError as exc:
        raise _handle(exc) from exc


@router.get("/reviews/{review_id}/local-changes", response_model=dict[str, Any])
async def get_local_review_changes(
    review_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _: None = Depends(require_feature("reviews")),
):
    """Return the immutable change set that a local review execution ran on."""
    from app.api.v1.endpoints.reviews import _ensure_review_access

    access = await _ensure_review_access(db, review_id, current_user.id)
    review, _pr, _repo = access
    changes = await local_review_service.changes_for_review(db, review)
    if changes is None:
        raise HTTPException(status_code=404, detail="Not a local review")
    return changes
