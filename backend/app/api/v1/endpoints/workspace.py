"""Local workspace telemetry endpoints.

Usage and Analytics in Local Workspace mode are computed from what actually
ran on this machine (``analysis_runs/*.json`` and ``usage_events.json``), so
they need neither an external database nor a GitHub account to be meaningful.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.api_key import ApiKey
from app.core.deps import get_current_user
from app.db.session import get_db
from app.models.provider import ProviderRegistry
from app.models.user import User
from app.services.local_telemetry import analytics_payload, snapshot_config, usage_payload
from app.services.local_workspace import is_local_workspace_user
from app.storage.local_workspace_store import store

router = APIRouter()


def _require_local_workspace(current_user: User) -> None:
    if not is_local_workspace_user(current_user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                "Local workspace telemetry is only available in Local Workspace mode."
            ),
        )


def _parse_bound(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def _range(
    start: str | None, end: str | None, default_days: int = 30
) -> tuple[datetime | None, datetime | None]:
    until = _parse_bound(end)
    since = _parse_bound(start)
    if since is None and until is None:
        until = datetime.now(UTC)
        since = until - timedelta(days=default_days)
    return since, until


@router.get("/local/usage")
async def local_usage(
    start: str | None = Query(default=None),
    end: str | None = Query(default=None),
    current_user: User = Depends(get_current_user),
) -> dict:
    """Aggregated local usage (runs, tokens, providers, recent events)."""
    _require_local_workspace(current_user)
    since, until = _range(start, end)
    events = store.list_usage_events(since=since, until=until)
    runs = store.list_analysis_runs(since=since, until=until)
    payload = usage_payload(events=events, runs=runs)
    payload["window"] = {
        "start": since.isoformat() if since else None,
        "end": until.isoformat() if until else None,
    }
    payload["storage"] = {
        "root": str(store.root),
        "repositories": len(store.list_repositories()),
    }
    return payload


@router.get("/local/analytics")
async def local_analytics(
    start: str | None = Query(default=None),
    end: str | None = Query(default=None),
    current_user: User = Depends(get_current_user),
) -> dict:
    """Repository intelligence trends, capability completion and model mix."""
    _require_local_workspace(current_user)
    since, until = _range(start, end)
    runs = store.list_analysis_runs(since=since, until=until)
    payload = analytics_payload(runs=runs)
    payload["window"] = {
        "start": since.isoformat() if since else None,
        "end": until.isoformat() if until else None,
    }
    return payload


@router.get("/local/config")
async def local_config_snapshot(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Mirror the live AI configuration into the local store (keys masked).

    Providers and API keys are owned by the relational models (embedded SQLite
    on a local-first install). This endpoint writes the human-readable,
    secret-free snapshot the workspace keeps next to its run data.
    """
    _require_local_workspace(current_user)

    # The provider registry is global; API keys are per user.
    providers = (await db.execute(select(ProviderRegistry))).scalars().all()
    keys = (
        await db.execute(select(ApiKey).where(ApiKey.user_id == current_user.id))
    ).scalars().all()

    provider_rows = [
        {
            "slug": getattr(provider, "slug", None),
            "name": getattr(provider, "display_name", None),
            "base_url": getattr(provider, "base_url_template", None),
            "enabled": bool(getattr(provider, "is_enabled", True)),
        }
        for provider in providers
    ]
    key_rows = [
        {
            "id": str(key.id),
            "provider": getattr(key, "provider", None),
            "label": getattr(key, "label", None),
            # Never the secret: only the provider and label identify a key here.
            "is_valid": bool(getattr(key, "is_valid", False)),
        }
        for key in keys
    ]
    snapshot_config(provider_rows, key_rows, len(store.list_repositories()))
    return {
        "source": "local_workspace",
        "providers": provider_rows,
        "api_keys": key_rows,
        "storage_root": str(store.root),
        "updated_at": store.read_ai_config().get("updated_at"),
    }
