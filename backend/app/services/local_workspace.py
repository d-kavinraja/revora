"""Zero-sign-in local workspace identity.

A self-hosted install that only ever looks at checkouts on its own disk should
not require a GitHub OAuth App. When ``LOCAL_NO_AUTH_MODE`` and
``ALLOW_LOCAL_REPOSITORIES`` are both on, ``POST /auth/local-session`` mints a
session for one deterministic local user instead.

The workspace is deliberately *one* identity per install (not a guest account
per visitor): repository rows, analysis history and provider keys belong to the
machine, and a stable id keeps that state attached across restarts.

Sessions minted here carry the ``local`` token scope, which
:mod:`app.middleware.github_gate` uses to refuse GitHub-only routes.
"""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.user import User

#: Fixed UUID5 of the well-known name, so the id is stable across installs
#: without storing an extra column. Exposed as ``id`` on the API.
LOCAL_WORKSPACE_NAMESPACE = uuid.UUID("6f1c2f8e-5b2a-4f57-9a71-0d4d8f2a9c31")
LOCAL_WORKSPACE_NAME = "local-developer"
LOCAL_WORKSPACE_ID = uuid.uuid5(LOCAL_WORKSPACE_NAMESPACE, LOCAL_WORKSPACE_NAME)
# RFC 2606 documentation domain: the address must satisfy EmailStr on the
# public user schema, but nothing is ever delivered to it.
LOCAL_WORKSPACE_EMAIL = "local-developer@example.com"
LOCAL_WORKSPACE_DISPLAY_NAME = "Local Developer"
LOCAL_WORKSPACE_USERNAME = "local"

#: Token scope claim value for a local-only session.
LOCAL_SESSION_SCOPE = "local"


def local_workspace_enabled() -> bool:
    """True only where a local workspace is both allowed and safe to offer."""
    if settings.deployment_mode() == "cloud":
        # Cloud installs always authenticate: a shared machine identity there
        # would hand every visitor the same repositories.
        return False
    return bool(settings.ALLOW_LOCAL_REPOSITORIES and settings.LOCAL_NO_AUTH_MODE)


def is_local_workspace_user(user: User | None) -> bool:
    return user is not None and user.id == LOCAL_WORKSPACE_ID


async def ensure_local_workspace_user(db: AsyncSession) -> User:
    """Return the local workspace user, creating it on first use."""
    existing = (
        await db.execute(select(User).where(User.id == LOCAL_WORKSPACE_ID))
    ).scalars().first()
    if existing is not None:
        return existing

    user = User(
        id=LOCAL_WORKSPACE_ID,
        name=LOCAL_WORKSPACE_DISPLAY_NAME,
        email=LOCAL_WORKSPACE_EMAIL,
        # No password and no GitHub identity: this account can only be entered
        # through the local-session endpoint.
        password_hash=None,
        github_id=None,
        github_username=LOCAL_WORKSPACE_USERNAME,
        avatar_url=None,
        role="user",
        is_verified=True,
        settings={"local_workspace": True},
        onboarding_completed=True,
    )
    db.add(user)
    await db.commit()
    await db.refresh(user)
    return user
