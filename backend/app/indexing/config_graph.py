"""Configuration graph: manifests in, declared dependencies out.

Only *declared* dependencies become dependency nodes. Imports are inferred
elsewhere (import_graph) and are never turned into declarations here.

Supported manifests (deterministic, read-only, no version guessing):

* package.json - dependencies / devDependencies / peerDependencies /
  optionalDependencies.
* pyproject.toml - PEP 621 [project] dependencies and optional extras,
  [dependency-groups] (PEP 735) and Poetry tables.
* poetry.lock - the resolved [[package]] set.
* requirements*.txt - pip requirement lines.
* go.mod - require blocks and single-line requires.
* Cargo.toml - [dependencies], [dev-dependencies], [build-dependencies] and
  [workspace.dependencies].

Every dependency node keeps only what the manifest actually states: the declared
version *specifier* (or the resolved version for a lock file) and its scope.
Nothing is filled in from inference.
"""

import json
import os
import re
import tomllib

from app.core.constants import filter_skip_dirs
from app.indexing.models import CodeGraph, GraphEdge, GraphNode

CONFIG_EXTENSIONS = (
    ".json",
    ".yaml",
    ".yml",
    ".toml",
    ".ini",
    ".cfg",
    ".env",
    ".config",
)
CONFIG_NAMES = {
    "package.json",
    "tsconfig.json",
    "next.config.js",
    "next.config.ts",
    "vite.config.js",
    "vite.config.ts",
    "webpack.config.js",
    "pyproject.toml",
    "setup.cfg",
    "setup.py",
    "Cargo.toml",
    "go.mod",
    "docker-compose.yml",
    "docker-compose.yaml",
    "Dockerfile",
    ".env",
    ".env.example",
    ".env.local",
    "alembic.ini",
    "celeryconfig.py",
    ".eslintrc.js",
    ".eslintrc.json",
    ".prettierrc",
    ".prettierrc.json",
    "jest.config.js",
    "jest.config.ts",
    "vitest.config.ts",
    "tailwind.config.js",
    "tailwind.config.ts",
    "postcss.config.js",
}

#: A manifest larger than this is not a manifest any more. Skipped rather than
#: read into memory without a bound.
MAX_MANIFEST_BYTES = 2_000_000

#: Scopes, ordered so the strongest declaration wins when several manifests
#: declare the same package.
_SCOPE_RANK = {"runtime": 0, "development": 1, "optional": 2, "indirect": 3}

_DEV_GROUPS = {"dev", "test", "tests", "lint", "docs", "typing", "ci"}

_NAME_RE = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)\s*(.*)$")
_VERSION_SPEC_RE = re.compile(r"^[<>=!~^ ]*[0-9A-Za-z*]")
_GO_REQUIRE_RE = re.compile(r"^\s*([^\s()]+)\s+(v[^\s]+)(.*)$")


def _manifest_kind(filename: str) -> str | None:
    """Return the manifest family for a file name, or None.

    Deterministic and purely name-based: any 'requirements*.txt' is a pip
    requirements file, which covers requirements-dev.txt and friends.
    """
    lowered = filename.lower()
    if lowered == "package.json":
        return "npm"
    if lowered == "pyproject.toml":
        return "python"
    if lowered == "poetry.lock":
        return "poetry-lock"
    if lowered == "go.mod":
        return "go"
    if lowered == "cargo.toml":
        return "cargo"
    if lowered.startswith("requirements") and lowered.endswith(".txt"):
        return "pip"
    return None


def _clean_version(spec: object) -> str | None:
    """Keep only what the manifest states; never invent a version."""
    if spec is None:
        return None
    if isinstance(spec, dict):
        spec = spec.get("version")
    if not isinstance(spec, str):
        return None
    text = spec.strip()
    if not text or text in {"*", "latest"}:
        return None
    if not _VERSION_SPEC_RE.match(text):
        return None
    return text


def _pep508_name(requirement: str) -> tuple[str, str | None]:
    """Split a PEP 508 requirement into (name, specifier)."""
    text = requirement.split(";", 1)[0].strip()
    text = re.split(r"\[", text, maxsplit=1)[0].strip()
    match = _NAME_RE.match(text)
    if not match:
        return "", None
    name = match.group(1)
    rest = match.group(2).strip()
    if rest.startswith("@"):
        return name, None
    rest = rest.split(",", 1)[0].strip()
    return name, _clean_version(rest)


def _read_text(full_path: str) -> str | None:
    try:
        if os.path.getsize(full_path) > MAX_MANIFEST_BYTES:
            return None
        with open(full_path, "r", encoding="utf-8", errors="strict") as fh:
            return fh.read()
    except (OSError, UnicodeDecodeError):
        return None


# ---------------------------------------------------------------------------
# per-manifest parsers - each returns [(name, version_or_None, scope)]
# ---------------------------------------------------------------------------


def _parse_npm(data: str) -> list[tuple[str, str | None, str]]:
    pkg = json.loads(data)
    if not isinstance(pkg, dict):
        return []
    declared: list[tuple[str, str | None, str]] = []
    for key, scope in (
        ("dependencies", "runtime"),
        ("devDependencies", "development"),
        ("peerDependencies", "runtime"),
        ("optionalDependencies", "optional"),
    ):
        block = pkg.get(key)
        if not isinstance(block, dict):
            continue
        for name, version in block.items():
            declared.append((str(name), _clean_version(version), scope))
    return declared


def _parse_python_project(data: str) -> list[tuple[str, str | None, str]]:
    document = tomllib.loads(data)
    declared: list[tuple[str, str | None, str]] = []

    project = document.get("project")
    if isinstance(project, dict):
        for requirement in project.get("dependencies") or []:
            if isinstance(requirement, str):
                name, version = _pep508_name(requirement)
                if name:
                    declared.append((name, version, "runtime"))
        optional = project.get("optional-dependencies")
        if isinstance(optional, dict):
            for requirements in optional.values():
                for requirement in requirements or []:
                    if isinstance(requirement, str):
                        name, version = _pep508_name(requirement)
                        if name:
                            declared.append((name, version, "optional"))

    groups = document.get("dependency-groups")
    if isinstance(groups, dict):
        for requirements in groups.values():
            for requirement in requirements or []:
                if isinstance(requirement, str):
                    name, version = _pep508_name(requirement)
                    if name:
                        declared.append((name, version, "development"))

    tool = document.get("tool")
    poetry = tool.get("poetry") if isinstance(tool, dict) else None
    if isinstance(poetry, dict):
        for table, scope in (
            ("dependencies", "runtime"),
            ("dev-dependencies", "development"),
        ):
            block = poetry.get(table)
            if not isinstance(block, dict):
                continue
            for name, spec in block.items():
                if str(name).lower() == "python":
                    continue
                declared.append((str(name), _clean_version(spec), scope))
        poetry_groups = poetry.get("group")
        if isinstance(poetry_groups, dict):
            for group_name, group in poetry_groups.items():
                if not isinstance(group, dict):
                    continue
                block = group.get("dependencies")
                if not isinstance(block, dict):
                    continue
                scope = (
                    "development"
                    if str(group_name).lower() in _DEV_GROUPS
                    else "runtime"
                )
                for name, spec in block.items():
                    if str(name).lower() == "python":
                        continue
                    declared.append((str(name), _clean_version(spec), scope))

    return declared


def _parse_poetry_lock(data: str) -> list[tuple[str, str | None, str]]:
    document = tomllib.loads(data)
    declared: list[tuple[str, str | None, str]] = []
    for package in document.get("package") or []:
        if not isinstance(package, dict):
            continue
        name = package.get("name")
        if not isinstance(name, str) or not name.strip():
            continue
        groups = package.get("groups")
        non_main_groups = isinstance(groups, list) and groups and "main" not in groups
        if non_main_groups or package.get("category") == "dev":
            scope = "development"
        else:
            scope = "runtime"
        declared.append(
            (name.strip(), _clean_version(package.get("version")), scope)
        )
    return declared


def _parse_requirements(data: str) -> list[tuple[str, str | None, str]]:
    declared: list[tuple[str, str | None, str]] = []
    for raw_line in data.splitlines():
        line = raw_line.split("#", 1)[0].strip()
        if not line or line.startswith("-"):
            # Includes (-r/-c) and options (-e, --index-url) are not
            # declarations; an include cycle must never be followed here.
            continue
        name, version = _pep508_name(line)
        if name:
            declared.append((name, version, "runtime"))
    return declared


def _parse_go_mod(data: str) -> list[tuple[str, str | None, str]]:
    declared: list[tuple[str, str | None, str]] = []
    in_block = False
    for raw_line in data.splitlines():
        line = raw_line.split("//", 1)[0].strip()
        if not line:
            continue
        if line.startswith("require") and "(" in line:
            in_block = True
            continue
        if in_block and line == ")":
            in_block = False
            continue
        if line.startswith("require"):
            body = line[len("require") :].strip()
        elif in_block:
            body = line
        else:
            continue
        scope = "indirect" if "indirect" in raw_line else "runtime"
        match = _GO_REQUIRE_RE.match(body)
        if match:
            declared.append((match.group(1), match.group(2), scope))
        elif body and body != ")":
            declared.append((body, None, scope))
    return declared


def _parse_cargo(data: str) -> list[tuple[str, str | None, str]]:
    document = tomllib.loads(data)
    declared: list[tuple[str, str | None, str]] = []

    def _collect(block: object, scope: str) -> None:
        if not isinstance(block, dict):
            return
        for name, spec in block.items():
            declared.append((str(name), _clean_version(spec), scope))

    for table, scope in (
        ("dependencies", "runtime"),
        ("dev-dependencies", "development"),
        ("build-dependencies", "development"),
    ):
        _collect(document.get(table), scope)

    workspace = document.get("workspace")
    if isinstance(workspace, dict):
        _collect(workspace.get("dependencies"), "runtime")

    targets = document.get("target")
    if isinstance(targets, dict):
        for target in targets.values():
            if isinstance(target, dict):
                _collect(target.get("dependencies"), "runtime")

    return declared


def _parse_manifest(
    kind: str, full_path: str
) -> tuple[list[tuple[str, str | None, str]], str | None]:
    """Return (declarations, error_code). Never raises."""
    data = _read_text(full_path)
    if data is None:
        return [], "manifest_unreadable_or_too_large"
    try:
        if kind == "npm":
            return _parse_npm(data), None
        if kind == "python":
            return _parse_python_project(data), None
        if kind == "poetry-lock":
            return _parse_poetry_lock(data), None
        if kind == "pip":
            return _parse_requirements(data), None
        if kind == "go":
            return _parse_go_mod(data), None
        if kind == "cargo":
            return _parse_cargo(data), None
    except (json.JSONDecodeError, tomllib.TOMLDecodeError):
        return [], "manifest_malformed"
    except (ValueError, TypeError):
        return [], "manifest_unparsable"
    return [], "manifest_unsupported"


def _is_config_file(filename: str) -> bool:
    return filename in CONFIG_NAMES or filename.endswith(CONFIG_EXTENSIONS)


def build_config_graph(repo_path: str) -> CodeGraph:
    graph = CodeGraph()

    discovered: list[tuple[str, str]] = []
    for root, dirs, files in os.walk(repo_path):
        dirs[:] = filter_skip_dirs(dirs)
        for filename in files:
            if not _is_config_file(filename) and _manifest_kind(filename) is None:
                continue
            full_path = os.path.join(root, filename)
            rel_path = os.path.relpath(full_path, repo_path).replace(os.sep, "/")
            discovered.append((rel_path, filename))

    # Deterministic regardless of filesystem enumeration order.
    discovered.sort(key=lambda item: (item[0], item[1]))

    declarations_by_manifest: dict[str, list[tuple[str, str | None, str]]] = {}
    diagnostics: dict[str, str] = {}
    for rel_path, filename in discovered:
        kind = _manifest_kind(filename)
        if kind is None:
            continue
        declared, error = _parse_manifest(kind, os.path.join(repo_path, rel_path))
        declarations_by_manifest[rel_path] = declared
        if error:
            diagnostics[rel_path] = error

    # Dependency nodes, de-duplicated by declared name. The strongest scope and
    # the first declared specifier (in manifest-path order) win, so the result
    # never depends on walk order or on which manifest was read first.
    winners: dict[str, tuple[str, str | None, str, str]] = {}
    for rel_path, _filename in discovered:
        for name, version, scope in declarations_by_manifest.get(rel_path, []):
            name = name.strip()
            if not name:
                continue
            current = winners.get(name)
            if current is None or _SCOPE_RANK.get(scope, 9) < _SCOPE_RANK.get(
                current[2], 9
            ):
                winners[name] = (name, version, scope, rel_path)

    for rel_path, filename in discovered:
        metadata: dict = {"extension": os.path.splitext(filename)[1]}
        declared = declarations_by_manifest.get(rel_path)
        if declared is not None:
            metadata["declared_dependencies"] = len(declared)
        if rel_path in diagnostics:
            metadata["parse_error"] = diagnostics[rel_path]
        graph.nodes.append(
            GraphNode(
                id=f"config:{rel_path}",
                type="config",
                name=filename,
                file_path=rel_path,
                metadata=metadata,
            )
        )

    for name in sorted(winners):
        _name, version, scope, manifest = winners[name]
        graph.nodes.append(
            GraphNode(
                id=f"dep:{name}",
                type="dependency",
                name=name,
                file_path="",
                metadata={
                    "version": version,
                    "scope": scope,
                    "manifest": manifest,
                },
            )
        )

    seen_edges: set[tuple[str, str]] = set()
    for rel_path, _filename in discovered:
        config_id = f"config:{rel_path}"
        names = sorted(
            {
                name.strip()
                for name, _version, _scope in declarations_by_manifest.get(
                    rel_path, []
                )
                if name.strip()
            }
        )
        for name in names:
            key = (config_id, f"dep:{name}")
            if key in seen_edges:
                continue
            seen_edges.add(key)
            graph.edges.append(
                GraphEdge(source=config_id, target=f"dep:{name}", type="declares")
            )

    return graph
