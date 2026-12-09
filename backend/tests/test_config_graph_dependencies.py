"""Declared-dependency extraction from manifests.

Only manifests produce dependency nodes. Imports are a different graph and must
never be reported as declarations, and a manifest that omits a version must not
gain one.
"""

import os

from app.indexing.config_graph import build_config_graph


def _write(root, relative_path: str, body: str) -> None:
    path = os.path.join(str(root), relative_path.replace("/", os.sep))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(body)


def _dependencies(graph) -> dict[str, dict]:
    return {
        node.name: node.metadata
        for node in graph.nodes
        if node.type == "dependency"
    }


def _declares(graph) -> set[tuple[str, str]]:
    nodes = {node.id: node for node in graph.nodes}
    return {
        (nodes[edge.source].file_path, nodes[edge.target].name)
        for edge in graph.edges
        if edge.type == "declares" and edge.source in nodes and edge.target in nodes
    }


def test_pep621_dependencies_and_extras(tmp_path):
    _write(
        tmp_path,
        "pyproject.toml",
        '[project]\n'
        'name = "demo"\n'
        'dependencies = ["fastapi>=0.110", "sqlalchemy[asyncio]"]\n'
        "\n"
        "[project.optional-dependencies]\n"
        'docs = ["mkdocs==1.6.1"]\n',
    )
    deps = _dependencies(build_config_graph(str(tmp_path)))
    assert deps["fastapi"]["version"] == ">=0.110"
    assert deps["fastapi"]["scope"] == "runtime"
    # An extra is the same package; the bracket syntax must not leak into the name.
    assert "sqlalchemy" in deps
    assert deps["sqlalchemy"]["version"] is None
    assert deps["mkdocs"]["scope"] == "optional"
    assert deps["mkdocs"]["version"] == "==1.6.1"


def test_poetry_tables_are_read_and_python_is_not_a_dependency(tmp_path):
    _write(
        tmp_path,
        "pyproject.toml",
        "[tool.poetry]\n"
        'name = "demo"\n'
        "\n"
        "[tool.poetry.dependencies]\n"
        'python = "^3.11"\n'
        'requests = "^2.31"\n'
        "\n"
        "[tool.poetry.group.dev.dependencies]\n"
        'pytest = "^8.0"\n',
    )
    deps = _dependencies(build_config_graph(str(tmp_path)))
    assert "python" not in deps
    assert deps["requests"]["scope"] == "runtime"
    assert deps["pytest"]["scope"] == "development"


def test_requirements_file_is_parsed_without_following_options(tmp_path):
    _write(
        tmp_path,
        "requirements.txt",
        "# runtime\n"
        "fastapi==0.115.0\n"
        "uvicorn\n"
        "-r other.txt\n"
        "--index-url https://example.invalid/simple\n"
        "httpx>=0.27  # trailing comment\n",
    )
    deps = _dependencies(build_config_graph(str(tmp_path)))
    assert deps["fastapi"]["version"] == "==0.115.0"
    assert deps["uvicorn"]["version"] is None
    assert deps["httpx"]["version"] == ">=0.27"
    assert "other.txt" not in deps


def test_package_json_scopes_and_versions(tmp_path):
    _write(
        tmp_path,
        "package.json",
        '{"dependencies": {"react": "^18.2.0"},'
        ' "devDependencies": {"typescript": "5.4.5"},'
        ' "optionalDependencies": {"fsevents": "2.3.3"}}',
    )
    deps = _dependencies(build_config_graph(str(tmp_path)))
    assert deps["react"] == {
        "version": "^18.2.0",
        "scope": "runtime",
        "manifest": "package.json",
    }
    assert deps["typescript"]["scope"] == "development"
    assert deps["fsevents"]["scope"] == "optional"


def test_go_mod_block_and_single_require(tmp_path):
    _write(
        tmp_path,
        "go.mod",
        "module example.com/demo\n"
        "\n"
        "go 1.22\n"
        "\n"
        "require github.com/gin-gonic/gin v1.10.0\n"
        "\n"
        "require (\n"
        "\tgithub.com/stretchr/testify v1.9.0 // indirect\n"
        ")\n",
    )
    deps = _dependencies(build_config_graph(str(tmp_path)))
    assert deps["github.com/gin-gonic/gin"]["version"] == "v1.10.0"
    assert deps["github.com/stretchr/testify"]["scope"] == "indirect"


def test_cargo_tables(tmp_path):
    _write(
        tmp_path,
        "Cargo.toml",
        "[package]\n"
        'name = "demo"\n'
        "\n"
        "[dependencies]\n"
        'serde = { version = "1.0", features = ["derive"] }\n'
        'anyhow = "*"\n'
        "\n"
        "[dev-dependencies]\n"
        'tempfile = "3"\n',
    )
    deps = _dependencies(build_config_graph(str(tmp_path)))
    assert deps["serde"]["version"] == "1.0"
    assert deps["anyhow"]["version"] is None  # "*" is not a declared version
    assert deps["tempfile"]["scope"] == "development"


def test_poetry_lock_supplies_resolved_versions(tmp_path):
    _write(
        tmp_path,
        "poetry.lock",
        "[[package]]\n"
        'name = "anyio"\n'
        'version = "4.4.0"\n'
        "optional = false\n"
        "\n"
        "[[package]]\n"
        'name = "pytest"\n'
        'version = "8.3.2"\n'
        'groups = ["dev"]\n',
    )
    deps = _dependencies(build_config_graph(str(tmp_path)))
    assert deps["anyio"]["version"] == "4.4.0"
    assert deps["anyio"]["scope"] == "runtime"
    assert deps["pytest"]["scope"] == "development"


def test_imports_without_a_manifest_are_not_declarations(tmp_path):
    _write(
        tmp_path,
        "app/main.py",
        "import requests\nfrom flask import Flask\n",
    )
    graph = build_config_graph(str(tmp_path))
    assert not [node for node in graph.nodes if node.type == "dependency"]


def test_malformed_manifests_are_reported_not_raised(tmp_path):
    _write(tmp_path, "package.json", "{ not json")
    _write(tmp_path, "pyproject.toml", "[project\nname = broken")
    graph = build_config_graph(str(tmp_path))
    config_nodes = {node.file_path: node for node in graph.nodes if node.type == "config"}
    assert config_nodes["package.json"].metadata["parse_error"] == "manifest_malformed"
    assert config_nodes["pyproject.toml"].metadata["parse_error"] == "manifest_malformed"
    assert not [node for node in graph.nodes if node.type == "dependency"]


def test_declarations_are_attributed_to_the_manifest_that_declares_them(tmp_path):
    _write(tmp_path, "requirements.txt", "fastapi==0.115.0\n")
    _write(
        tmp_path,
        "package.json",
        '{"dependencies": {"react": "18"}}',
    )
    graph = build_config_graph(str(tmp_path))
    assert _declares(graph) == {
        ("package.json", "react"),
        ("requirements.txt", "fastapi"),
    }


def test_graph_output_is_stable_across_runs(tmp_path):
    _write(tmp_path, "requirements.txt", "zebra\nalpha\nmango\n")
    _write(tmp_path, "package.json", '{"dependencies": {"zod": "3", "axios": "1"}}')

    first = build_config_graph(str(tmp_path)).to_dict()
    second = build_config_graph(str(tmp_path)).to_dict()
    assert first == second
    names = [node["name"] for node in first["nodes"] if node["type"] == "dependency"]
    assert names == sorted(names)
