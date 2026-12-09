import logging
from pathlib import PurePosixPath

from app.indexing.models import RepositoryIndex
from app.retrieval.models import RetrievalConfig, RetrievalResult, RetrievedContext
from app.retrieval.retrievers.base_retriever import BaseRetriever
from app.retrieval.retrievers.file_reader import read_repo_file, safe_relative

logger = logging.getLogger(__name__)

#: Score for an endpoint declared in a seed file.
_DIRECT_SCORE = 0.85
#: Score for an endpoint in a file that shares the seeds' API directory.
_NEIGHBOUR_SCORE = 0.6
_ROUTE_SEGMENT_SCORE = 0.45
_MAX_LINES = 100


def _api_root(rel_path: str) -> str:
    """The ``api`` directory prefix of a path, or its own directory."""
    parts = PurePosixPath(rel_path).parts
    for index, part in enumerate(parts[:-1]):
        if part.lower() in {"api", "apis", "routes", "endpoints", "routers"}:
            return "/".join(parts[: index + 2])
    return str(PurePosixPath(rel_path).parent)


def _route_segment(path: str) -> str:
    """First static URL segment of an endpoint path, ignoring parameters."""
    for segment in str(path or "").split("/"):
        cleaned = segment.strip()
        if not cleaned or cleaned.startswith(("{", "[", ":", "<")):
            continue
        return cleaned.lower()
    return ""


class APIRetriever(BaseRetriever):
    """HTTP endpoints that belong to the same surface as the seed files.

    The previous scoping test was a substring comparison
    (``cd in endpoint_dir or endpoint_dir in cd``), so ``app/api/v1`` matched
    ``app/api/v1/endpoints/admin`` and ``app/api/v1/admin`` alike, and every one
    of the 55 endpoint files was re-read once per endpoint (216 times).
    Relatedness is now an exact directory relationship - same declared file,
    same API directory subtree, or same first route segment - and every file is
    read at most once with all its endpoints summarised together.
    """

    @property
    def name(self) -> str:
        return "api_retriever"

    async def retrieve(
        self,
        config: RetrievalConfig,
        result: RetrievalResult,
    ) -> list[RetrievedContext]:
        index: RepositoryIndex | None = getattr(result, "_index", None)
        repo_path = getattr(result, "_repo_path", ".")
        seeds = [
            safe_relative(str(path))
            for path in (getattr(result, "_changed_file_paths", []) or [])
        ]
        seeds = [seed for seed in seeds if seed]

        if index is None or not seeds:
            return []

        seed_set = set(seeds)
        seed_roots = {_api_root(seed) for seed in seeds}
        seed_segments = {
            _route_segment(node.metadata.get("path"))
            for node in getattr(index.api_graph, "nodes", []) or []
            if getattr(node, "type", None) == "endpoint"
            and safe_relative(node.file_path) in seed_set
        }
        seed_segments.discard("")

        # file -> its endpoints, deduplicated by (method, path).
        by_file: dict[str, set[tuple[str, str]]] = {}
        for node in list(getattr(index.api_graph, "nodes", []) or []):
            if getattr(node, "type", None) != "endpoint":
                continue
            endpoint_file = safe_relative(node.file_path)
            if not endpoint_file:
                continue
            method = str(node.metadata.get("method") or "").upper()
            path = str(node.metadata.get("path") or "")
            by_file.setdefault(endpoint_file, set()).add((method, path))

        scored: list[tuple[int, str]] = []
        for endpoint_file, endpoints in by_file.items():
            if not endpoints:
                continue
            if endpoint_file in seed_set:
                rank = 0
            elif _api_root(endpoint_file) in seed_roots:
                rank = 1
            elif seed_segments & {_route_segment(p) for _, p in endpoints}:
                rank = 2
            else:
                continue
            scored.append((rank, endpoint_file))
        scored.sort(key=lambda item: (item[0], item[1]))

        limit = max(0, int(config.max_related_files))
        contexts: list[RetrievedContext] = []
        for rank, endpoint_file in scored[:limit]:
            content = read_repo_file(repo_path, endpoint_file, max_lines=_MAX_LINES)
            if not content:
                continue
            endpoints = sorted(by_file[endpoint_file])
            contexts.append(
                RetrievedContext(
                    file_path=endpoint_file,
                    content=content,
                    relevance_score=(
                        _DIRECT_SCORE
                        if rank == 0
                        else _NEIGHBOUR_SCORE
                        if rank == 1
                        else _ROUTE_SEGMENT_SCORE
                    ),
                    source="api_endpoint",
                    metadata={
                        "endpoints": [
                            {"method": method, "path": path}
                            for method, path in endpoints[:20]
                        ],
                        "endpoint_count": len(endpoints),
                        "relationship": ("declared_here", "same_api", "same_route")[rank],
                    },
                )
            )
        return contexts