"""Admin aggregate view of the repository review workspace.

Only policy/feedback aggregates are exposed. Repository content, local
filesystem paths, custom instructions and individual feedback notes stay
owner-scoped.
"""

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps_admin import get_current_admin
from app.db.session import get_db
from app.schemas.admin import AdminReviewWorkspaceRead
from app.services.admin_stats import review_workspace_summary

router = APIRouter()


@router.get("/review-workspace", response_model=AdminReviewWorkspaceRead)
async def get_review_workspace(
    db: AsyncSession = Depends(get_db),
    _admin: object = Depends(get_current_admin),
) -> AdminReviewWorkspaceRead:
    return AdminReviewWorkspaceRead(**(await review_workspace_summary(db)))
