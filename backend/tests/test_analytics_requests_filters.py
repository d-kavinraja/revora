"""https://github.com/d-kavinraja/revora/issues/101

``UsageTracker._apply_filters`` has the same bug as ``TokenManager._apply_filters``
(covered separately in ``test_usage_summary_baseline.py``): a malformed
``api_key_id``/``repo_id`` was swallowed and the filter silently dropped,
so ``GET /api/v1/analytics/requests`` and friends returned the caller's
entire unfiltered request log instead of a 4xx.

Fixtures are disposable (in-memory SQLite via ``test_db``).
"""

import uuid

import pytest
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

import app.models  # noqa: F401  (register tables)
from app.api.v1.endpoints.analytics import list_requests
from app.models.user import User


async def _user(db: AsyncSession, email: str) -> User:
    user = User(
        id=uuid.uuid4(),
        name="Requests Filter User",
        email=email,
        role="user",
        is_verified=True,
    )
    db.add(user)
    await db.commit()
    await db.refresh(user)
    return user


async def test_invalid_api_key_id_filter_is_rejected_not_silently_dropped(test_db):
    user = await _user(test_db, "requests-invalid-filter@example.com")

    with pytest.raises(HTTPException) as excinfo:
        await list_requests(
            limit=50, offset=0, api_key_id="not-a-uuid", db=test_db, current_user=user
        )
    assert excinfo.value.status_code == 400


async def test_invalid_repo_id_filter_is_rejected_not_silently_dropped(test_db):
    user = await _user(test_db, "requests-invalid-repo-filter@example.com")

    with pytest.raises(HTTPException) as excinfo:
        await list_requests(
            limit=50, offset=0, repo_id="not-a-uuid", db=test_db, current_user=user
        )
    assert excinfo.value.status_code == 400
