"""Block the app while a PostgreSQL → JSON migration is outstanding.

When ``storage_state.json`` says this machine was on PostgreSQL and
``DATABASE_URL`` is now empty, booting onto empty JSON storage silently hides
every repository, review and analysis run the user owns. The coordinator flags
that as ``migration_required``; this middleware turns the flag into an honest
503 on data routes instead of an empty-looking app.

Exempt: the storage endpoints themselves (that is how the user recovers),
plus health/liveness/readiness and the OpenAPI docs.
"""

from __future__ import annotations

import json

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse

from app.storage import coordinator

#: Paths that must stay reachable while storage is blocked.
EXEMPT_PREFIXES = (
    "/api/v1/storage",
    "/health",
    "/livez",
    "/readyz",
    "/docs",
    "/redoc",
    "/openapi.json",
)


class StorageGateMiddleware(BaseHTTPMiddleware):
    """Answer 503 ``MIGRATION_REQUIRED`` for data routes until migration is done."""

    async def dispatch(self, request: Request, call_next):
        path = request.url.path

        if not coordinator.migration_required():
            return await call_next(request)

        if any(path == prefix or path.startswith(prefix + "/") for prefix in EXEMPT_PREFIXES):
            return await call_next(request)

        # Only the API is gated: the frontend pages must still load so they can
        # render the migration prompt.
        if not path.startswith("/api/"):
            return await call_next(request)

        mode = coordinator.current_mode()
        body = {
            "detail": mode.reason,
            "code": "MIGRATION_REQUIRED",
            "status": "migration_required",
            "previous_backend": mode.previous_backend,
            "postgres_hint": mode.hint,
        }
        return JSONResponse(status_code=503, content=json.loads(json.dumps(body)))
