"""First-run setup endpoints (`/api/v1/setup/*`).

Deliberately *outside* the `/api/v1/admin` namespace: the admin namespace is
reserved for authenticated administrators, and every one of its routes is
asserted to require an admin session. Setup exists only while no administrator
by the same name is possible to reach.

Both endpoints are safe to expose publicly:

* ``GET  /setup/status``      — reveals only whether an administrator exists.
* ``POST /setup/initialize``  — works exactly once, ever. After the first
  administrator exists every call returns 409, and no administrator can be
  created, reset or overwritten here. A stale completion marker with no
  administrator account does not block recovery: the form stays available
  and the successful transaction repairs the marker.
"""

from fastapi import APIRouter, Depends, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps_admin import admin_session_cookie_kwargs
from app.db.session import get_db
from app.middleware.rate_limit import limiter
from app.schemas.setup import (
    AdminRecoveryResetRequest,
    AdminRecoveryResetResponse,
    SetupInitializeRequest,
    SetupInitializeResponse,
    SetupStatusResponse,
)
from app.services import admin_recovery
from app.services import setup as setup_service

router = APIRouter()


@router.get("/status", response_model=SetupStatusResponse)
async def setup_status(
    response: Response,
    db: AsyncSession = Depends(get_db),
):
    result = await setup_service.get_setup_status(db)
    # Setup state is per-database, never cacheable by a browser or proxy.
    response.headers["Cache-Control"] = "no-store"
    return SetupStatusResponse(
        state=result.state,  # type: ignore[arg-type]
        setup_required=result.setup_required,
        detail=result.detail,
    )


@router.post(
    "/initialize",
    response_model=SetupInitializeResponse,
    status_code=status.HTTP_201_CREATED,
)
@limiter.limit("5/minute")
async def setup_initialize(
    request: Request,
    response: Response,
    payload: SetupInitializeRequest,
    db: AsyncSession = Depends(get_db),
):
    """Create the first administrator and sign them in.

    Mirrors ``POST /admin/auth/login``: the opaque session token is delivered
    only as an HttpOnly cookie, never in the body or the URL.
    """
    try:
        created = await setup_service.create_first_admin(
            db,
            username=payload.username,
            password=payload.password,
            confirmation=payload.confirmation,
            ip_address=request.client.host if request.client else None,
            user_agent=request.headers.get("user-agent"),
        )
    except setup_service.SetupError as exc:
        from fastapi import HTTPException

        raise HTTPException(status_code=exc.status_code, detail=exc.message) from None

    response.set_cookie(value=created.raw_token, **admin_session_cookie_kwargs())
    response.headers["Cache-Control"] = "no-store"
    return SetupInitializeResponse(
        username=created.username,
        expires_at=created.expires_at,
    )


@router.post(
    "/recover",
    response_model=AdminRecoveryResetResponse,
)
@limiter.limit("5/minute")
async def setup_recover(
    request: Request,
    response: Response,
    payload: AdminRecoveryResetRequest,
    db: AsyncSession = Depends(get_db),
):
    """Reset an administrator password with a CLI-issued recovery code.

    Public by necessity (the operator has forgotten the password), but safe:
    the code is short-lived, single-use, hashed at rest, and only ever minted
    by the local terminal CLI against the same database. A successful reset
    revokes every existing admin session; no session cookie is issued here —
    the operator then signs in normally.
    """
    try:
        username = await admin_recovery.reset_password_with_token(
            db,
            token=payload.token,
            new_password=payload.password,
            confirmation=payload.confirmation,
        )
    except (admin_recovery.RecoveryError, setup_service.SetupValidationError) as exc:
        from fastapi import HTTPException

        await db.rollback()
        raise HTTPException(
            status_code=exc.status_code, detail=exc.message  # type: ignore[attr-defined]
        ) from None
    response.headers["Cache-Control"] = "no-store"
    return AdminRecoveryResetResponse(username=username)
