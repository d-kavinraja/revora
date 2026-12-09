import logging
from pathlib import PurePosixPath

from app.core.constants import is_vendored_path
from app.indexing.models import RepositoryIndex
from app.retrieval.models import RetrievalConfig, RetrievalResult, RetrievedContext
from app.retrieval.module_resolver import strip_prefix
from app.retrieval.retrievers.base_retriever import BaseRetriever
from app.retrieval.retrievers.file_reader import read_repo_file, safe_relative

logger = logging.getLogger(__name__)

#: Siblings reported per parent module, bounded so one deep package cannot
#: flood the result: ``contains`` edges make every file in a package a sibling
#: of every other, which is 36150 relationships in this repository alone.
_SIBLINGS_PER_MODULE = 5
_MODULE_SCORE = 0.6


class ModuleRetriever(BaseRetriever):
    """Other files that live in the same module directory as a seed.

    A ``contains`` edge runs ``module -> file``, so the previous implementation
    looked for a module that *contained* the changed file and then returned its
    siblings - which in a flat layout is the entire package, and in a nested
    one is the parent directory's files. The relation is real but weak, so it
    is reported last, bounded per module, and never repeated.
    """

    @property
    def name(self) -> str:
        return "module_retriever"

    async def retrieve(
        self,
        config: RetrievalConfig,
        result: RetrievalResult,
    ) -> list[RetrievedContext]:
        index: RepositoryIndex | None = getattr(result, "_index", None)
        repo_path = getattr(result, "_repo_path", ".")
        changed_files = [
            safe_relative(str(path))
            for path in (getattr(result, "_changed_file_paths", []) or [])
        ]

        if index is None or not changed_files:
            return []

        module_graph = getattr(index, "module_graph", None)
        if module_graph is None:
            return []

        # module id -> ordered files it contains.
        members: dict[str, list[str]] = {}
        for edge in list(getattr(module_graph, "edges", []) or []):
            if getattr(edge, "type", None) != "contains":
                continue
            member = safe_relative(strip_prefix(str(edge.target), "file"))
            if member:
                members.setdefault(str(edge.source), []).append(member)
        for files in members.values():
            files.sort()

        parent_of: dict[str, str] = {}
        for module_id, files in members.items():
            for member in files:
                parent_of.setdefault(member, module_id)

        seed_set = set(changed_files)
        limit = max(0, int(config.max_related_files))
        contexts: list[RetrievedContext] = []
        seen: set[str] = set()

        for seed in sorted(seed_set):
            module_id = parent_of.get(seed)
            if not module_id:
                continue
            sibling_dir = str(PurePosixPath(seed).parent)
            siblings = [
                member
                for member in members.get(module_id, ())
                if member not in seed_set and member not in seen
            ][:_SIBLINGS_PER_MODULE]
            for sibling in siblings:
                if len(contexts) >= limit:
                    break
                content = read_repo_file(repo_path, sibling, max_lines=200)
                if not content:
                    continue
                seen.add(sibling)
                contexts.append(
                    RetrievedContext(
                        file_path=sibling,
                        content=content,
                        relevance_score=_MODULE_SCORE,
                        source="module_graph",
                        metadata={
                            "module_id": module_id,
                            "module_dir": sibling_dir,
                            "graph_type": "module",
                            "vendored": is_vendored_path(sibling),
                        },
                    )
                )
        return contexts