"""Owner-scoped registration of local filesystem repositories.

Local sources are host capabilities. Cloud deployments reject them even if a
path happens to exist on the server. Paths are encrypted at rest and never
returned to clients; duplicate detection uses an owner-scoped hash.
"""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.security import encryption_service
from app.models.github import Repository
from app.models.user import User
from app.repositories.local_paths import (
    LocalRepositoryError,
    resolve_local_repository,
)


class LocalRepositoryService:
    async def register(
        self,
        db: AsyncSession,
        user: User,
        path: str,
        label: str | None = None,
    ) -> Repository:
        if settings.deployment_mode() == "cloud" or not settings.ALLOW_LOCAL_REPOSITORIES:
            raise LocalRepositoryError(
                "Local repositories are not available in this deployment.",
                code="local_repositories_disabled",
            )
        resolved = resolve_local_repository(path)
        existing_result = await db.execute(
            select(Repository).where(
                Repository.owner_id == user.id,
                Repository.local_path_hash == resolved.path_hash,
            )
        )
        existing = existing_result.scalars().first()
        if existing is not None and existing.removed_at is None:
            raise LocalRepositoryError(
                "This local repository is already registered.",
                code="local_repository_exists",
            )

        display_name = self._clean_label(label) or resolved.display_name
        if existing is not None:
            # Reconnecting a previously disconnected path restores the row so
            # its analysis and review traceability survive the round trip.
            existing.name = display_name
            existing.full_name = (
                f"local/{resolved.path_hash[:8]}-{display_name}"
            )
            existing.local_path_encrypted = encryption_service.encrypt(
                str(resolved.path)
            )
            existing.local_root_label = resolved.root_label
            existing.source_metadata = {
                "root_label": resolved.root_label,
                "is_git": resolved.is_git,
                "file_count": resolved.file_count,
                "total_bytes": resolved.total_bytes,
            }
            existing.removed_at = None
            existing.reviews_enabled = True
            await db.commit()
            await db.refresh(existing)
            return existing

        repository = Repository(
            owner_id=user.id,
            github_id=None,
            source_kind="local_fs",
            full_name=f"local/{resolved.path_hash[:8]}-{display_name}",
            name=display_name,
            description=None,
            # A local checkout has no verified visibility: never default it to
            # public or private. `visibility` is the source of truth and is
            # filled in once a GitHub remote has been verified.
            is_private=None,
            visibility="unknown",
            installation_id=None,
            org_id=None,
            reviews_enabled=True,
            local_path_encrypted=encryption_service.encrypt(str(resolved.path)),
            local_path_hash=resolved.path_hash,
            local_root_label=resolved.root_label,
            source_metadata={
                "root_label": resolved.root_label,
                "is_git": resolved.is_git,
                "file_count": resolved.file_count,
                "total_bytes": resolved.total_bytes,
            },
            settings={},
        )
        db.add(repository)
        await db.commit()
        await db.refresh(repository)
        return repository

    async def get_owned(
        self,
        db: AsyncSession,
        user: User,
        repository_id: uuid.UUID,
    ) -> Repository | None:
        result = await db.execute(
            select(Repository).where(
                Repository.id == repository_id,
                Repository.owner_id == user.id,
                Repository.source_kind == "local_fs",
            )
        )
        return result.scalars().first()

    def _clean_label(self, label: str | None) -> str | None:
        if label is None:
            return None
        cleaned = " ".join(label.strip().split())
        if not cleaned:
            return None
        if len(cleaned) > 100 or any(ord(ch) < 32 for ch in cleaned):
            raise LocalRepositoryError(
                "Local repository label is invalid.",
                code="invalid_local_label",
            )
        return cleaned.replace("/", "-").replace("\\", "-")


local_repository_service = LocalRepositoryService()
