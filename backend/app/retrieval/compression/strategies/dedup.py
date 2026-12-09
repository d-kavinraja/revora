import hashlib
import logging
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

from app.retrieval.compression.base_strategy import BaseCompressionStrategy
from app.retrieval.models import RetrievedContext

logger = logging.getLogger(__name__)


class DedupStrategy(BaseCompressionStrategy):
    """Drop a context that duplicates one already seen **in this invocation**.

    The strategy is registered once on a process-wide compression engine, so
    any state it holds outlives the retrieval that produced it. Batch 2C.1
    holds the seen-set in a :class:`~contextvars.ContextVar` scoped by
    :meth:`run`, and the engine enters one :meth:`run` per compression. The
    set therefore starts empty for every call, without any caller having to
    remember :meth:`reset`, and without a lock: each invocation gets its own
    context value, so concurrent compressions cannot see each other's hashes.

    :meth:`reset` is kept for interface compatibility and clears only the
    current invocation.
    """

    def __init__(self):
        self._seen_hashes: ContextVar[frozenset[str]] = ContextVar(
            f"dedup_seen_{id(self)}", default=frozenset()
        )

    @property
    def name(self) -> str:
        return "dedup"

    @contextmanager
    def run(self) -> Iterator[None]:
        """Give one compression invocation a private, empty seen-set."""
        token = self._seen_hashes.set(frozenset())
        try:
            yield
        finally:
            self._seen_hashes.reset(token)

    async def compress(
        self,
        context: RetrievedContext,
        max_tokens: int,
    ) -> RetrievedContext | None:
        content_hash = hashlib.sha256(context.content.encode()).hexdigest()[:32]
        path_normalized = context.file_path.replace("\\", "/").lower()
        path_hash = hashlib.sha256(path_normalized.encode()).hexdigest()[:16]
        # Distinct prefixes keep a 32-hex content hash from ever colliding with
        # a 16-hex path hash; the two identify different things.
        keys = (f"content:{content_hash}", f"path:{path_hash}")

        seen = self._seen_hashes.get()
        if any(key in seen for key in keys):
            return None

        self._seen_hashes.set(seen | set(keys))
        return context

    def reset(self) -> None:
        self._seen_hashes.set(frozenset())
