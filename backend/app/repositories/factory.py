"""Repository source selection.

GitHub keeps its existing App/OAuth clone path; the source contract is used
where a source is resolvable without a provider-specific clone. Selecting a
source never switches the review engine.
"""

from __future__ import annotations

from app.repositories.base import RepositorySource
from app.repositories.local import local_filesystem_source


class UnsupportedRepositorySource(ValueError):
    """No executable adapter exists for this source kind."""


def get_repository_source(source_kind: str | None) -> RepositorySource:
    kind = (source_kind or "github").strip().lower()
    if kind == "local_fs":
        return local_filesystem_source
    raise UnsupportedRepositorySource(
        f"Repository source '{kind}' is resolved by its provider workflow."
    )
