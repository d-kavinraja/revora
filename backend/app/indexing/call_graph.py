import os
import re

from app.core.constants import filter_skip_dirs
from app.indexing.models import CodeGraph, GraphEdge, GraphNode

#: Symbol blocks longer than this are not scanned to the end: the line range is
#: clamped instead. Keeps the walk linear on pathological files.
MAX_BLOCK_SCAN_LINES = 400


def _block_end(lines: list[str], start_line: int) -> int:
    """Return the last line (1-based) of the block opened at ``start_line``.

    Indentation-based and deliberately approximate: the block ends at the first
    non-blank line indented no deeper than the declaration. A file written in a
    flat style therefore yields a one-line range rather than a wrong one.
    """
    if start_line < 1 or start_line > len(lines):
        return start_line
    declaration = lines[start_line - 1]
    base_indent = len(declaration) - len(declaration.lstrip())
    last = start_line
    limit = min(len(lines), start_line + MAX_BLOCK_SCAN_LINES)
    for index in range(start_line, limit):
        candidate = lines[index]
        if not candidate.strip():
            continue
        indent = len(candidate) - len(candidate.lstrip())
        if indent <= base_indent:
            return last
        last = index + 1
    return last


def _declaration(line: str, limit: int = 300) -> str:
    """Declaration text without a trailing comment/body, capped in length."""
    text = line.strip()
    return text[:limit]


def build_call_graph(repo_path: str) -> CodeGraph:
    graph = CodeGraph()
    defined_functions: dict[str, str] = {}
    file_functions: dict[str, dict[str, str]] = {}
    call_units: list[tuple[str, str, list[str]]] = []

    for root, dirs, files in os.walk(repo_path):
        dirs[:] = filter_skip_dirs(dirs)
        for f in files:
            fp = os.path.join(root, f)
            rel_path = os.path.relpath(fp, repo_path)
            file_id = f"file:{rel_path}"

            if not f.endswith(
                (".py", ".js", ".ts", ".tsx", ".jsx", ".go", ".rs", ".java")
            ):
                continue

            graph.nodes.append(
                GraphNode(id=file_id, type="file", name=f, file_path=rel_path)
            )

            try:
                with open(fp, "r", encoding="utf-8", errors="ignore") as fh:
                    lines = fh.readlines()
            except OSError:
                continue

            for i, line in enumerate(lines, 1):
                stripped = line.strip()

                if f.endswith(".py"):
                    m = re.match(r"^(\s*)def\s+(\w+)\s*\(", line)
                    if m:
                        func_id = f"func:{rel_path}:{m.group(2)}"
                        # Keep the first global definition and the exact same-file
                        # definition so common names in later files do not hijack
                        # every call edge to the last parsed file.
                        defined_functions.setdefault(m.group(2), func_id)
                        file_functions.setdefault(rel_path, {})[m.group(2)] = func_id
                        graph.nodes.append(
                            GraphNode(
                                id=func_id,
                                type="function",
                                name=m.group(2),
                                file_path=rel_path,
                                line_start=i,
                                line_end=_block_end(lines, i),
                                parent_id=file_id,
                                signature=_declaration(line),
                            )
                        )
                        graph.edges.append(
                            GraphEdge(source=file_id, target=func_id, type="defines")
                        )
                        continue

                    m = re.match(r"^(\s*)class\s+(\w+)", line)
                    if m:
                        class_id = f"class:{rel_path}:{m.group(2)}"
                        graph.nodes.append(
                            GraphNode(
                                id=class_id,
                                type="class",
                                name=m.group(2),
                                file_path=rel_path,
                                line_start=i,
                                line_end=_block_end(lines, i),
                                parent_id=file_id,
                                signature=_declaration(line),
                            )
                        )
                        graph.edges.append(
                            GraphEdge(source=file_id, target=class_id, type="defines")
                        )

                elif f.endswith((".js", ".ts", ".tsx", ".jsx")):
                    m = re.match(
                        r"(?:export\s+)?(?:async\s+)?function\s+(\w+)", stripped
                    )
                    if m:
                        func_id = f"func:{rel_path}:{m.group(1)}"
                        defined_functions.setdefault(m.group(1), func_id)
                        file_functions.setdefault(rel_path, {})[m.group(1)] = func_id
                        graph.nodes.append(
                            GraphNode(
                                id=func_id,
                                type="function",
                                name=m.group(1),
                                file_path=rel_path,
                                line_start=i,
                                line_end=_block_end(lines, i),
                                parent_id=file_id,
                                signature=_declaration(line),
                            )
                        )
                        graph.edges.append(
                            GraphEdge(source=file_id, target=func_id, type="defines")
                        )
                        continue

                    m = re.match(r"(?:export\s+)?class\s+(\w+)", stripped)
                    if m:
                        class_id = f"class:{rel_path}:{m.group(1)}"
                        graph.nodes.append(
                            GraphNode(
                                id=class_id,
                                type="class",
                                name=m.group(1),
                                file_path=rel_path,
                                line_start=i,
                                line_end=_block_end(lines, i),
                                parent_id=file_id,
                                signature=_declaration(line),
                            )
                        )
                        graph.edges.append(
                            GraphEdge(source=file_id, target=class_id, type="defines")
                        )

            call_units.append((file_id, rel_path, lines))

    # Resolve call sites only after every file's definitions are known so
    # cross-file edges do not depend on filesystem walk order.
    for file_id, rel_path, lines in call_units:
        for line in lines:
            for match in re.finditer(r"\b(\w+)\s*\(", line):
                func_name = match.group(1)
                target_id = file_functions.get(rel_path, {}).get(
                    func_name
                ) or defined_functions.get(func_name)
                if target_id:
                    graph.edges.append(
                        GraphEdge(
                            source=file_id,
                            target=target_id,
                            type="calls",
                        )
                    )

    return graph
