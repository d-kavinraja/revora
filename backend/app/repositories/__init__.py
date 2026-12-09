"""Repository source adapters.

One review engine, multiple repository sources. Source adapters only resolve
a trusted workspace; review, indexing and retrieval stay in their existing
modules.
"""

from app.repositories.base import RepositorySource, Workspace
from app.repositories.factory import get_repository_source

__all__ = ["RepositorySource", "Workspace", "get_repository_source"]
