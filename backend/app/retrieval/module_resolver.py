"""Resolve import edges into first-party file relationships.

The import graph is honest about what it records: ``file:<path> -> module:<name>``,
one edge per imported *module name*. It never invents ``file -> file`` edges,
because a name alone does not identify a file - ``import models`` may be
``app/models.py``, ``src/models/__init__.py`` or a third-party package.

That is also why ``ImportRetriever`` and ``DependencyRetriever`` returned nothing:
both walked the graph and then kept only neighbours whose id starts with
``file:``, which no neighbour of a ``file:`` node ever does.

This module supplies the missing step instead of changing the graph: it maps a
``module:`` name back to the first-party files that declare it, and classifies
every import as first-party, third-party or standard library. Resolution is
purely lexical (path and name arithmetic) - it never imports, executes or
installs anything, and it reads file content only to parse a ``.py`` import line
when the caller already points at a file.
"""

import os
import re
import sys
from collections import deque
from dataclasses import dataclass, field
from pathlib import PurePosixPath

#: ``from <module> import a, b``, captured as the module and its member list.
_FROM_IMPORTS = re.compile(r"^\s*from\s+([\w.]+)\s+import\s+(.+)$", re.MULTILINE)

#: Where a project's own Python packages may start. A module rooted at one of
#: these directories is first-party; anything else is resolved by name only.
#: Only used when the project has no ``pyproject.toml``/``setup.cfg`` layout
#: hint of its own.
DEFAULT_SOURCE_ROOTS: tuple[str, ...] = ("", "src", "app", "lib", "backend")

#: Conservative standard-library classification. ``sys.stdlib_module_names``
#: covers 3.10+, but a repository may be indexed by a different interpreter
#: than the one that built it, so the small always-core set is kept literal.
_CORE_STDLIB: frozenset[str] = frozenset(
    {
        "abc", "argparse", "asyncio", "base64", "bisect", "builtins", "calendar",
        "collections", "concurrent", "contextlib", "copy", "csv", "ctypes",
        "dataclasses", "datetime", "decimal", "difflib", "email", "enum",
        "errno", "fcntl", "fnmatch", "fractions", "functools", "gc", "getpass",
        "glob", "gzip", "hashlib", "heapq", "hmac", "html", "http", "importlib",
        "inspect", "io", "ipaddress", "itertools", "json", "logging", "math",
        "mimetypes", "multiprocessing", "operator", "os", "pathlib", "pickle",
        "platform", "pprint", "queue", "random", "re", "secrets", "selectors",
        "shlex", "shutil", "signal", "socket", "sqlite3", "ssl", "stat",
        "statistics", "string", "struct", "subprocess", "sys", "tempfile",
        "textwrap", "threading", "time", "timeit", "tokenize", "traceback",
        "types", "typing", "unittest", "urllib", "uuid", "venv", "warnings",
        "weakref", "xml", "zipfile", "zlib", "__future__",
    }
)

#: File suffixes that can declare a Python module.
_PY_SUFFIXES: tuple[str, ...] = (".py", ".pyi")

#: Manifest files whose names are evidence a directory is a dependency root.
_MANIFEST_NAMES: frozenset[str] = frozenset(
    {
        "requirements.txt", "pyproject.toml", "setup.py", "setup.cfg",
        "Pipfile", "poetry.lock", "package.json", "go.mod",
    }
)


def _norm(path: str | None) -> str:
    """Repository-relative POSIX path, without a leading ``./``."""
    text = str(path or "").replace("\\", "/").strip()
    while text.startswith("./"):
        text = text[2:]
    return text


def strip_prefix(node_id: str, prefix: str) -> str:
    """Return the path/name part of ``<prefix>:<value>`` nodes."""
    return node_id.removeprefix(prefix + ":")


@dataclass(frozen=True)
class ImportTarget:
    """One resolved import: what was imported and where it leads."""

    #: The module name exactly as the graph records it (``app.services.x``).
    module: str
    #: ``first_party``, ``standard_library`` or ``third_party``.
    kind: str
    #: First-party files that declare this module, repository-relative.
    files: tuple[str, ...] = ()

    @property
    def is_first_party(self) -> bool:
        return self.kind == "first_party" and bool(self.files)


@dataclass
class ModuleIndex:
    """Lexical name -> first-party file mapping built from one repository index.

    Building is O(files + edges) and happens once per retrieval call, never per
    retriever, so the twelve retrievers do not each re-walk the graph.
    """

    #: ``module name`` -> declaring files, sorted.
    files_by_module: dict[str, tuple[str, ...]] = field(default_factory=dict)
    #: Every file the import graph knows about, sorted.
    files: tuple[str, ...] = ()
    #: Every module name the import graph records, sorted.
    modules: tuple[str, ...] = ()
    #: Directory prefixes that own at least one manifest file.
    manifest_dirs: frozenset[str] = frozenset()
    #: Directories that may hold the repository itself, tried in order.
    repo_roots: tuple[str, ...] = ()

    # -- classification ----------------------------------------------------

    def classify(self, module: str) -> str:
        """Classify one module name without touching the filesystem."""
        name = str(module or "").strip()
        if not name:
            return "third_party"
        if name in self.files_by_module:
            return "first_party"
        # A first-party module may only partially match when it is imported by
        # name from inside its own package (``import services.evidence``), so
        # a dotted name is retried against every suffix anchored at a package.
        root = name.split(".", 1)[0]
        if root in self.files_by_module:
            return "first_party"
        if root in _CORE_STDLIB or root in getattr(sys, "stdlib_module_names", ()):
            return "standard_library"
        return "third_party"

    def resolve(self, module: str) -> ImportTarget:
        """Resolve one module name to the files that declare it."""
        name = str(module or "").strip()
        kind = self.classify(name)
        candidates: tuple[str, ...] = ()
        if kind == "first_party":
            candidates = self.files_by_module.get(name) or self._suffix_match(name)
        return ImportTarget(module=name, kind=kind, files=candidates)

    def _suffix_match(self, name: str) -> tuple[str, ...]:
        """Best first-party match for a partially-qualified module name.

        ``services.evidence`` inside ``app/`` is declared by
        ``app/services/evidence.py``. Longest matching suffix wins, then the
        path order, so the choice is stable across enumeration order.
        """
        parts = name.split(".")
        for start in range(len(parts)):
            suffix = ".".join(parts[start:])
            found = self.files_by_module.get(suffix)
            if found:
                return found
        return ()


def _module_names_for(rel_path: str) -> tuple[str, ...]:
    """Every dotted name a Python file could be imported by.

    ``app/services/evidence.py`` -> ``app.services.evidence``; its parent
    packages are included so ``import app.services`` resolves to the package
    even when only a module file was indexed.
    """
    posix = PurePosixPath(rel_path)
    if posix.suffix.lower() not in _PY_SUFFIXES:
        return ()
    parts = list(posix.with_suffix("").parts)
    if not parts:
        return ()
    if parts[-1] == "__init__":
        parts = parts[:-1]
        if not parts:
            return ()
    # A file is importable by its full dotted path, and by the same path minus
    # the directories above its top-level package (``src/app/x.py`` answers
    # ``app.x``). Intermediate truncations would let one file answer several
    # unrelated names, so only those two forms are offered.
    names = [".".join(parts)]
    for start in range(1, len(parts) - 1):
        names.append(".".join(parts[start:]))
    return tuple(dict.fromkeys(names))


def build_module_index(
    import_graph,
    file_graph=None,
    repo_path: str | None = None,
) -> ModuleIndex:
    """Build the name -> file map for one repository index.

    ``import_graph`` supplies the declared names; ``file_graph`` (when present)
    adds files that import nothing themselves, so a leaf module is still
    reachable as an import target.
    """
    files_by_module: dict[str, set[str]] = {}
    modules: set[str] = set()
    files: set[str] = set()
    manifest_dirs: set[str] = set()

    for graph in (import_graph, file_graph):
        if graph is None:
            continue
        for node in list(getattr(graph, "nodes", []) or []):
            if getattr(node, "type", None) == "file":
                path = _norm(getattr(node, "file_path", None))
                if not path:
                    path = _norm(strip_prefix(str(getattr(node, "id", "")), "file"))
                if path:
                    files.add(path)
            elif getattr(node, "type", None) == "module":
                name = str(getattr(node, "name", "") or "").strip()
                if name:
                    modules.add(name)

    for path in sorted(files):
        base = PurePosixPath(path).name
        if base in _MANIFEST_NAMES:
            manifest_dirs.add(str(PurePosixPath(path).parent).lstrip("./").strip("."))
        for name in _module_names_for(path):
            files_by_module.setdefault(name, set()).add(path)
        modules.add(path)

    return ModuleIndex(
        files_by_module={
            name: tuple(sorted(paths)) for name, paths in sorted(files_by_module.items())
        },
        files=tuple(sorted(files)),
        modules=tuple(sorted(modules)),
        manifest_dirs=frozenset(manifest_dirs),
        repo_roots=(os.path.abspath(repo_path),) if repo_path else (),
    )


def imported_targets(index, import_graph) -> dict[str, tuple[ImportTarget, ...]]:
    """``file path`` -> the imports that file declares, deduplicated and ordered.

    The graph records one edge per ``(file, module)`` pair, so this is already a
    set semantically; sorting makes the result independent of graph order.
    """
    by_file: dict[str, set[str]] = {}
    for edge in list(getattr(import_graph, "edges", []) or []):
        # The graph builder uses ``os.path.relpath``, so on Windows its file ids
        # carry backslashes. Normalising here is what makes a resolved path
        # comparable with the seed list the caller supplied.
        source = _norm(strip_prefix(str(getattr(edge, "source", "")), "file"))
        target = strip_prefix(str(getattr(edge, "target", "")), "module")
        if not source or not target:
            continue
        by_file.setdefault(_norm(source), set()).add(target)

    resolved: dict[str, tuple[ImportTarget, ...]] = {}
    for path, names in by_file.items():
        targets: list[ImportTarget] = []
        for name in sorted(names):
            target = index.resolve(name)
            # ``from pkg import repo`` is recorded as an import of ``pkg``, so
            # the member it actually names is recovered from the importing file.
            for member in _member_imports(index, path, name):
                target = index.resolve(member)
            targets.append(target)
        resolved[path] = tuple(targets)
    return resolved


def _member_imports(index, importer: str, module: str) -> tuple[str, ...]:
    """``from <module> import name`` members that are importable modules."""
    source_path = _source_path(importer, index.repo_roots)
    if not source_path:
        return ()
    try:
        with open(source_path, "r", encoding="utf-8", errors="ignore") as handle:
            source = handle.read()
    except OSError:
        return ()
    members: list[str] = []
    for found_module, names in _FROM_IMPORTS.findall(source):
        if found_module.strip() != module:
            continue
        for name in names.split(","):
            cleaned = name.strip().strip("()")
            if not cleaned or cleaned == "*":
                continue
            candidate = f"{module}.{cleaned}"
            if index.files_by_module.get(candidate):
                members.append(candidate)
    return tuple(sorted(set(members)))


def _source_path(importer: str, repo_roots: tuple[str, ...] = ()) -> str:
    """Absolute path for a repository-relative importer path."""
    if not importer:
        return ""
    roots = repo_roots or (os.getcwd(),)
    for base in roots:
        candidate = os.path.join(base, *importer.split("/"))
        if os.path.isfile(candidate):
            return candidate
    return ""


def importing_files(index, import_graph) -> dict[str, tuple[str, ...]]:
    """``first-party file`` -> files that import it (reverse of the resolution).

    This is the direction the impact retriever needs. It is computed once from
    the same lexical map, so forward and reverse views can never disagree.
    """
    targets_by_file = imported_targets(index, import_graph)
    importers: dict[str, set[str]] = {}
    for importer, targets in targets_by_file.items():
        for target in targets:
            if not target.is_first_party:
                continue
            for imported in target.files:
                if imported == importer:
                    continue
                importers.setdefault(imported, set()).add(importer)
    return {path: tuple(sorted(files)) for path, files in sorted(importers.items())}


def transitive_neighbours(
    seeds: list[str],
    adjacency: dict[str, tuple[str, ...]],
    *,
    max_depth: int = 1,
    limit: int = 100,
) -> list[tuple[str, int]]:
    """Breadth-first ``(path, depth)`` neighbours, ordered by depth then path.

    A visited set makes a cycle terminate; sorting makes the result identical
    for any input file order, and the ``limit`` bounds the result.
    """
    seen = {_norm(seed) for seed in seeds}
    queue: deque[tuple[str, int]] = deque((_norm(seed), 0) for seed in sorted(seen))
    found: list[tuple[str, int]] = []
    expanded: set[str] = set()
    while queue:
        current, depth = queue.popleft()
        if depth >= max_depth or current in expanded:
            continue
        expanded.add(current)
        for neighbour in adjacency.get(current, ()):
            if neighbour in seen:
                continue
            seen.add(neighbour)
            found.append((neighbour, depth + 1))
            queue.append((neighbour, depth + 1))
            if len(found) >= limit:
                break
        if len(found) >= limit:
            break
    found.sort(key=lambda item: (item[1], item[0]))
    return found


def parse_python_imports(source: str) -> tuple[str, ...]:
    """Import names declared by one ``.py`` source, for a single file.

    Mirrors ``app.indexing.dependency_graph._parse_python_imports`` so callers
    that already hold the text do not need to reopen the file; the graph stays
    the source of truth for whole-repository traversal.
    """
    names: set[str] = set()
    for line in source.splitlines():
        stripped = line.strip()
        match = re.match(r"^from\s+([\w.]+)\s+import", stripped)
        if match:
            names.add(match.group(1))
            continue
        match = re.match(r"^import\s+([\w.]+)", stripped)
        if match:
            names.add(match.group(1))
    return tuple(sorted(names))


def is_test_file(path: str) -> bool:
    """Whether a path is a test module by location or by name convention."""
    posix = PurePosixPath(_norm(path))
    name = posix.name.lower()
    parents = {part.lower() for part in posix.parts[:-1]}
    if parents & {"tests", "test", "__tests__", "spec", "specs"}:
        return True
    return name.startswith("test_") or name.endswith("_test.py") or ".test." in name


def source_module_stem(path: str) -> str:
    """The bare module stem of a file, used to associate source and tests."""
    posix = PurePosixPath(_norm(path))
    stem = posix.stem
    return "" if stem == "__init__" else stem


def describe_roots(paths: list[str]) -> list[str]:
    """Sorted top-level directories named by a file list (bounded, for logs)."""
    roots = {PurePosixPath(_norm(p)).parts[0] for p in paths if _norm(p)}
    return sorted(root for root in roots if root not in {"."})[:20]


__all__ = [
    "DEFAULT_SOURCE_ROOTS",
    "ImportTarget",
    "ModuleIndex",
    "build_module_index",
    "describe_roots",
    "imported_targets",
    "importing_files",
    "is_test_file",
    "parse_python_imports",
    "source_module_stem",
    "strip_prefix",
    "transitive_neighbours",
]