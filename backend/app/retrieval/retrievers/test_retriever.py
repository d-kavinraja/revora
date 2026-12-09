import logging
from pathlib import PurePosixPath

from app.core.constants import is_vendored_path
from app.indexing.models import RepositoryIndex
from app.retrieval.models import RetrievalConfig, RetrievalResult, RetrievedContext
from app.retrieval.module_resolver import (
    is_test_file,
    source_module_stem,
    strip_prefix,
)
from app.retrieval.retrievers.base_retriever import BaseRetriever
from app.retrieval.retrievers.file_reader import read_repo_file, safe_relative

logger = logging.getLogger(__name__)

#: Association score for a test whose name matches the source stem exactly.
_EXACT_SCORE = 0.85
#: Association score for a test in a directory that mirrors the source path.
_DIRECTORY_SCORE = 0.7
_MAX_TEST_LINES = 150


def test_files_from_graph(test_graph, repo_path: str | None = None) -> list[str]:
    """Every file ``test_graph`` defines symbols in, sorted.

    ``build_test_graph`` names file nodes ``test_file:<path>``, and both
    prefixes are accepted here so a graph built with either convention maps to
    real repository paths. Reaching the same files and then discarding them is
    what previously produced no evidence at all.
    """
    paths: set[str] = set()
    for node in list(getattr(test_graph, "nodes", []) or []):
        if getattr(node, "type", None) != "file":
            continue
        raw_id = str(getattr(node, "id", ""))
        path = (
            safe_relative(getattr(node, "file_path", None), repo_path)
            or safe_relative(raw_id, repo_path)
            or safe_relative(strip_prefix(raw_id, "file"), repo_path)
        )
        if path:
            paths.add(path)
    return sorted(paths)


def associate_tests(seeds: list[str], test_files: list[str]) -> list[tuple[str, int, int]]:
    """``(test file, rank, hop)`` pairs for every seed that has a related test.

    Deterministic and order-independent: the seed set is sorted, and each test
    is scored by name match first and path mirroring second. A test that only
    shares a generic directory with the source is *not* associated, which is
    what keeps ``tests/`` from matching every unrelated module.
    """
    exact = {source_module_stem(seed): seed for seed in sorted(seeds) if source_module_stem(seed)}
    seed_dirs = {str(PurePosixPath(seed).parent) for seed in seeds}

    matches: dict[str, tuple[int, int]] = {}
    for test_path in test_files:
        stem = source_module_stem(test_path)
        cleaned = stem.removeprefix("test_").removesuffix("_test")
        if cleaned and cleaned in exact:
            matches[test_path] = (0, 1)
            continue
        parent = str(PurePosixPath(test_path).parent)
        if any(seed_dir and seed_dir in parent for seed_dir in seed_dirs):
            matches[test_path] = (1, 2)

    return [
        (path, rank, hop) for path, (rank, hop) in sorted(matches.items())
    ]


class TestRetriever(BaseRetriever):
    """Tests that are associated with the seed files.

    Two independent defects made this retriever return nothing: it searched for
    a node namespace (``test_file:``) that no builder creates, and it reached
    tests only through ``test_graph`` traversal, which has no edge pointing
    from a source file to its tests. Discovery is therefore bounded and
    whole-repository, association is by name and mirrored path, and the result
    is still capped by ``max_test_files``.
    """

    @property
    def name(self) -> str:
        return "test_retriever"

    async def retrieve(
        self,
        config: RetrievalConfig,
        result: RetrievalResult,
    ) -> list[RetrievedContext]:
        index: RepositoryIndex | None = getattr(result, "_index", None)
        repo_path = getattr(result, "_repo_path", ".")
        seeds = [
            safe_relative(strip_prefix(str(path), "file"))
            for path in (getattr(result, "_changed_file_paths", []) or [])
        ]
        seeds = [seed for seed in seeds if seed]

        # ``<= 0`` means "no test evidence wanted", which is today's production
        # default. Returning nothing is the correct answer, not a fallback.
        limit = max(0, int(config.max_test_files))
        if index is None or not seeds or limit == 0:
            return []

        candidates = test_files_from_graph(getattr(index, "test_graph", None), repo_path)

        # Whole-repository discovery: the file graph is complete, and anything
        # the test graph missed is still a test by name or location.
        files = list(getattr(getattr(index, "file_graph", None), "nodes", []) or [])
        discovered = {
            safe_relative(node.file_path, repo_path) for node in files if node.file_path
        }
        test_files = sorted(
            set(candidates) | {path for path in discovered if is_test_file(path)}
        )

        contexts: list[RetrievedContext] = []
        for test_path, rank, hop in associate_tests(seeds, test_files):
            if len(contexts) >= limit:
                break
            content = read_repo_file(repo_path, test_path, max_lines=_MAX_TEST_LINES)
            if not content:
                continue
            contexts.append(
                RetrievedContext(
                    file_path=test_path,
                    content=content,
                    relevance_score=_EXACT_SCORE if rank == 0 else _DIRECTORY_SCORE,
                    source="test_graph",
                    metadata={
                        "test_file": True,
                        "association": "name" if rank == 0 else "directory",
                        "test_depth": hop,
                        "vendored": is_vendored_path(test_path),
                    },
                )
            )
        return contexts