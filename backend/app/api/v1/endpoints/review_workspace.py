"""Interactive review workspace, policy and repository-intelligence APIs."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.endpoints.repositories import _get_owned_repository
from app.api.v1.endpoints.reviews import _ensure_review_access
from app.core.deps import get_current_user
from app.core.deps_flags import require_feature
from app.db.session import get_db
from app.models.github import PullRequest, Repository
from app.models.review import Review
from app.models.user import User
from app.schemas.workspace import (
    FindingFeedbackCreate,
    FindingFeedbackRead,
    ReviewFindingRead,
    ReviewPolicyCatalog,
    ReviewPolicyRead,
    ReviewPolicyUpdate,
)
from app.security.error_sanitizer import sanitize_error_message
from app.services import review_policy_service, review_workspace_service

router = APIRouter()


async def _owned_repository(
    db: AsyncSession, repository_id: str, user: User
) -> Repository:
    try:
        rid = uuid.UUID(repository_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid repository ID")
    repo = await _get_owned_repository(db, user, rid)
    if not repo:
        raise HTTPException(status_code=404, detail="Repository not found")
    return repo


async def _owned_review(
    db: AsyncSession, review_id: str, user: User
) -> tuple[Review, PullRequest | None, Repository]:
    """Authorize and return (review, pull_request, repository).

    Local reviews have no pull request; the repository is resolved directly so
    findings, feedback, story and test-intelligence keep working unchanged.
    """
    try:
        rid = uuid.UUID(review_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid review ID")
    review, pr, repo = await _ensure_review_access(db, rid, user.id)
    return review, pr, repo


@router.get("/repositories/review-policy/catalog", response_model=ReviewPolicyCatalog)
async def get_review_policy_catalog(
    current_user: User = Depends(get_current_user),
    _: None = Depends(require_feature("reviews")),
):
    """Return built-in personas, agents, skills and finding categories."""
    return review_policy_service.catalog()


@router.get(
    "/repositories/{repository_id}/review-policy",
    response_model=ReviewPolicyRead,
)
async def get_repository_review_policy(
    repository_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _: None = Depends(require_feature("reviews")),
):
    repo = await _owned_repository(db, repository_id, current_user)
    policy = await review_policy_service.get_policy(db, repo.id)
    if not policy:
        return review_policy_service.default_policy_dict(repo.id)
    return review_policy_service.policy_dict(policy)


@router.put(
    "/repositories/{repository_id}/review-policy",
    response_model=ReviewPolicyRead,
)
async def put_repository_review_policy(
    repository_id: str,
    payload: ReviewPolicyUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _: None = Depends(require_feature("reviews")),
):
    repo = await _owned_repository(db, repository_id, current_user)
    try:
        policy = await review_policy_service.upsert_policy(
            db, repo.id, payload.model_dump(), current_user.id
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Failed to save review policy: {sanitize_error_message(exc)}",
        )
    return review_policy_service.policy_dict(policy)


@router.get(
    "/reviews/{review_id}/findings",
    response_model=list[ReviewFindingRead],
)
async def get_review_findings(
    review_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _: None = Depends(require_feature("reviews")),
):
    review, _pr, _repo = await _owned_review(db, review_id, current_user)
    return await review_workspace_service.list_findings(db, review.id)


@router.post(
    "/reviews/{review_id}/findings/{finding_id}/feedback",
    response_model=FindingFeedbackRead,
    status_code=status.HTTP_201_CREATED,
)
async def submit_finding_feedback(
    review_id: str,
    finding_id: str,
    payload: FindingFeedbackCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _: None = Depends(require_feature("reviews")),
):
    review, _pr, _repo = await _owned_review(db, review_id, current_user)
    try:
        return await review_workspace_service.upsert_feedback(
            db, review.id, finding_id, current_user, payload.verdict, payload.note
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Failed to save finding feedback: {sanitize_error_message(exc)}",
        )


@router.delete(
    "/reviews/{review_id}/findings/{finding_id}/feedback",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def clear_finding_feedback(
    review_id: str,
    finding_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _: None = Depends(require_feature("reviews")),
):
    review, _pr, _repo = await _owned_review(db, review_id, current_user)
    await review_workspace_service.delete_feedback(
        db, review.id, finding_id, current_user
    )


@router.get("/reviews/{review_id}/story", response_model=dict[str, Any])
async def get_review_story(
    review_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _: None = Depends(require_feature("reviews")),
):
    review, pr, repo = await _owned_review(db, review_id, current_user)
    return await review_workspace_service.build_story(db, review.id, pr, repo)


@router.get(
    "/reviews/{review_id}/test-intelligence", response_model=dict[str, Any]
)
async def get_review_test_intelligence(
    review_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _: None = Depends(require_feature("reviews")),
):
    review, pr, repo = await _owned_review(db, review_id, current_user)
    return await review_workspace_service.build_test_intelligence(
        db, review.id, pr, repo
    )
