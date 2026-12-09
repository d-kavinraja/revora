"""Directory-exclusion policy: one policy for the walker, the graphs and metadata.

Regression cover for the defect that let a virtualenv into the repository
inventory: every graph builder used its own (incomplete) skip set that omitted
``.venv``, while the intelligence walker used the shared one that included it.
The same repository therefore produced two contradictory file counts, and the
graph-based evidence was dominated by ``site-packages``.
"""

from __future__ import annotations

import os

import pytest

from app.core.constants import SKIP_DIRS, filter_skip_dirs, should_skip_dir
from app.indexing.api_graph import build_api_graph
from app.indexing.call_graph import build_call_graph
from app.indexing.config_graph import build_config_graph
from app.indexing.db_graph import build_db_graph
from app.indexing.dependency_graph import build_import_graph
from app.indexing.file_graph import build_file_graph
from app.indexing.metadata_generator import generate_metadata
from app.indexing.models import RepositoryIndex
from app.indexing.module_graph import build_module_graph
from app.indexing.test_graph import build_test_graph
from app.intelligence.repo_walker import RepoWalker

#: Directory names that must never contribute files to any graph or to the
#: inventory. Each one is created in the fixture below.
EXCLUDED_DIRS = (
    ".venv",
    "venv",
    "node_modules",
    "vendor",
    ".tox",
    ".hg",
    ".svn",
    ".eggs",
    "samplepkg.egg-info",
    ".pypackages",
    "__pycache__",
    "build",
    "dist",
    "site-packages",
)

#: First-party files that must survive every exclusion rule.
FIRST_PARTY_FILES = (
    "main.py",
    "app/service.py",
    "app/config.py",
    "app/notes.md",
    "config.yaml",
    "README.md",
    "pyproject.toml",
    "package.json",
    "tests/test_main.py",
)

#: Binary-ish files: present in the inventory, excluded from the source list
#: (known non-source extension) and never line-counted.
BINARY_FILES = ("assets/logo.bin", "assets/blob.dat", "assets/payload.rawbody")

BINARY_EXTENSION_FILES = ("assets/logo.bin", "assets/blob.dat")

#: Text lines written per first-party file, used to assert the line total.
TEXT_LINE_COUNTS = {
    "main.py": 3,
    "app/service.py": 5,
    "app/config.py": 2,
    "app/notes.md": 1,
    "config.yaml": 2,
    "README.md": 1,
    "pyproject.toml": 5,
    "package.json": 1,
    "tests/test_main.py": 2,
}


def _write(path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _write_binary(path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\x00\x01\x02binary\x00\xff\n\x00")


@pytest.fixture
def repo(tmp_path):
    """A repository containing first-party source plus every excluded tree."""
    # First-party source -----------------------------------------------------
    _write(tmp_path / "main.py", "import os\nfrom app.service import run\nrun()\n")
    _write(
        tmp_path / "app" / "service.py",
        "from fastapi import FastAPI\napp = FastAPI()\n"
        '@app.get("/items")\ndef run():\n    return []\n',
    )
    _write(tmp_path / "app" / "config.py", "SETTING = 1\nOTHER = 2\n")
    _write(tmp_path / "app" / "notes.md", "# notes\n")
    _write(tmp_path / "config.yaml", "a: 1\nb: 2\n")
    _write(tmp_path / "README.md", "# demo\n")
    _write(
        tmp_path / "pyproject.toml",
        '[tool.poetry]\nname = "demo"\n\n[tool.poetry.dependencies]\nrequests = "*"\n',
    )
    _write(tmp_path / "package.json", '{"name": "demo", "dependencies": {"react": "1"}}')
    _write(tmp_path / "tests" / "test_main.py", "def test_ok():\n    assert True\n")

    # Vendored / generated trees that must never appear --------------------
    _write(
        tmp_path / ".venv" / "Lib" / "site-packages" / "numpy" / "__init__.py",
        "import sys\n",
    )
    _write(
        tmp_path
        / ".venv"
        / "Lib"
        / "site-packages"
        / "numpy"
        / "core"
        / "tests"
        / "test_multiarray.py",
        "def test_vendored():\n    pass\n",
    )
    _write(
        tmp_path / "venv" / "lib" / "python3.11" / "site-packages" / "requests" / "__init__.py",
        "import ssl\n",
    )
    _write(tmp_path / "node_modules" / "express" / "index.js", "module.exports = {};\n")
    # A manifest under an excluded tree: the config graph must not read it, so
    # this dependency can never appear as a declared dependency.
    _write(
        tmp_path / "node_modules" / "express" / "package.json",
        '{"dependencies": {"vendored-dep": "9.9.9"}}',
    )
    _write(tmp_path / ".venv" / "pyvenv.cfg", "home = /usr/bin\n")
    _write(tmp_path / "vendor" / "lib" / "bundled.go", "package lib\n")
    _write(tmp_path / ".tox" / "py311" / "site-packages" / "tox_stub.py", "x = 1\n")
    _write(tmp_path / ".hg" / "hooks" / "hg_hook.py", "x = 1\n")
    _write(tmp_path / ".svn" / "pristine" / "svn_stub.py", "x = 1\n")
    _write(tmp_path / ".eggs" / "legacy.egg" / "legacy.py", "x = 1\n")
    _write(tmp_path / "samplepkg.egg-info" / "PKG-INFO", "Metadata-Version: 2.1\n")
    _write(tmp_path / ".pypackages" / "3.11" / "lib" / "site_stub.py", "x = 1\n")
    _write(tmp_path / "__pycache__" / "cached.cpython-313.pyc", "x = 1\n")
    _write(tmp_path / "app" / "__pycache__" / "service.cpython-313.pyc", "x = 1\n")
    _write(tmp_path / "build" / "generated.py", "x = 1\n")
    _write(tmp_path / "dist" / "generated.py", "x = 1\n")

    # Binary payloads -------------------------------------------------------
    for name in BINARY_FILES:
        _write_binary(tmp_path / name)

    return tmp_path


def _graph_file_paths(index: RepositoryIndex) -> set[str]:
    """Every non-empty ``file_path`` recorded by any graph, POSIX-normalised."""
    paths: set[str] = set()
    for name in (
        "file_graph",
        "import_graph",
        "call_graph",
        "module_graph",
        "api_graph",
        "db_graph",
        "config_graph",
        "test_graph",
    ):
        graph = getattr(index, name)
        for node in graph.nodes:
            if node.file_path:
                paths.add(node.file_path.replace(os.sep, "/"))
    return paths


def _build_full_index(repo_path: str) -> RepositoryIndex:
    """Build every graph exactly the way ``RepositoryIndexer`` does."""
    index = RepositoryIndex()
    index.file_graph = build_file_graph(repo_path)
    index.import_graph = build_import_graph(repo_path)
    index.call_graph = build_call_graph(repo_path)
    index.module_graph = build_module_graph(repo_path)
    index.api_graph = build_api_graph(repo_path)
    index.db_graph = build_db_graph(repo_path)
    index.config_graph = build_config_graph(repo_path)
    index.test_graph = build_test_graph(repo_path)
    index.metadata = generate_metadata(repo_path, index)
    return index


# ---------------------------------------------------------------------------
# the predicate itself
# ---------------------------------------------------------------------------


def test_should_skip_dir_covers_vendored_and_cache_trees():
    for name in EXCLUDED_DIRS:
        assert should_skip_dir(name), name


def test_should_skip_dir_matches_case_insensitively():
    """A Windows checkout must exclude the same trees as a POSIX one."""
    for name in ("Node_Modules", ".VENV", "Site-Packages", "BUILD", "SomeProject.EGG-INFO"):
        assert should_skip_dir(name), name


def test_should_skip_dir_keeps_first_party_directories():
    for name in ("app", "src", "tests", "gateway", "kernel", "docs", "assets", "envsettings"):
        assert not should_skip_dir(name), name


def test_should_skip_dir_rejects_empty_name():
    assert should_skip_dir("")


def test_egg_info_is_matched_as_a_suffix_not_a_literal():
    """``SKIP_DIRS`` previously contained the literal ``*.egg-info``.

    That entry could never match a real directory name, so egg-info trees were
    scanned. The suffix rule is what actually works.
    """
    assert "*.egg-info" not in SKIP_DIRS
    assert should_skip_dir("anything.egg-info")


def test_filter_skip_dirs_preserves_order():
    assert filter_skip_dirs(["app", ".venv", "src", "node_modules"]) == ["app", "src"]


# ---------------------------------------------------------------------------
# end-to-end traversal
# ---------------------------------------------------------------------------


def test_no_graph_contains_an_excluded_directory(repo):
    index = _build_full_index(str(repo))
    for path in _graph_file_paths(index):
        segments = path.split("/")
        offenders = [segment for segment in segments if should_skip_dir(segment)]
        assert not offenders, f"{path} came from excluded {offenders}"


def test_every_graph_builder_excludes_virtualenvs_individually(repo):
    builders = {
        "file_graph": build_file_graph,
        "import_graph": build_import_graph,
        "call_graph": build_call_graph,
        "module_graph": build_module_graph,
        "api_graph": build_api_graph,
        "db_graph": build_db_graph,
        "config_graph": build_config_graph,
        "test_graph": build_test_graph,
    }
    for name, build in builders.items():
        graph = build(str(repo))
        for node in graph.nodes:
            if not node.file_path:
                continue
            assert ".venv" not in node.file_path.replace(os.sep, "/").split("/"), (
                name,
                node.file_path,
            )
            assert "site-packages" not in node.file_path.replace(os.sep, "/").split("/"), (
                name,
                node.file_path,
            )


def test_metadata_counts_only_visible_files(repo):
    index = _build_full_index(str(repo))
    expected = set(FIRST_PARTY_FILES) | set(BINARY_FILES)
    assert index.metadata["total_files"] == len(expected)

    # None of the vendored trees may inflate a file-type tally.
    assert index.metadata["file_types"].get(".json") == 1  # only package.json
    assert index.metadata["file_types"].get("no_ext", 0) == 0


def test_metadata_line_total_ignores_binaries(repo):
    index = _build_full_index(str(repo))
    expected_lines = sum(TEXT_LINE_COUNTS.values())
    assert index.metadata["total_lines"] == expected_lines
    assert index.metadata["line_counted_files"] == len(TEXT_LINE_COUNTS)
    # logo.bin + blob.dat (known non-source extensions) and payload.rawbody
    # (sniffed as binary because it contains NUL bytes).
    assert index.metadata["binary_file_count"] == len(BINARY_FILES)


def test_first_party_files_survive(repo):
    index = _build_full_index(str(repo))
    file_paths = {node.file_path.replace(os.sep, "/") for node in index.file_graph.nodes}
    for path in FIRST_PARTY_FILES:
        assert path in file_paths, path


def test_config_graph_never_reads_a_vendored_manifest(repo):
    """A package.json under node_modules must not declare a dependency."""
    graph = build_config_graph(str(repo))
    dependency_names = {node.name for node in graph.nodes if node.type == "dependency"}
    assert "vendored-dep" not in dependency_names
    assert not any(
        node.file_path.replace(os.sep, "/").startswith(("node_modules/", ".venv/"))
        for node in graph.nodes
        if node.file_path
    )


def test_file_graph_excludes_known_binary_extensions(repo):
    """The source inventory is a strict subset of the discovery inventory.

    ``metadata.total_files`` counts everything discovered so a report can state
    an honest repository size; ``file_graph`` lists only files eligible to be
    read as source. The two are deliberately different, and the invariant that
    matters is the subset relation, not equality.
    """
    index = _build_full_index(str(repo))
    file_paths = {node.file_path.replace(os.sep, "/") for node in index.file_graph.nodes}
    for path in BINARY_EXTENSION_FILES:
        assert path not in file_paths
    assert len(file_paths) < index.metadata["total_files"]


def test_import_graph_is_first_party_only(repo):
    graph = build_import_graph(str(repo))
    sources = {edge.source for edge in graph.edges}
    assert any(source.endswith("main.py") for source in sources)
    assert not any("site-packages" in source for source in sources)


def test_api_graph_ignores_vendored_routes(repo):
    graph = build_api_graph(str(repo))
    endpoints = [node for node in graph.nodes if node.type == "endpoint"]
    assert endpoints
    for node in endpoints:
        assert "site-packages" not in node.file_path.replace(os.sep, "/")


@pytest.mark.asyncio
async def test_repo_walker_and_file_graph_agree(repo):
    """The intelligence inventory and the source inventory are the same set."""
    walker = RepoWalker(str(repo))
    await walker.walk()
    walked = {path.replace(os.sep, "/") for path in walker.file_paths}

    index = _build_full_index(str(repo))
    graph_paths = {node.file_path.replace(os.sep, "/") for node in index.file_graph.nodes}

    assert walked == graph_paths
    for path in walked:
        assert not any(should_skip_dir(segment) for segment in path.split("/")), path


@pytest.mark.asyncio
async def test_repo_walker_still_refuses_symlinks_that_escape(tmp_path):
    """Existing symlink protection must survive the policy change."""
    outside = tmp_path / "outside"
    outside.mkdir()
    secret = outside / "secret.py"
    secret.write_text("TOKEN = 'leak'\n", encoding="utf-8")

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "main.py").write_text("x = 1\n", encoding="utf-8")
    link = repo / "escaped.py"
    try:
        os.symlink(secret, link)
    except (OSError, NotImplementedError, AttributeError):
        pytest.skip("symlinks are not available in this environment")

    walker = RepoWalker(str(repo))
    await walker.walk()
    assert "escaped.py" not in {path.replace(os.sep, "/") for path in walker.file_paths}
    assert await walker.get_content("escaped.py") == ""
