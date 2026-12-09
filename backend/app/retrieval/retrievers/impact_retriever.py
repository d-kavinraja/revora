import logging

from app.core.constants import is_vendored_path
from app.indexing.models import RepositoryIndex
from app.retrieval.models import RetrievalConfig, RetrievalResult, RetrievedContext
from app.retrieval.module_resolver import (
    build_module_index,
    importing_files,
    strip_prefix,
    transitive_neighbours,
)
from app.retrieval.retrievers.base_retriever import BaseRetriever
from app.retrieval.retrievers.file_reader import read_repo_file

logger = logging.getLogger(__name__)

#: Score for a file that imports a seed directly (the blast radius).
_IMPACT_SCORE = 0.8
_DEPTH_PENALTY = 0.15


class ImpactRetriever(BaseRetriever):
    """Files that would be affected by a change to a seed file.

    The reverse view of the import graph: not "what does this file use" but
    "who uses this file". It used to walk ``import_graph`` backwards and keep
    only ``file:`` neighbours, which the graph never produces, so it reported
    nothing; the reverse relation is now derived from the same lexical
    resolution the import retriever uses, so both directions always agree.
    """

    @property
    def name(self) -> str:
        return "impact_retriever"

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
        adjacency = importing_files(module_index, index.import_graph)

        limit = max(0, int(config.max_related_files))
        dependents = transitive_neighbours(
            changed_files,
            adjacency,
            max_depth=max(1, int(config.max_depth)),
            limit=limit,
        )

        contexts: list[RetrievedContext] = []
        for dependent, hop in dependents:
            content = read_repo_file(repo_path, dependent, max_lines=100)
            if not content:
                continue
            contexts.append(
                RetrievedContext(
                    file_path=dependent,
                    content=content,
                    relevance_score=max(0.2, _IMPACT_SCORE - (hop * _DEPTH_PENALTY)),
                    source="impact",
                    metadata={
                        "impact_type": "dependent",
                        "impact_depth": hop,
                        "triggered_by": sorted(changed_files)[:20],
                        "vendored": is_vendored_path(dependent),
                    },
                )
            )

        logger.debug(
            "ImpactRetriever: %d dependents for %d seeds",
            len(contexts),
            len(changed_files),
        )
        return contexts