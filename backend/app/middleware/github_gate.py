"""Refuse GitHub-backed routes for local-only (zero-sign-in) sessions.

The local workspace exists so a self-hosted install can analyse checkouts
without GitHub OAuth. That identity must never reach GitHub API paths — no
repository sync, no pull-request reviews, no App installations — because those
calls would either leak another account's data or fail deep inside a service.

``/api/v1/reviews`` is deliberately NOT in the blocked prefixes: the shared
review surface now also serves Local Reviews (``source="local"``), whose
records are owned through the local repository, not a GitHub installation.
Source-aware authorization lives at the endpoints instead
(``_ensure_review_access``): a local-scope session receives 404 for any
GitHub-backed review and can only reach its own local reviews. The truly
GitHub-only prefixes below stay blocked here, before routing.

Doing it here (one place, before routing) keeps the remaining guarantee
independent of each endpoint remembering to check, and costs one token decode
on the small set of GitHub paths.
"""

from __future__ import annotations

from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from app.core.auth import SESSION_COOKIE_NAME, decode_access_token
from app.services.local_workspace import LOCAL_SESSION_SCOPE

#: Paths that only a GitHub-authenticated session may use. ``/reviews`` is
#: excluded on purpose (see module docstring): endpoints enforce source-aware
#: access, so a local session can read its own local reviews but never a
#: GitHub-backed one.
GITHUB_ONLY_PREFIXES = (
    "/api/v1/webhooks",
    "/api/v1/github",
    "/api/v1/installations",
)

#: Everything else under ``/api/v1/repositories`` is AI configuration and local
#: workspace plumbing that a local session must be able to use (provider/model
#: catalogues, per-repository model mapping, local git + analysis). Only the
#: operations that talk to the GitHub API are refused.
REPOSITORIES_PREFIX = "/api/v1/repositories"
LOCAL_REPOSITORIES_PREFIX = "/api/v1/repositories/local"
GITHUB_REPOSITORY_SUFFIXES = (
    "/sync",
    "/github-stats",
)

#: Exact GitHub-only repository routes (no repository id involved).
GITHUB_REPOSITORY_EXACT = {
    "/api/v1/repositories/sync",
    "/api/v1/repositories/sync-all",
}

GITHUB_AUTH_REQUIRED = {
    "code": "GITHUB_AUTH_REQUIRED",
    "detail": "Sign in with GitHub to use cloud repository features.",
}


def is_github_only_path(path: str) -> bool:
    """True when `path` needs GitHub, not just a signed-in session.

    ``/repositories/*`` is mostly AI configuration (available models, per-repo
    model mapping) which the local workspace must reach. Only the GitHub sync
    and App-installation operations are refused.
    """
    if path.startswith(LOCAL_REPOSITORIES_PREFIX):
        # Folder browser, local git details, local analysis jobs and streams.
        return False
    if path.startswith(REPOSITORIES_PREFIX):
        if path.rstrip("/") in GITHUB_REPOSITORY_EXACT:
            return True
        return any(path.rstrip("/").endswith(suffix) for suffix in GITHUB_REPOSITORY_SUFFIXES)
    return any(path.startswith(prefix) for prefix in GITHUB_ONLY_PREFIXES)


def _session_token(request: Request) -> str | None:
    authorization = request.headers.get("authorization") or ""
    if authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()
        if token:
            return token
    return request.cookies.get(SESSION_COOKIE_NAME) or None


def is_local_scope(payload: dict) -> bool:
    return payload.get("scope") == LOCAL_SESSION_SCOPE


class GitHubSessionGuardMiddleware(BaseHTTPMiddleware):
    async def dispatch(
        self, request: Request, call_next: RequestResponseEndpoint
    ) -> Response:
        if not is_github_only_path(request.url.path):
            return await call_next(request)

        token = _session_token(request)
        if not token:
            # Unauthenticated requests keep their normal 401/403 path.
            return await call_next(request)
        try:
            payload = decode_access_token(token)
        except Exception:
            return await call_next(request)

        if not is_local_scope(payload):
            return await call_next(request)

        return JSONResponse(status_code=403, content=GITHUB_AUTH_REQUIRED)
