import logging

from app.indexing.models import RepositoryIndex
from app.retrieval.models import RetrievedContext
from app.retrieval.ranking.base_scorer import BaseScorer
from app.retrieval.ranking.normalizer import ScoreNormalizer
from app.retrieval.ranking.scorers.change_frequency import ChangeFrequencyScorer
from app.retrieval.ranking.scorers.dependency_weight import DependencyWeightScorer
from app.retrieval.ranking.scorers.file_importance import FileImportanceScorer
from app.retrieval.ranking.scorers.graph_distance import GraphDistanceScorer
from app.retrieval.ranking.scorers.security_impact import SecurityImpactScorer
from app.retrieval.ranking.scorers.test_coverage import TestCoverageScorer

logger = logging.getLogger(__name__)


class RankingEngine:
    def __init__(self):
        self._scorers: list[BaseScorer] = []
        self._normalizer = ScoreNormalizer(method="min_max")

    def register_scorer(self, scorer: BaseScorer) -> None:
        self._scorers.append(scorer)
        logger.info(f"Registered scorer: {scorer.name} (weight={scorer.weight})")

    def set_normalizer(self, method: str) -> None:
        self._normalizer = ScoreNormalizer(method)

    async def rank(
        self,
        contexts: list[RetrievedContext],
        index: RepositoryIndex | None = None,
    ) -> list[RetrievedContext]:
        """Score and order ``contexts`` without destroying retriever evidence.

        Ranking is advisory: it decides *order*, never *existence*. Batch 2C.1
        stopped overwriting :attr:`RetrievedContext.relevance_score`, which the
        producing retriever set from what it actually knew (``0.85`` for a
        ``test_graph`` hit, ``1.0`` for a changed file, ``0.65`` for a
        security-path hit). The combined ranking score is now recorded beside
        it in ``metadata["ranking"]``, so a consumer can use either and the
        ordering is decided by the combined score.

        Ordering is deterministic: combined score descending, then the original
        relevance, then the repository-relative path, then the source. Repeated
        calls over the same contexts therefore return the same order and leave
        ``relevance_score`` untouched.
        """
        if not contexts:
            return []

        if not self._scorers:
            logger.warning("No scorers registered; returning contexts unranked")
            return sorted(contexts, key=_tie_break_key)

        scored: list[tuple[float, RetrievedContext]] = []
        for ctx in contexts:
            combined = 0.0
            total_weight = 0.0
            scores: dict[str, float] = {}

            for scorer in self._scorers:
                s = await scorer.safe_score(ctx, index)
                normalized = self._normalizer.normalize(s)
                scores[scorer.name] = normalized
                combined += normalized * scorer.weight
                total_weight += scorer.weight

            final = (combined / total_weight) if total_weight > 0 else 0.5
            # ``relevance_score`` belongs to the retriever and is left alone;
            # the combined score lives in its own serialisable metadata entry.
            ctx.metadata["ranking"] = {
                "combined": round(float(final), 6),
                "source_relevance": float(ctx.relevance_score),
                "scores": dict(sorted(scores.items())),
            }
            # Kept for the existing contract: per-scorer normalised scores were
            # published here before Batch 2C.1 and consumers may read them.
            ctx.metadata["ranking_scores"] = dict(sorted(scores.items()))
            scored.append((final, ctx))

        ranked = [ctx for _score, ctx in sorted(scored, key=_ranked_key)]

        for i, ctx in enumerate(ranked):
            ctx.rank_position = i

        if ranked:
            logger.debug(
                f"RankingEngine: ranked {len(ranked)} contexts "
                f"(top combined={_combined(ranked[0]):.2f}, "
                f"bottom combined={_combined(ranked[-1]):.2f})"
            )

        return ranked


def _combined(ctx: RetrievedContext) -> float:
    """The combined ranking score recorded for ``ctx`` (never negative)."""
    ranking = ctx.metadata.get("ranking") if isinstance(ctx.metadata, dict) else None
    if isinstance(ranking, dict):
        try:
            return float(ranking.get("combined") or 0.0)
        except (TypeError, ValueError):
            return 0.0
    return 0.0


def _path_key(ctx: RetrievedContext) -> str:
    return str(getattr(ctx, "file_path", "") or "").replace("\\", "/")


def _tie_break_key(ctx: RetrievedContext) -> tuple[float, str, str]:
    """Deterministic last resort: relevance, then path, then source."""
    return (
        -float(getattr(ctx, "relevance_score", 0.0) or 0.0),
        _path_key(ctx),
        str(getattr(ctx, "source", "") or ""),
    )


def _ranked_key(
    item: tuple[float, RetrievedContext],
) -> tuple[float, float, str, str]:
    """Combined score first, then the retriever's own signal, then stable ties."""
    score, ctx = item
    return (
        -float(score),
        -float(getattr(ctx, "relevance_score", 0.0) or 0.0),
        _path_key(ctx),
        str(getattr(ctx, "source", "") or ""),
    )


ranking_engine = RankingEngine()
ranking_engine.register_scorer(GraphDistanceScorer())
ranking_engine.register_scorer(FileImportanceScorer())
ranking_engine.register_scorer(DependencyWeightScorer())
ranking_engine.register_scorer(ChangeFrequencyScorer())
ranking_engine.register_scorer(SecurityImpactScorer())
ranking_engine.register_scorer(TestCoverageScorer())
