"""Admin Portal environment configuration endpoints.

Every route requires the admin session cookie and is registered under
`/api/v1/admin`, so the blanket admin-authz test covers them. Secret values are
never returned; a save reports only key names, the new file revision and the
restart/rebuild the change actually needs.
"""

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps_admin import get_current_admin
from app.db.session import get_db
from app.models.admin import AdminUser
from app.schemas.admin_env import (
    EnvOverviewRead,
    EnvTemplateApplyRequest,
    EnvTemplateApplyResponse,
    EnvTemplatePreview,
    EnvUpdateRequest,
    EnvUpdateResponse,
)
from app.services import environment_config as env_service
from app.services.environment_config import (
    EnvironmentConfigError,
    EnvironmentRevisionConflict,
    EnvironmentUnavailable,
    EnvironmentUnsupportedVariable,
    EnvironmentValidationFailed,
)

router = APIRouter()


def _http_error(exc: EnvironmentConfigError) -> HTTPException:
    if isinstance(exc, EnvironmentValidationFailed):
        return HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={
                "detail": str(exc),
                "problems": exc.problems,
            },
        )
    if isinstance(exc, EnvironmentRevisionConflict):
        return HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=str(exc)
        )
    if isinstance(exc, EnvironmentUnavailable):
        return HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=str(exc)
        )
    if isinstance(exc, EnvironmentUnsupportedVariable):
        return HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        )
    return HTTPException(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        detail="The environment file could not be processed.",
    )


@router.get("/environment", response_model=EnvOverviewRead)
async def get_environment(
    _admin: AdminUser = Depends(get_current_admin),
) -> EnvOverviewRead:
    return EnvOverviewRead.model_validate(env_service.describe_environment())


@router.put("/environment/{target}", response_model=EnvUpdateResponse)
async def update_environment(
    target: str,
    payload: EnvUpdateRequest,
    db: AsyncSession = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> EnvUpdateResponse:
    try:
        result = await env_service.save_environment(
            target=target,
            changes=payload.changes,
            expected_revision=payload.expected_revision,
            db=db,
            admin_username=admin.username,
            actor_id=admin.username,
        )
    except EnvironmentConfigError as exc:
        raise _http_error(exc) from exc
    return EnvUpdateResponse.model_validate(result)


@router.get(
    "/environment/{target}/template-sync", response_model=EnvTemplatePreview
)
async def preview_template_sync(
    target: str,
    _admin: AdminUser = Depends(get_current_admin),
) -> EnvTemplatePreview:
    try:
        result = env_service.template_sync_preview(target)
    except EnvironmentConfigError as exc:
        raise _http_error(exc) from exc
    return EnvTemplatePreview.model_validate(result)


@router.post(
    "/environment/{target}/template-sync", response_model=EnvTemplateApplyResponse
)
async def apply_template_sync(
    target: str,
    payload: EnvTemplateApplyRequest,
    db: AsyncSession = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> EnvTemplateApplyResponse:
    try:
        result = await env_service.apply_template_sync(
            target=target,
            expected_revision=payload.expected_revision,
            db=db,
            admin_username=admin.username,
            actor_id=admin.username,
        )
    except EnvironmentConfigError as exc:
        raise _http_error(exc) from exc
    return EnvTemplateApplyResponse.model_validate(result)
