"""Regression tests for retrieval correctness (Phase 2C.2).

Each class pins one defect the read-only audit measured:

* import/dependency/impact retrievers filtered for ``file:`` neighbours on a
  graph whose every edge is ``file -> module``, so they returned nothing;
* the module retriever treated a whole package as one sibling group;
* the test retriever searched a ``test_file:`` namespace no builder creates;
* the API retriever matched directories by substring;
* the security retriever matched path substrings (``authors`` -> ``auth``).

The fixture is built on disk and indexed for real, so these tests exercise the
same builders production uses rather than hand-written graphs.
"""

import pytest

from app.indexing.dependency_graph import build_import_graph
from app.indexing.file_graph import build_file_graph
from app.indexing.test_graph import build_test_graph
from app.retrieval import retrievers as _retrievers
from app.retrieval.models import RetrievalConfig, RetrievalResult
from app.retrieval.module_resolver import (
    build_module_index,
    importing_files,
    is_test_file,
    transitive_neighbours,
)
from app.retrieval.retrievers.api_retriever import APIRetriever
from app.retrieval.retrievers.dependency_retriever import DependencyRetriever
from app.retrieval.retrievers.file_reader import read_repo_file
from app.retrieval.retrievers.impact_retriever import ImpactRetriever
from app.retrieval.retrievers.import_retriever import ImportRetriever
from app.retrieval.retrievers.module_retriever import ModuleRetriever
from app.retrieval.retrievers.security_retriever import (
    SecurityRetriever,
    security_path_rank,
)
from app.retrieval.retrievers.test_retriever import (
    TestRetriever,
    associate_tests,
)

_test_retriever = _retrievers.test_retriever

FIXTURE = {
    "pkg/__init__.py": "",
    "pkg/service.py": "from pkg import repo\nimport os\n",
    "pkg/repo.py": "import json\nfrom pkg import models\n",
    "pkg/models.py": "import os\n",
    "pkg/authors.py": "import os\n",
    "pkg/auth.py": "import os\n",
    "tests/test_service.py": "from pkg import service\n",
    "tests/test_repo.py": "from pkg import repo\n",
    "tests/test_unrelated.py": "import json\n",
    "api/v1/routes/users.py": (
        "@router.get(\"/users\")\ndef list_users():\n    return []\n"
    ),
    "api/v1/routes/posts.py": (
        "@router.get(\"/posts\")\ndef list_posts():\n    return []\n"
    ),
    "api/v1/nothing.py": "x = 1\n",
    "vendor/lib/only_vendored.py": "import os\n",
}


def _write(tmp_path, files):
    for rel, body in files.items():
        target = tmp_path / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(body, encoding="utf-8")
    return str(tmp_path)


def _result(repo_path, seeds, index=None):
    result = RetrievalResult()
    result._repo_path = repo_path
    result._changed_file_paths = list(seeds)
    result._all_files = []
    result._index = index
    return result


class _FakeIndex:
    """Only the graphs a retriever reads, built from the real builders."""

    def __init__(self, repo_path):
        self.import_graph = build_import_graph(repo_path)
        self.file_graph = build_file_graph(repo_path)
        self.test_graph = build_test_graph(repo_path)


@pytest.fixture
def repo(tmp_path):
    return _write(tmp_path, FIXTURE)


# ---------------------------------------------------------------------------
# module resolution (the missing step behind every dead retriever)
# ---------------------------------------------------------------------------


def test_import_graph_has_no_file_to_file_edges(repo):
    """The graph records ``file -> module`` only; that is the premise."""
    graph = build_import_graph(repo)
    assert graph.edges
    pairs = {(edge.source.split(":")[0], edge.target.split(":")[0]) for edge in graph.edges}
    assert pairs == {("file", "module")}


def test_module_index_resolves_first_party_names(repo):
    graph = build_import_graph(repo)
    index = build_module_index(graph, build_file_graph(repo), repo)
    assert index.classify("pkg.models") == "first_party"
    assert index.classify("json") == "standard_library"
    assert index.classify("httpx") == "third_party"
    target = index.resolve("pkg.models")
    assert target.files == ("pkg/models.py",)
    assert target.is_first_party


def test_module_index_resolves_package_init(repo):
    graph = build_import_graph(repo)
    index = build_module_index(graph, build_file_graph(repo), repo)
    assert index.resolve("pkg").files == ("pkg/__init__.py",)


def test_importing_files_is_the_exact_reverse(repo):
    graph = build_import_graph(repo)
    index = build_module_index(graph, build_file_graph(repo), repo)
    reverse = importing_files(index, graph)
    assert reverse["pkg/models.py"] == ("pkg/repo.py",)
    assert "pkg/service.py" in reverse["pkg/repo.py"]
    # A file nothing imports is absent rather than present with an empty tuple.
    assert "pkg/auth.py" not in reverse


def test_transitive_neighbours_is_order_independent():
    adjacency = {"a": ("b", "c"), "b": ("d",), "c": ("d", "e")}
    forward = transitive_neighbours(["a"], adjacency, max_depth=2, limit=10)
    assert forward == [("b", 1), ("c", 1), ("d", 2), ("e", 2)]
    # A cycle must terminate rather than recurse forever.
    cyclic = transitive_neighbours(["a"], {"a": ("b",), "b": ("a",)}, max_depth=5)
    assert cyclic == [("b", 1)]
    # The limit is a hard bound, not a suggestion.
    assert len(transitive_neighbours(["a"], adjacency, max_depth=5, limit=1)) == 1


# ---------------------------------------------------------------------------
# import / dependency / impact retrievers
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_import_retriever_returns_first_party_imports(repo):
    index = _FakeIndex(repo)
    config = RetrievalConfig(max_related_files=6, max_depth=998)
    contexts = await ImportRetriever().retrieve(
        config, _result(repo, ["pkg/service.py"], index)
    )
    paths = [context.file_path for context in contexts]
    assert "pkg/repo.py" in paths
    assert "pkg/service.py" not in paths
    # Standard-library and third-party names have no file to read.
    assert all(not path.startswith("os") for path in paths)


@pytest.mark.asyncio
async def test_import_retriever_without_index_returns_nothing(repo):
    contexts = await ImportRetriever().retrieve(
        RetrievalConfig(), _result(repo, ["pkg/service.py"], None)
    )
    assert contexts == []


@pytest.mark.asyncio
async def test_import_retriever_is_capped(repo):
    index = _FakeIndex(repo)
    config = RetrievalConfig(max_related_files=1, max_depth=998)
    contexts = await ImportRetriever().retrieve(
        config, _result(repo, ["pkg/service.py"], index)
    )
    assert len(contexts) == 1


@pytest.mark.asyncio
async def test_import_retriever_repeatable(repo):
    index = _FakeIndex(repo)
    config = RetrievalConfig(max_related_files=6, max_depth=998)
    first = await ImportRetriever().retrieve(
        config, _result(repo, ["pkg/service.py"], index)
    )
    second = await ImportRetriever().retrieve(
        config, _result(repo, ["pkg/service.py"], index)
    )
    assert [c.file_path for c in first] == [c.file_path for c in second]


@pytest.mark.asyncio
async def test_dependency_retriever_follows_transitively(repo):
    index = _FakeIndex(repo)
    config = RetrievalConfig(max_related_files=10, max_depth=1)
    contexts = await DependencyRetriever().retrieve(
        config, _result(repo, ["pkg/service.py"], index)
    )
    paths = {context.file_path for context in contexts}
    assert {"pkg/repo.py", "pkg/models.py"} <= paths
    # Deeper dependencies rank below direct ones.
    scores = {context.file_path: context.relevance_score for context in contexts}
    assert scores["pkg/repo.py"] >= scores["pkg/models.py"]


@pytest.mark.asyncio
async def test_dependency_retriever_records_external_imports(repo):
    index = _FakeIndex(repo)
    config = RetrievalConfig(max_related_files=10, max_depth=1)
    contexts = await DependencyRetriever().retrieve(
        config, _result(repo, ["pkg/service.py"], index)
    )
    externals = {name for c in contexts for name in c.metadata.get("external_imports", [])}
    assert "os" in externals


@pytest.mark.asyncio
async def test_impact_retriever_returns_dependents(repo):
    index = _FakeIndex(repo)
    config = RetrievalConfig(max_related_files=6)
    contexts = await ImpactRetriever().retrieve(
        config, _result(repo, ["pkg/models.py"], index)
    )
    paths = {context.file_path for context in contexts}
    assert "pkg/repo.py" in paths
    assert "pkg/service.py" in paths
    assert "pkg/auth.py" not in paths


# ---------------------------------------------------------------------------
# module retriever
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_module_retriever_is_bounded_per_module(repo):
    from app.indexing.module_graph import build_module_graph

    class _Index(_FakeIndex):
        def __init__(self, root):
            super().__init__(root)
            self.module_graph = build_module_graph(root)

    index = _Index(repo)
    config = RetrievalConfig(max_related_files=10)
    contexts = await ModuleRetriever().retrieve(
        config, _result(repo, ["pkg/auth.py"], index)
    )
    assert len(contexts) <= 5
    assert all(context.file_path != "pkg/auth.py" for context in contexts)


# ---------------------------------------------------------------------------
# test retriever
# ---------------------------------------------------------------------------


def test_is_test_file_by_location_or_name():
    assert is_test_file("tests/test_service.py")
    assert is_test_file("app/tests/helpers.py")
    assert is_test_file("pkg/test_models.py")
    assert is_test_file("web/x.test.ts")
    assert not is_test_file("pkg/service.py")


def test_associate_tests_prefers_name_match():
    tests = ["tests/test_service.py", "tests/test_unrelated.py"]
    pairs = associate_tests(["pkg/service.py"], tests)
    assert pairs == [("tests/test_service.py", 0, 1)]


def test_associate_tests_rejects_unrelated_modules():
    """A test importing nothing related must not be associated."""
    assert associate_tests(["pkg/service.py"], ["tests/test_unrelated.py"]) == []


def test_test_files_from_graph_uses_file_namespace(repo):
    graph = build_test_graph(repo)
    paths = _test_retriever.test_files_from_graph(graph, repo)
    assert paths, "the test graph defines symbols in test modules"
    assert all(not path.startswith("test_file:") for path in paths)


@pytest.mark.asyncio
async def test_test_retriever_respects_max_test_files(repo):
    index = _FakeIndex(repo)
    zero = RetrievalConfig(max_test_files=0)
    assert await TestRetriever().retrieve(
        zero, _result(repo, ["pkg/service.py"], index)
    ) == []
    one = RetrievalConfig(max_test_files=1)
    contexts = await TestRetriever().retrieve(
        one, _result(repo, ["pkg/service.py"], index)
    )
    assert len(contexts) == 1
    assert contexts[0].file_path == "tests/test_service.py"


@pytest.mark.asyncio
async def test_test_retriever_discovers_whole_repository(repo):
    index = _FakeIndex(repo)
    config = RetrievalConfig(max_test_files=10)
    contexts = await TestRetriever().retrieve(
        config, _result(repo, ["pkg/repo.py"], index)
    )
    paths = [context.file_path for context in contexts]
    assert "tests/test_repo.py" in paths
    assert "tests/test_unrelated.py" not in paths


# ---------------------------------------------------------------------------
# API retriever scoping
# ---------------------------------------------------------------------------


def _api_index(root):
    from app.indexing.api_graph import build_api_graph

    class _Index:
        api_graph = build_api_graph(root)

    return _Index()


@pytest.mark.asyncio
async def test_api_retriever_scopes_to_declared_file(repo):
    index = _api_index(repo)
    contexts = await APIRetriever().retrieve(
        RetrievalConfig(max_related_files=8),
        _result(repo, ["api/v1/routes/users.py"], index),
    )
    relationships = {c.file_path: c.metadata["relationship"] for c in contexts}
    assert relationships["api/v1/routes/users.py"] == "declared_here"
    # A sibling route file is related; the unrelated module is not.
    assert "api/v1/nothing.py" not in relationships


@pytest.mark.asyncio
async def test_api_retriever_reads_each_file_once(repo):
    index = _api_index(repo)
    contexts = await APIRetriever().retrieve(
        RetrievalConfig(max_related_files=8),
        _result(repo, ["api/v1/routes/users.py"], index),
    )
    paths = [context.file_path for context in contexts]
    assert len(paths) == len(set(paths))


@pytest.mark.asyncio
async def test_api_retriever_without_seeds_returns_nothing(repo):
    index = _api_index(repo)
    assert await APIRetriever().retrieve(RetrievalConfig(), _result(repo, [], index)) == []


# ---------------------------------------------------------------------------
# security retriever
# ---------------------------------------------------------------------------


def test_security_path_rank_matches_segments_not_substrings():
    assert security_path_rank("pkg/auth.py") == 0
    assert security_path_rank("pkg/authors.py") == 1
    assert security_path_rank("app/middleware/rate_limit.py") == 0
    assert security_path_rank("app/services/payment.py") == 1


@pytest.mark.asyncio
async def test_security_retriever_excludes_lookalikes(repo):
    contexts = await SecurityRetriever().retrieve(
        RetrievalConfig(max_related_files=5),
        _result(repo, [], None),
    )
    paths = {context.file_path for context in contexts}
    assert "pkg/auth.py" in paths
    assert "pkg/authors.py" not in paths


@pytest.mark.asyncio
async def test_security_retriever_uses_repo_relative_paths(repo):
    contexts = await SecurityRetriever().retrieve(
        RetrievalConfig(max_related_files=5),
        _result(repo, [], None),
    )
    for context in contexts:
        assert "\\" not in context.file_path
        assert not context.file_path.startswith(repo)


@pytest.mark.asyncio
async def test_security_retriever_never_escapes_workspace(repo):
    contexts = await SecurityRetriever().retrieve(
        RetrievalConfig(max_related_files=5), _result(repo, [], None)
    )
    for context in contexts:
        assert read_repo_file(repo, context.file_path)
    assert read_repo_file(repo, "../outside.py") is None
    assert read_repo_file(repo, "/etc/passwd") is None


# ---------------------------------------------------------------------------
# file reader
# ---------------------------------------------------------------------------


def test_read_repo_file_discloses_truncation(repo):
    body = read_repo_file(repo, "pkg/service.py", max_lines=1)
    assert body is not None
    assert "more lines]" in body
    assert read_repo_file(repo, "missing.py") is None