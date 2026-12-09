"""Repository source contract.

A source adapter resolves an owned repository row into a read-only workspace.
It never executes repository code, never mutates the source and never stores
plaintext credentials. The existing review pipeline continues to own analysis.
"""

from __future__ import annotations

from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol, runtime_checkable


@dataclass(frozen=True)
class Workspace:
    """A resolved repository workspace. `path` is never persisted in plaintext."""

    path: Path
    source_kind: str
    display_name: str
    read_only: bool = True
    metadata: dict[str, Any] = field(default_factory=dict)


@runtime_checkable
class RepositorySource(Protocol):
    """Minimal contract shared by every repository source."""

    kind: str

    def workspace(self, repository: Any) -> AbstractAsyncContextManager[Workspace]:
        """Yield a read-only workspace for an owned repository row."""
        ...

    async def validate(self, repository: Any) -> dict[str, Any]:
        """Return source-specific validation metadata without side effects."""
        ...
