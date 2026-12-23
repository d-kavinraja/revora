import logging
import os
from collections import defaultdict, deque

from app.indexing.models import RepositoryIndex
from app.retrieval.models import RetrievalConfig, RetrievalResult, RetrievedContext
from app.retrieval.retrievers.base_retriever import BaseRetriever

logger = logging.getLogger(__name__)


class CallGraphRetriever(BaseRetriever):
    @property
    def name(self) -> str:
        return "call_graph_retriever"

    @staticmethod
    def _norm(path: str | None) -> str:
        value = str(path or "").strip().replace("\\", "/")
        while value.startswith("./"):
            value = value[2:]
        return value

    @staticmethod
    def _node_path(node) -> str | None:
        if node is None:
            return None
        if getattr(node, "type", "") == "file" and str(node.id).startswith("file:"):
            return str(node.id)[5:]
        file_path = getattr(node, "file_path", None)
        if file_path:
            return str(file_path)
        raw_id = str(getattr(node, "id", ""))
        if raw_id.startswith("file:"):
            return raw_id[5:]
        return None

    async def retrieve(
        self,
        config: RetrievalConfig,
        result: RetrievalResult,
    ) -> list[RetrievedContext]:
        index: RepositoryIndex | None = getattr(result, "_index", None)
        repo_path = getattr(result, "_repo_path", ".")
        changed_files = [
            self._norm(path) for path in (getattr(result, "_changed_file_paths", []) or [])
        ]
        if index is None:
            return []
        graph = getattr(index, "call_graph", None)
        if graph is None:
            return []

        nodes = {str(node.id): node for node in (getattr(graph, "nodes", []) or [])}
        edges = list(getattr(graph, "edges", []) or [])
        outgoing: dict[str, list] = defaultdict(list)
        incoming: dict[str, list] = defaultdict(list)
        for edge in edges:
            outgoing[str(edge.source)].append(edge)
            incoming[str(edge.target)].append(edge)

        # Function/class nodes defined in each file, used for reverse caller lookup.
        changed_file_set = set(changed_files)
        changed_paths_norm = changed_file_set
        contexts: list[RetrievedContext] = []
        visited: set[str] = set()

        def _call_targets(source_id: str) -> list[tuple[str, int]]:
            found: list[tuple[str, int]] = []
            frontier = deque([(source_id, 0)])
            seen_local = {source_id}
            max_depth = max(1, min(int(getattr(config, "max_depth", 2) or 2), 3))
            while frontier:
                current, depth = frontier.popleft()
                if depth >= max_depth:
                    continue
                for edge in outgoing.get(current, []):
                    if str(getattr(edge, "type", "")).lower() not in {
                        "calls",
                        "call",
                        "imports",
                        "references",
                    }:
                        continue
                    target = str(edge.target)
                    if target in seen_local:
                        continue
                    seen_local.add(target)
                    node = nodes.get(target)
                    path = self._node_path(node)
                    if path:
                        path = self._norm(path)
                        if path != self._norm(source_id.replace("file:", "", 1)):
                            found.append((path, depth + 1))
                        # A function node has no outgoing edges in the current
                        # graph; continue from its file node to find depth-2
                        # callees.
                        file_node_id = f"file:{path}"
                        if file_node_id not in seen_local and file_node_id != target:
                            seen_local.add(file_node_id)
                            frontier.append((file_node_id, depth + 1))
                    elif node is not None:
                        frontier.append((target, depth + 1))
            return found

        for changed_file in changed_files:
            file_id = f"file:{changed_file}"

            # Forward: files containing functions called by the changed file.
            for target_path, depth in _call_targets(file_id):
                if target_path in changed_paths_norm or target_path in visited:
                    continue
                content = self._read_file(repo_path, target_path, max_lines=150)
                if not content:
                    continue
                visited.add(target_path)
                contexts.append(
                    RetrievedContext(
                        file_path=target_path,
                        content=content,
                        relevance_score=max(0.1, 0.7 - ((depth - 1) * 0.15)),
                        source="call_graph",
                        metadata={"graph_depth": depth, "graph_type": "call"},
                    )
                )

            # Reverse: files whose functions call functions defined in the
            # changed file. Call edges are file -> target function, so look up
            # all function nodes owned by the changed file first.
            callee_ids = {
                node_id
                for node_id, node in nodes.items()
                if self._norm(self._node_path(node) or "") == changed_file
                and getattr(node, "type", "") in {"function", "class"}
            }
            caller_paths: set[str] = set()
            for callee_id in callee_ids:
                for edge in incoming.get(callee_id, []):
                    if str(getattr(edge, "type", "")).lower() not in {"calls", "call"}:
                        continue
                    source_node = nodes.get(str(edge.source))
                    caller_path = self._node_path(source_node)
                    if caller_path:
                        caller_paths.add(self._norm(caller_path))
            # Also honor direct file -> file call edges from legacy graphs.
            for edge in incoming.get(file_id, []):
                caller_path = self._node_path(nodes.get(str(edge.source)))
                if caller_path:
                    caller_paths.add(self._norm(caller_path))

            for caller_path in sorted(caller_paths):
                if caller_path in changed_paths_norm or caller_path in visited:
                    continue
                content = self._read_file(repo_path, caller_path, max_lines=100)
                if content:
                    visited.add(caller_path)
                    contexts.append(
                        RetrievedContext(
                            file_path=caller_path,
                            content=content,
                            relevance_score=0.5,
                            source="call_graph",
                            metadata={"graph_type": "caller"},
                        )
                    )

        return contexts[: config.max_related_files]

    def _read_file(
        self, repo_path: str, file_path: str, max_lines: int = 300
    ) -> str | None:
        full_path = os.path.join(repo_path, file_path)
        try:
            with open(full_path, "r", encoding="utf-8", errors="ignore") as f:
                lines = f.readlines()
            if len(lines) > max_lines:
                return (
                    "".join(lines[:max_lines])
                    + f"\n... [{len(lines) - max_lines} more lines]"
                )
            return "".join(lines)
        except OSError:
            return None
