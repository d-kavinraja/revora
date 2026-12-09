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

#: Score for a file the seeds import directly, before the depth penalty.
_DIRECT_SCORE = 0.9
_DEPTH_PENALTY = 0.2


class ImportRetriever(BaseRetriever):
    """Files reached by following the seed files' own imports.

    The import graph records ``file -> module`` edges, so following them needs
    the module-to-file step this retriever used to assume away: it kept only
    neighbours whose id started with ``file:``, which no module node does, and
    therefore returned an empty list on every repository.
    """

    @property
    def name(self) -> str:
        return "import_retriever"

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

        max_nodes = max(0, int(config.max_related_files))
        neighbours = transitive_neighbours(
            changed_files,
            adjacency,
            max_depth=max(1, int(config.max_depth)),
            limit=max_nodes,
        )

        contexts: list[RetrievedContext] = []
        for neighbour, depth in neighbours:
            content = read_repo_file(repo_path, neighbour)
            if not content:
                continue
            contexts.append(
                RetrievedContext(
                    file_path=neighbour,
                    content=content,
                    relevance_score=max(0.1, _DIRECT_SCORE - (depth * _DEPTH_PENALTY)),
                    source="import_graph",
                    metadata={
                        "graph_depth": depth,
                        "graph_type": "import",
                        "vendored": is_vendored_path(neighbour),
                    },
                )
            )
            if len(contexts) >= max_nodes:
                break
        return contexts