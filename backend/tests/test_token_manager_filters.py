"""Regression tests for ``TokenManager._apply_filters`` (revora#110).

A malformed ``api_key_id``/``repo_id`` must be rejected with HTTP 400 rather
than silently swallowed, which used to return the caller's unfiltered token
usage. Mirrors the fix already present in ``UsageTracker._apply_filters``.
"""

import uuid

import pytest
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

import app.models  # noqa: F401  (register tables)
from app.models.user import User
from app.services.token_manager import TokenManager


async def _user(db: AsyncSession, email: str) -> User:
    user = User(
        id=uuid.uuid4(),
        name="Token Filter User",
        email=email,
        role="user",
        is_verified=True,
    )
    db.add(user)
    await db.commit()
    await db.refresh(user)
    return user


@pytest.mark.parametrize(
    ("kwargs", "detail"),
    [
        ({"api_key_id": "not-a-uuid"}, "Invalid api_key_id"),
        ({"repo_id": "not-a-uuid"}, "Invalid repo_id"),
    ],
)
async def test_invalid_filter_is_rejected_not_silently_dropped(
    test_db: AsyncSession, kwargs: dict, detail: str
) -> None:
    email = f"token-filter-{detail.split()[-1].lower()}@example.com"
    user = await _user(test_db, email)

    with pytest.raises(HTTPException) as excinfo:
        await TokenManager().get_cost_breakdown(test_db, user.id, **kwargs)

    assert excinfo.value.status_code == 400
    assert excinfo.value.detail == detail


async def test_valid_uuid_filters_still_return_breakdown(test_db: AsyncSession) -> None:
    user = await _user(test_db, "token-filter-valid@example.com")

    breakdown = await TokenManager().get_cost_breakdown(
        test_db,
        user.id,
        api_key_id=str(uuid.uuid4()),
        repo_id=str(uuid.uuid4()),
        include_usage_counts=True,
    )

    assert breakdown["total_cost_usd"] == 0
    assert breakdown["request_count"] == 0
