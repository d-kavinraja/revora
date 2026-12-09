"""Local filesystem repository source.

Registration is owner-scoped and path encryption is never bypassed. The
workspace is read-only: adapters never write, delete or run repository code.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from app.core.security import encryption_service
from app.repositories.base import Workspace
from app.repositories.local_paths import (
    LocalRepositoryError,
    ResolvedLocalRepository,
    resolve_local_repository,
)


class LocalFilesystemSource:
    kind = "local_fs"

    def _resolve(self, repository: Any) -> ResolvedLocalRepository:
        encrypted = getattr(repository, "local_path_encrypted", None)
        if not encrypted:
            raise LocalRepositoryError("Local repository has no stored path.", code="local_path_missing")
        try:
            raw_path = encryption_service.decrypt(encrypted)
        except Exception as exc:
            raise LocalRepositoryError(
                "Stored local repository path could not be decrypted.",
                code="local_path_decryption_error",
            ) from exc
        return resolve_local_repository(raw_path)

    def resolve_path(self, repository: Any) -> str:
        """Return the resolved local path for a repository row.

        Read-only: the stored (encrypted) path is decrypted and re-validated
        against the operator-approved root. Raises LocalRepositoryError on
        any containment violation.
        """
        return str(self._resolve(repository).path)

    async def validate(self, repository: Any) -> dict[str, Any]:
        resolved = self._resolve(repository)
        return {
            "source_kind": self.kind,
            "display_name": resolved.display_name,
            "root_label": resolved.root_label,
            "is_git": resolved.is_git,
            "file_count": resolved.file_count,
            "total_bytes": resolved.total_bytes,
            "path_hash": resolved.path_hash,
        }

    @asynccontextmanager
    async def workspace(self, repository: Any) -> AsyncIterator[Workspace]:
        resolved = self._resolve(repository)
        yield Workspace(
            path=resolved.path,
            source_kind=self.kind,
            display_name=resolved.display_name,
            read_only=True,
            metadata={
                "root_label": resolved.root_label,
                "is_git": resolved.is_git,
                "file_count": resolved.file_count,
                "total_bytes": resolved.total_bytes,
            },
        )


local_filesystem_source = LocalFilesystemSource()
