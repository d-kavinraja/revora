import logging
import re
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

from app.retrieval.compression.base_strategy import BaseCompressionStrategy
from app.retrieval.models import RetrievedContext

logger = logging.getLogger(__name__)


class SymbolMergeStrategy(BaseCompressionStrategy):
    """Merge duplicate signatures across files in one invocation.

    A ContextVar tracks seen symbols per invocation. reset() clears only
    the current context's state.
    """

    def __init__(self):
        self._seen_symbols: ContextVar[dict[str, str] | None] = ContextVar(
            f"symbol_merge_seen_{id(self)}", default=None
        )

    @property
    def name(self) -> str:
        return "symbol_merge"

    @contextmanager
    def run(self) -> Iterator[None]:
        token = self._seen_symbols.set({})
        try:
            yield
        finally:
            self._seen_symbols.reset(token)

    async def compress(
        self,
        context: RetrievedContext,
        max_tokens: int,
    ) -> RetrievedContext | None:
        content = context.content
        symbols = self._extract_symbols(content)

        if not symbols:
            return context

        seen = self._seen_symbols.get()
        seen = {} if seen is None else seen.copy()
        has_known_symbols = False
        dedup_lines: set[int] = set()
        lines = content.split("\n")

        for sym_name, sym_line in symbols.items():
            if sym_name in seen and seen[sym_name] != context.file_path:
                for line_num in sym_line:
                    dedup_lines.add(line_num)
                has_known_symbols = True
            else:
                seen[sym_name] = context.file_path

        self._seen_symbols.set(seen)
        if not has_known_symbols:
            return context

        new_lines = [line for i, line in enumerate(lines) if i not in dedup_lines]

        if len(new_lines) < len(lines):
            return RetrievedContext(
                file_path=context.file_path,
                content="\n".join(new_lines),
                relevance_score=context.relevance_score,
                source=context.source,
                metadata={
                    **context.metadata,
                    "compressed": True,
                    "compression_strategy": "symbol_merge",
                },
                compressed=True,
                original_tokens=len(lines) // 4,
            )

        return context

    def _extract_symbols(self, content: str) -> dict[str, list[int]]:
        symbols: dict[str, list[int]] = {}
        lines = content.split("\n")

        patterns = [
            (r"^(?:def|class|async def)\s+(\w+)", "python"),
            (r"^(?:export\s+)?(?:function|class|const|let|var)\s+(\w+)", "javascript"),
            (r"^func\s+(\w+)", "go"),
            (r"^(?:public|private|protected)?\s*(?:function|class)\s+(\w+)", "java"),
        ]

        for i, line in enumerate(lines):
            for pattern, _ in patterns:
                m = re.match(pattern, line.strip())
                if m:
                    symbols[m.group(1)] = symbols.get(m.group(1), []) + [i]
                    break

        return symbols

    def reset(self) -> None:
        self._seen_symbols.set(None)
