import asyncio
import hashlib
import logging
import time

from app.cache.redis_cache import redis_cache
from app.indexing.models import RepositoryIndex
from app.retrieval.fallback import retrieval_fallback
from app.retrieval.models import RetrievalConfig, RetrievalResult, RetrievedContext

logger = logging.getLogger(__name__)


class RetrievalEngine:
    def __init__(self, config: RetrievalConfig | None = None):
        self._config = config or RetrievalConfig()
        self._retrievers: list = []
        self._ranking_engine = None
        self._compression_engine = None

    def configure(self, config: RetrievalConfig) -> None:
        self._config = config
        logger.info(
            f"RetrievalEngine configured: budget={config.budget}, "
            f"ranking={config.enable_ranking}, compression={config.enable_compression}, "
            f"cache={config.enable_cache}, fallback={config.enable_fallback}"
        )

    def register_retriever(self, retriever) -> None:
        """Register one retriever, keyed by name.

        Registration is idempotent: registering the same retriever twice keeps a
        single instance (the newest one replaces the older registration) instead
        of appending a duplicate. Before this, importing the initializer twice
        produced 26 retrievers and every context was fetched twice.
        """
        name = str(getattr(retriever, "name", "") or retriever.__class__.__name__)
        for index, existing in enumerate(self._retrievers):
            existing_name = str(
                getattr(existing, "name", "") or existing.__class__.__name__
            )
            if existing_name == name:
                self._retrievers[index] = retriever
                return
        self._retrievers.append(retriever)
        logger.info(f"Registered retriever: {name}")

    @property
    def retriever_names(self) -> tuple[str, ...]:
        """The registered retriever names, in registration order."""
        return tuple(
            str(getattr(item, "name", "") or item.__class__.__name__)
            for item in self._retrievers
        )

    def set_ranking_engine(self, engine) -> None:
        self._ranking_engine = engine

    def set_compression_engine(self, engine) -> None:
        self._compression_engine = engine

    async def retrieve(
        self,
        changed_files: list[str],
        repo_path: str,
        index: RepositoryIndex | None = None,
        diff_content: str | None = None,
        config: RetrievalConfig | None = None,
    ) -> RetrievalResult:
        """Retrieve context for one caller, with an optional per-call config.

        ``config`` overrides the engine's configured defaults for this call only.
        Callers that need different knobs (a capability asking for security
        context while another asks for tests) therefore no longer mutate shared
        state, so one task's configuration can never leak into another task or
        into a concurrent retrieval.
        """
        start = time.time()
        config = config or self._config
        retrieval_fallback.reset()

        logger.info(
            f"Retrieving context for {len(changed_files)} changed files, "
            f"budget={config.budget}"
        )

        result = RetrievalResult()
        result.budget_limit = config.budget

        cache_key = self._build_cache_key(
            repo_path, changed_files, diff_content, config
        )

        if config.enable_cache:
            cached = await self._try_cache(cache_key)
            if cached is not None:
                logger.info(f"Cache hit for {cache_key}")
                return cached

        result._changed_file_paths = changed_files
        result._repo_path = repo_path
        result._index = index
        result._diff_content = diff_content

        if index is not None and config.enable_graph_traversal:
            await self._execute_with_graph(result, index, config)
        else:
            await self._execute_without_graph(result, config)

        if retrieval_fallback.is_failed():
            logger.warning("All retrieval strategies failed, returning minimal result")
            result.fallback_used = "graceful_failure"
        elif retrieval_fallback.current_strategy != "graph_retrieval":
            result.fallback_used = retrieval_fallback.current_strategy

        if (
            config.enable_ranking
            and self._ranking_engine
            and not retrieval_fallback.is_failed()
        ):
            try:
                ranked = await self._ranking_engine.rank(result.all_contexts())
                self._apply_ranked(result, ranked)
            except Exception as e:
                logger.warning(f"Ranking failed: {e}")

        if (
            config.enable_compression
            and self._compression_engine
            and not retrieval_fallback.is_failed()
        ):
            try:
                await self._compression_engine.compress(result, config.budget)
            except Exception as e:
                logger.warning(f"Compression failed: {e}")

        self._calculate_tokens(result)

        if config.enable_cache:
            await self._store_cache(cache_key, result)

        result.retrieval_time_ms = (time.time() - start) * 1000
        logger.info(
            f"Retrieval completed in {result.retrieval_time_ms:.0f}ms — "
            f"{result.total_tokens} tokens, "
            f"fallback={result.fallback_used or 'none'}"
        )

        return result

    async def _execute_with_graph(
        self, result: RetrievalResult, index: RepositoryIndex, config=None
    ) -> None:
        config = config or self._config
        if self._retrievers:
            tasks = []
            for retriever in self._retrievers:
                task = retriever.safe_retrieve(config, result)
                tasks.append(task)

            all_results = await asyncio.gather(*tasks, return_exceptions=True)

            for retriever_results in all_results:
                if isinstance(retriever_results, Exception):
                    logger.warning(f"Retriever raised exception: {retriever_results}")
                    continue
                if not retriever_results:
                    continue
                for ctx in retriever_results:
                    self._assign_to_result(result, ctx)
        else:
            # No retriever is registered. This *is* a fallback, so it is recorded
            # on the result: the previous code fell back silently, and a caller
            # could not tell ranked retrieval from a whole-file read.
            logger.warning(
                "Retrieval engine has no registered retrievers; using the basic fallback"
            )
            result.fallback_used = result.fallback_used or "basic_no_retrievers"
            self._fallback_to_basic(result)

    async def _execute_without_graph(
        self, result: RetrievalResult, config=None
    ) -> None:
        config = config or self._config
        if retrieval_fallback.should_use_graph():
            retrieval_fallback.escalate()

        if (
            retrieval_fallback.should_use_knowledge_base()
            or retrieval_fallback.should_use_static_analysis()
        ):
            self._fallback_to_basic(result)
            retrieval_fallback.escalate()

    def _fallback_to_basic(self, result: RetrievalResult) -> None:
        from app.retrieval.file_retriever import (
            get_related_files_from_calls,
            get_related_files_from_imports,
            get_test_files,
            read_file_content,
        )

        repo_path = getattr(result, "_repo_path", ".")
        index = getattr(result, "_index", None)
        changed_files = getattr(result, "_changed_file_paths", [])

        for fp in changed_files:
            content = read_file_content(repo_path, fp)
            if content:
                result.changed_files.append(
                    RetrievedContext(
                        file_path=fp,
                        content=content,
                        relevance_score=1.0,
                        source="changed_file",
                        metadata={"tokens": len(content) // 4},
                    )
                )

        if index:
            import_related = get_related_files_from_imports(
                changed_files,
                index.import_graph.nodes,
                index.import_graph.edges,
                repo_path,
            )
            call_related = get_related_files_from_calls(
                changed_files,
                index.call_graph.nodes,
                index.call_graph.edges,
                repo_path,
            )
            test_files = get_test_files(
                changed_files,
                index.test_graph.nodes,
                index.test_graph.edges,
                repo_path,
            )
            result.related_files.extend(import_related)
            result.related_files.extend(call_related)
            result.test_files.extend(test_files)

    def _assign_to_result(self, result: RetrievalResult, ctx: RetrievedContext) -> None:
        source_group = ctx.source
        if source_group == "changed_file":
            result.changed_files.append(ctx)
        elif source_group in ("test_graph", "test_file"):
            result.test_files.append(ctx)
        elif source_group == "config":
            result.config_files.append(ctx)
        elif source_group == "api_endpoint":
            result.api_endpoints.append(ctx)
        elif source_group == "db_schema":
            result.db_schemas.append(ctx)
        elif source_group == "security":
            result.security_context.append(ctx)
        elif source_group == "impact":
            result.impact_context.append(ctx)
        elif source_group == "historical":
            result.historical_context.append(ctx)
        elif source_group == "rule":
            result.rule_context.append(ctx)
        elif source_group == "documentation":
            result.documentation_context.append(ctx)
        else:
            result.related_files.append(ctx)

    def _apply_ranked(
        self, result: RetrievalResult, ranked: list[RetrievedContext]
    ) -> None:
        """Re-bucket the ranked contexts, keeping any the ranker did not return.

        Ranking orders contexts; it does not decide which of them exist. A
        ranker that dropped a context (a bug, a filter added later, a partial
        result) must not make it disappear from the retrieval result, so any
        context missing from ``ranked`` is appended behind the ranked ones in
        its original order instead of being silently deleted.
        """
        before = result.all_contexts()
        returned = {id(ctx) for ctx in ranked}
        missing = [ctx for ctx in before if id(ctx) not in returned]
        if missing:
            logger.warning(
                f"Ranking returned {len(ranked)} of {len(before)} contexts; "
                f"keeping {len(missing)} unranked instead of discarding them"
            )
            ranked = [*ranked, *missing]
        result.related_files.clear()
        result.test_files.clear()
        result.api_endpoints.clear()
        result.db_schemas.clear()
        result.security_context.clear()
        result.impact_context.clear()
        result.historical_context.clear()
        result.rule_context.clear()
        result.documentation_context.clear()

        for ctx in ranked:
            self._assign_to_result(result, ctx)

    def _calculate_tokens(self, result: RetrievalResult) -> None:
        total = 0
        for ctx in result.all_contexts():
            total += len(ctx.content) // 4
        result.total_tokens = total
        result.budget_used = round(total / max(result.budget_limit, 1), 2)

    def _build_cache_key(
        self,
        repo_path: str,
        changed_files: list[str],
        diff_content: str | None = None,
        config=None,
    ) -> str:
        effective = config or self._config
        raw = (
            f"{repo_path}:{sorted(changed_files)}:{diff_content or ''}:"
            f"{effective.budget}"
        )
        return f"retrieval:{hashlib.sha256(raw.encode()).hexdigest()[:32]}"

    async def _try_cache(self, key: str) -> RetrievalResult | None:
        cached = await redis_cache.get(key)
        if cached is not None:
            if isinstance(cached, dict):
                try:
                    return RetrievalResult.from_cache_dict(cached)
                except Exception as exc:
                    logger.debug("Invalid retrieval cache entry ignored: %s", exc)
                    return None
            if isinstance(cached, RetrievalResult):
                cached.cache_hit = True
                return cached
        return None

    async def _store_cache(self, key: str, result: RetrievalResult) -> None:
        ttl = self._config.cache_ttl_seconds
        try:
            await redis_cache.set(key, result.to_cache_dict(), ttl)
        except Exception as e:
            logger.debug(f"Failed to cache retrieval result: {e}")


retrieval_engine = RetrievalEngine()
