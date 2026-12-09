import logging

from app.core.constants import is_vendored_path
from app.indexing.models import RepositoryIndex
from app.retrieval.models import RetrievalConfig, RetrievalResult, RetrievedContext
from app.retrieval.module_resolver import (
    build_module_index,
    imported_targets,
    strip_prefix,
    transitive_neighbours,
)
from app.retrieval.retrievers.base_retriever import BaseRetriever
from app.retrieval.retrievers.file_reader import read_repo_file

logger = logging.getLogger(__name__)

#: Score for a first-party dependency of a seed file.
_DEPENDENCY_SCORE = 0.7
#: Backing off per hop keeps the first ring ahead of transitive ones.
_DEPTH_PENALTY = 0.1


class DependencyRetriever(BaseRetriever):
    """First-party dependency *closure* of the seed files.

    Where the import retriever reports what a file imports directly, this
    follows imports transitively, which is the dependency view a caller needs
    to know what a file pulls in. Third-party and standard-library names carry
    no first-party file, so they are recorded as names rather than read.
    """

    @property
    def name(self) -> str:
        return "dependency_retriever"

    async def retrieve(
        self,
        config: RetrievalConfig,
        result: RetrievalResult,
    ) -> list[RetrievedContext]:
        index: RepositoryIndex | None = getattr(result, "_index", None)
        repo_path = getattr(result, "_repo_path", ".")
        changed_files = [
            strip_prefix(str(path), "file")
            for path in (getattr(result, "_changed_file_paths", []) or [])
        ]

        if index is None or not changed_files:
            return []

        module_index = build_module_index(
            index.import_graph, getattr(index, "file_graph", None), repo_path
        )
        targets = imported_targets(module_index, index.import_graph)
        # The closure needs several hops, so the depth is deliberately larger
        # than the seed ring: a dependency of a dependency is still relevant.
        depth = max(1, int(config.max_depth)) + 1
        adjacency = {
            path: tuple(
                imported
                for target in imports
                if target.is_first_party
                for imported in target.files
                if imported != path
            )
            for path, imports in targets.items()
        }

        limit = max(0, int(config.max_related_files))
        neighbours = transitive_neighbours(
            changed_files, adjacency, max_depth=depth, limit=limit
        )

        external = sorted(
            {
                target.module
                for path in changed_files
                for target in targets.get(path, ())
                if target.kind in {"third_party", "standard_library"}
            }
        )

        contexts: list[RetrievedContext] = []
        for neighbour, hop in neighbours:
            content = read_repo_file(repo_path, neighbour, max_lines=200)
            if not content:
                continue
            contexts.append(
                RetrievedContext(
                    file_path=neighbour,
                    content=content,
                    relevance_score=max(0.2, _DEPENDENCY_SCORE - (hop * _DEPTH_PENALTY)),
                    source="dependency_graph",
                    metadata={
                        "graph_type": "dependency",
                        "dependency_depth": hop,
                        "vendored": is_vendored_path(neighbour),
                        "external_imports": external[:20],
                    },
                )
            )
        return contexts