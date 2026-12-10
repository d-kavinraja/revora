"""Verified visibility for local repository checkouts.

``Repository.visibility`` is the single source of truth
(``public`` | ``private`` | ``internal`` | ``unknown``). GitHub repositories
get it from the GitHub API during sync. A local checkout has no such answer:
it stays ``unknown`` until a supported GitHub remote is verified, and then the
verified value is *cached on the row* with ``visibility_fetched_at``.

Caching rules (so the repository list never makes one GitHub call per card):

* The list endpoint reads only the persisted value.
* The single-repository git endpoint serves the cached identity and refreshes
  only when the cache is missing/older than :data:`VISIBILITY_TTL`, or when the
  caller explicitly asks for a refresh ("Refresh metadata").
* Requests are authenticated with an installation token when an eligible
  installation exists for the remote owner. That keeps the unauthenticated
  60 requests/hour budget out of the picture for normal use.

Nothing here invents a value: a failed lookup leaves the row ``unknown`` and
records ``visibility_error`` (a safe code, never a path or a token).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.github.auth import github_app_auth
from app.github.visibility import (
    VISIBILITY_VALUES,
    is_private_for_visibility,
)
from app.models.github import Installation, Repository
from app.models.user import User
from app.security.error_sanitizer import sanitize_error_message
from app.services.local_repo_git import fetch_github_identity, parse_github_remote

#: How long a verified visibility/identity stays authoritative before a refresh
#: is attempted again (a repository can be flipped public -> private at any time).
VISIBILITY_TTL = timedelta(hours=24)

#: How long an *unverified* result is trusted before retrying. A failed lookup
#: must not pin "unknown" for a whole day: the common reason for a failure is
#: transient (GitHub rate limit, network, a private remote now resolvable), and
#: the next successful read corrects the row. Long enough not to hammer the
#: anonymous GitHub budget on every card mount.
UNKNOWN_RETRY = timedelta(minutes=10)


def visibility_is_known(visibility: str | None) -> bool:
    return visibility in ("public", "private", "internal")


def visibility_error_code(detail: object = None) -> str:
    """A short, safe code for a failed visibility lookup.

    Never stores a raw exception or HTTP body: those routinely embed the
    request URL (with a token) or an absolute checkout path. The detail is
    sanitized, whitespace-collapsed and bounded before storage.
    """
    if not detail:
        return "github_identity_unavailable"
    cleaned = " ".join(sanitize_error_message(detail).split())[:120]
    return cleaned or "github_identity_unavailable"


def _is_cache_fresh(repo: Repository, now: datetime) -> bool:
    fetched_at = getattr(repo, "visibility_fetched_at", None)
    if fetched_at is None:
        return False
    if fetched_at.tzinfo is None:
        fetched_at = fetched_at.replace(tzinfo=UTC)
    age = now - fetched_at
    if not visibility_is_known(repo.visibility):
        # Unverified: retry soon instead of serving "unknown" for a day.
        return age < UNKNOWN_RETRY
    return age < VISIBILITY_TTL


async def _installation_token_for(
    db: AsyncSession, user: User, owner: str
) -> str | None:
    """Return an installation token for ``owner`` when the user has one.

    Only an installation the caller owns and whose account login matches the
    remote owner is eligible: using another account's installation would be an
    authority leak.
    """
    result = await db.execute(
        select(Installation).where(
            Installation.user_id == user.id,
            Installation.suspended_at.is_(None),
        )
    )
    installations = list(result.scalars().all())
    wanted = owner.strip().lower()
    for installation in installations:
        if (installation.account_login or "").strip().lower() != wanted:
            continue
        try:
            return await github_app_auth.get_installation_token(
                installation.installation_id
            )
        except Exception:
            return None
    return None


def cached_identity(repo: Repository) -> dict[str, Any] | None:
    """Return the persisted GitHub identity, if one was ever verified."""
    metadata = repo.source_metadata or {}
    identity = metadata.get("github_identity")
    return identity if isinstance(identity, dict) else None


def cached_avatar_url(repo: Repository) -> str | None:
    identity = cached_identity(repo) or {}
    avatar = identity.get("avatar_url")
    return avatar if isinstance(avatar, str) else None


async def _synced_row_identity(
    db: AsyncSession, user: User, owner: str, name: str
) -> dict[str, Any] | None:
    """Visibility from the same repository already synced from GitHub.

    The connected account is an authoritative source in its own right: when
    Revora-PR sync has already verified ``owner/name`` for this user, that
    row's visibility answers for the local checkout of the same remote even
    when a fresh identity lookup is unavailable (e.g. no installation token
    for a private repository). Nothing is inferred beyond the synced row.
    """

    result = await db.execute(
        select(Repository).where(
            Repository.owner_id == user.id,
            Repository.source_kind != "local_fs",
            Repository.removed_at.is_(None),
            func.lower(Repository.full_name) == f"{owner}/{name}".lower(),
        )
    )
    synced = result.scalars().first()
    if synced is None:
        return None

    visibility = synced.visibility if synced.visibility in VISIBILITY_VALUES else "unknown"
    if visibility == "unknown":
        if synced.is_private is True:
            visibility = "private"
        elif synced.is_private is False:
            visibility = "public"
        else:
            return None

    identity = ((synced.source_metadata or {}).get("github_identity") or {})
    avatar_url = identity.get("avatar_url") if isinstance(identity, dict) else None
    return {
        "owner": owner,
        "repo": name,
        "avatar_url": avatar_url if isinstance(avatar_url, str) else None,
        "visibility": visibility,
        "is_private": is_private_for_visibility(visibility),
    }


async def resolve_local_visibility(
    db: AsyncSession,
    user: User,
    repo: Repository,
    *,
    origin: str | None,
    refresh: bool = False,
) -> dict[str, Any] | None:
    """Return verified GitHub identity metadata for one local repository.

    Reads the cached identity unless ``refresh`` is set or the cache is stale.
    A successful lookup is persisted on the row (visibility, fetched_at, the
    identity block and the derived ``is_private``). A failed lookup never
    downgrades a previously verified value.
    """
    now = datetime.now(UTC)
    if not refresh and _is_cache_fresh(repo, now):
        return cached_identity(repo)

    parsed = parse_github_remote(origin) if origin else None
    if parsed is None:
        # No supported GitHub remote: there is nothing to verify, so record
        # the attempt once instead of rewriting the row on every retry.
        if not visibility_is_known(repo.visibility) and repo.visibility_fetched_at is None:
            await _persist(db, repo, visibility="unknown", identity=None, now=now)
        return cached_identity(repo)

    owner, name = parsed
    token = await _installation_token_for(db, user, owner)
    identity = await fetch_github_identity(owner, name, token=token)
    if identity is None or identity.get("visibility") not in (
        "public",
        "private",
        "internal",
    ):
        # No live verification (or it could not classify the repository):
        # fall back to what the connected account already synced.
        synced_identity = await _synced_row_identity(db, user, owner, name)
        if synced_identity is not None:
            await _persist(
                db, repo, visibility=synced_identity["visibility"], identity=synced_identity, now=now
            )
            return synced_identity
    if identity is None:
        metadata = dict(repo.source_metadata or {})
        metadata["visibility_error"] = visibility_error_code()
        repo.source_metadata = metadata
        # Keep a previously verified value; only stamp the attempt.
        repo.visibility_fetched_at = now
        db.add(repo)
        await db.commit()
        return cached_identity(repo)

    visibility = identity.get("visibility")
    if visibility not in VISIBILITY_VALUES:
        visibility = "unknown"
    await _persist(db, repo, visibility=visibility, identity=identity, now=now)
    return identity


async def _persist(
    db: AsyncSession,
    repo: Repository,
    *,
    visibility: str,
    identity: dict[str, Any] | None,
    now: datetime,
) -> None:
    metadata = dict(repo.source_metadata or {})
    metadata.pop("visibility_error", None)
    if identity is not None:
        metadata["github_identity"] = identity
    else:
        metadata.pop("github_identity", None)
    repo.source_metadata = metadata
    repo.visibility = visibility
    repo.visibility_fetched_at = now
    derived = is_private_for_visibility(visibility)
    if derived is not None:
        # GitHub was authoritative; keep the legacy boolean consistent.
        repo.is_private = derived
    db.add(repo)
    await db.commit()
    await db.refresh(repo)
