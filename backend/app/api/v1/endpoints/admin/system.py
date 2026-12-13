"""Admin-triggered restart, delegated to the launcher that owns the process.

The backend never terminates itself. It writes a request file into the
launcher's control directory and answers ``202 Accepted``; the launcher stops
the services it started, starts them again, waits for the backend health check
and records the outcome. The UI polls the status endpoint, so "restarted"
is reported only after a healthy process exists.
"""

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps_admin import get_current_admin
from app.db.session import get_db
from app.models.admin import AdminUser
from app.schemas.admin_env import RestartAccepted, RestartRequest, RestartStatusRead
from app.services import runtime_control
from app.services.admin_audit import admin_audit

router = APIRouter()


def _status_payload() -> RestartStatusRead:
    manager = runtime_control.manager_status()
    pending = runtime_control.pending_restart()
    return RestartStatusRead(
        managed=manager is not None,
        available=manager is not None,
        reason=None
        if manager is not None
        else (
            "Revora was not started by a supported launcher, so it cannot restart "
            "itself. Stop the backend and start Revora again."
        ),
        pending_restart=pending,
        last_restart=runtime_control.last_restart_status(),
        in_progress=runtime_control.restart_in_progress(),
    )


@router.get("/system/restart", response_model=RestartStatusRead)
async def get_restart_status(
    _admin: AdminUser = Depends(get_current_admin),
) -> RestartStatusRead:
    return _status_payload()


@router.post(
    "/system/restart",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=RestartAccepted,
)
async def request_restart(
    payload: RestartRequest,
    db: AsyncSession = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> RestartAccepted:
    if not runtime_control.is_managed():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "Revora is not running under a supported launcher, so an in-app "
                "restart is not available. Stop the backend and start Revora again."
            ),
        )
    if runtime_control.restart_in_progress():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A restart is already in progress.",
        )

    request = runtime_control.request_restart(
        requested_by=admin.username, reason=payload.reason
    )
    await admin_audit(
        db,
        action="admin.restart_requested",
        entity_type="runtime",
        entity_id="revora",
        actor_id=admin.username,
        details={
            "request_id": request["request_id"],
            "reason": payload.reason,
            "source": "admin_portal",
        },
        commit=True,
    )
    return RestartAccepted(
        status="accepted",
        request_id=request["request_id"],
        requested_at=request["requested_at"],
    )
