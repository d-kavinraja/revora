"""File graph: one node per tracked source file.

The repository index advertises eight graphs; this builder supplies the
``file_graph`` that previously existed only as an empty attribute. It carries
only facts the filesystem already tells us (path, extension, size) - no file
content is read, so adding it costs one directory walk and no extra I/O.

Nodes:  ``file:<relative path>`` of type ``file``.
Edges:  none. This graph is a file inventory; ``module_graph`` already owns the
        directory -> file containment edges.

Inclusion semantics differ from ``metadata.total_files`` on purpose:
``metadata`` counts every discovered non-excluded file (so the inventory size is
honest), while this graph lists only files that are eligible to be *read* as
source (see ``app.core.constants.SKIP_EXTENSIONS``). ``file_graph`` is therefore
always a subset of ``metadata.total_files``, never a superset.
"""

import os

from app.core.constants import SKIP_EXTENSIONS, filter_skip_dirs
from app.indexing.models import CodeGraph, GraphNode


def build_file_graph(repo_path: str) -> CodeGraph:
    graph = CodeGraph()

    for root, dirs, files in os.walk(repo_path):
        dirs[:] = filter_skip_dirs(dirs)
        for name in files:
            rel_path = os.path.relpath(os.path.join(root, name), repo_path)
            rel_path = rel_path.replace(os.sep, "/")
            extension = os.path.splitext(name)[1].lower()
            if extension in SKIP_EXTENSIONS:
                continue

            size_bytes = 0
            try:
                size_bytes = os.path.getsize(os.path.join(root, name))
            except OSError:
                size_bytes = 0

            graph.nodes.append(
                GraphNode(
                    id=f"file:{rel_path}",
                    type="file",
                    name=name,
                    file_path=rel_path,
                    metadata={
                        "extension": extension,
                        "size_bytes": size_bytes,
                        "directory": os.path.dirname(rel_path),
                    },
                )
            )

    return graph
