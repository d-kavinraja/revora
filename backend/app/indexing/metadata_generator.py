import os
from typing import Any

from app.core.constants import SKIP_EXTENSIONS, filter_skip_dirs
from app.indexing.models import RepositoryIndex

#: Bytes read to decide whether a file is text. A NUL byte in the head of a
#: file is the standard cheap binary probe (it is what ``git`` does too).
_BINARY_SNIFF_BYTES = 8192
_READ_CHUNK_BYTES = 65536


def _measure_file(full_path: str) -> tuple[int, int | None]:
    """Return ``(size_bytes, line_count_or_None)`` for one file.

    ``None`` means "not a text file, so it has no meaningful line count". Only
    real source text is counted, which is what keeps ``total_lines`` from being
    inflated by compiled artefacts, images or archives sitting in the tree.
    """
    size = os.path.getsize(full_path)
    with open(full_path, "rb") as fh:
        head = fh.read(_BINARY_SNIFF_BYTES)
        if b"\x00" in head:
            return size, None
        lines = head.count(b"\n")
        last_byte = head[-1:]
        for chunk in iter(lambda: fh.read(_READ_CHUNK_BYTES), b""):
            lines += chunk.count(b"\n")
            if chunk:
                last_byte = chunk[-1:]
    # A trailing fragment without a newline is still a line, matching the
    # previous line-iteration behaviour for text files.
    if last_byte and last_byte != b"\n":
        lines += 1
    return size, lines


def generate_metadata(repo_path: str, index: RepositoryIndex) -> dict[str, Any]:
    metadata: dict[str, Any] = {}

    # File statistics
    total_files = 0
    total_lines = 0
    line_counted_files = 0
    binary_file_count = 0
    total_size = 0
    file_types: dict[str, int] = {}

    for root, dirs, files in os.walk(repo_path):
        dirs[:] = filter_skip_dirs(dirs)
        for f in files:
            total_files += 1
            ext = os.path.splitext(f)[1] or "no_ext"
            file_types[ext] = file_types.get(ext, 0) + 1

            fp = os.path.join(root, f)
            # Extensions already known to be non-source never need a probe.
            if ext.lower() in SKIP_EXTENSIONS:
                binary_file_count += 1
                try:
                    total_size += os.path.getsize(fp)
                except OSError:
                    pass
                continue
            try:
                size, lines = _measure_file(fp)
            except OSError:
                continue
            total_size += size
            if lines is None:
                binary_file_count += 1
            else:
                total_lines += lines
                line_counted_files += 1

    metadata["total_files"] = total_files
    metadata["total_lines"] = total_lines
    #: How many files the line total was measured over. ``total_files`` counts
    #: everything discovered (so the inventory stays honest), while
    #: ``total_lines`` only counts readable text.
    metadata["line_counted_files"] = line_counted_files
    metadata["binary_file_count"] = binary_file_count
    metadata["file_types"] = file_types

    # Graph statistics
    metadata["graph_stats"] = {
        "import_nodes": len(index.import_graph.nodes),
        "import_edges": len(index.import_graph.edges),
        "call_nodes": len(index.call_graph.nodes),
        "call_edges": len(index.call_graph.edges),
        "file_nodes": len(index.file_graph.nodes),
        "api_endpoints": len(
            [n for n in index.api_graph.nodes if n.type == "endpoint"]
        ),
        "db_models": len([n for n in index.db_graph.nodes if n.type == "table"]),
        "config_files": len(
            [n for n in index.config_graph.nodes if n.type == "config"]
        ),
        "test_files": len(
            [n for n in index.test_graph.nodes if n.metadata.get("is_test")]
        ),
    }

    metadata["repository_size_bytes"] = total_size

    return metadata
