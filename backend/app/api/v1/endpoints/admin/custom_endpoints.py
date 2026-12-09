"""Admin visibility into user-owned OpenAI-compatible endpoints.

Read-only metadata only: labels, owner email, safe origin, model hints and
health/last-used timestamps. Credential material, full URLs and repository
paths are never selected or returned.
"""

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps_admin import get_current_admin
from app.db.session import get_db
from app.schemas.admin import AdminCustomEndpointList
from app.services.admin_stats import list_custom_endpoints

router = APIRouter()


@router.get("/custom-endpoints", response_model=AdminCustomEndpointList)
async def get_custom_endpoints(
    q: str | None = Query(default=None, max_length=200),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=1_000_000),
    db: AsyncSession = Depends(get_db),
    _admin: object = Depends(get_current_admin),
) -> AdminCustomEndpointList:
    data = await list_custom_endpoints(
        db, q=q, limit=limit, offset=offset
    )
    return AdminCustomEndpointList(**data)
