import hashlib
from dataclasses import dataclass, field


@dataclass
class RetrievedContext:
    file_path: str
    content: str
    relevance_score: float
    source: str
    metadata: dict = field(default_factory=dict)
    compressed: bool = False
    original_tokens: int = 0
    rank_position: int = 999

    def to_dict(self) -> dict:
        return {
            "file_path": self.file_path,
            "content": self.content[:500],
            "relevance_score": self.relevance_score,
            "source": self.source,
            "metadata": self.metadata,
            "compressed": self.compressed,
            "original_tokens": self.original_tokens,
        }

    def to_cache_dict(self) -> dict:
        return {
            "file_path": self.file_path,
            "content": self.content,
            "relevance_score": self.relevance_score,
            "source": self.source,
            "metadata": self.metadata,
            "compressed": self.compressed,
            "original_tokens": self.original_tokens,
            "rank_position": self.rank_position,
        }

    @classmethod
    def from_cache_dict(cls, data: dict) -> "RetrievedContext":
        return cls(
            file_path=str(data.get("file_path", "")),
            content=str(data.get("content", "")),
            relevance_score=float(data.get("relevance_score", 0.0) or 0.0),
            source=str(data.get("source", "")),
            metadata=dict(data.get("metadata") or {}),
            compressed=bool(data.get("compressed", False)),
            original_tokens=int(data.get("original_tokens", 0) or 0),
            rank_position=(
                int(data["rank_position"])
                if data.get("rank_position") is not None
                else 999
            ),
        )

    @property
    def content_hash(self) -> str:
        return hashlib.sha256(self.content.encode()).hexdigest()[:16]


@dataclass
class RetrievalResult:
    changed_files: list[RetrievedContext] = field(default_factory=list)
    related_files: list[RetrievedContext] = field(default_factory=list)
    test_files: list[RetrievedContext] = field(default_factory=list)
    config_files: list[RetrievedContext] = field(default_factory=list)
    api_endpoints: list[RetrievedContext] = field(default_factory=list)
    db_schemas: list[RetrievedContext] = field(default_factory=list)
    security_context: list[RetrievedContext] = field(default_factory=list)
    impact_context: list[RetrievedContext] = field(default_factory=list)
    historical_context: list[RetrievedContext] = field(default_factory=list)
    rule_context: list[RetrievedContext] = field(default_factory=list)
    documentation_context: list[RetrievedContext] = field(default_factory=list)
    total_tokens: int = 0
    budget_used: float = 0.0
    budget_limit: int = 10000
    retrieval_time_ms: float = 0.0
    cache_hit: bool = False
    fallback_used: str | None = None

    def all_contexts(self) -> list[RetrievedContext]:
        return (
            self.changed_files
            + self.related_files
            + self.test_files
            + self.config_files
            + self.api_endpoints
            + self.db_schemas
            + self.security_context
            + self.impact_context
            + self.historical_context
            + self.rule_context
            + self.documentation_context
        )

    def to_dict(self) -> dict:
        return {
            "changed_files": [c.to_dict() for c in self.changed_files],
            "related_files": [c.to_dict() for c in self.related_files],
            "test_files": [c.to_dict() for c in self.test_files],
            "config_files": [c.to_dict() for c in self.config_files],
            "total_tokens": self.total_tokens,
            "budget_used": self.budget_used,
            "budget_limit": self.budget_limit,
            "retrieval_time_ms": self.retrieval_time_ms,
            "cache_hit": self.cache_hit,
            "fallback_used": self.fallback_used,
        }

    def to_cache_dict(self) -> dict:
        buckets = (
            "changed_files",
            "related_files",
            "test_files",
            "config_files",
            "api_endpoints",
            "db_schemas",
            "security_context",
            "impact_context",
            "historical_context",
            "rule_context",
            "documentation_context",
        )
        data = {
            bucket: [ctx.to_cache_dict() for ctx in getattr(self, bucket)]
            for bucket in buckets
        }
        data.update(
            {
                "total_tokens": self.total_tokens,
                "budget_used": self.budget_used,
                "budget_limit": self.budget_limit,
                "retrieval_time_ms": self.retrieval_time_ms,
                "cache_hit": self.cache_hit,
                "fallback_used": self.fallback_used,
            }
        )
        return data

    @classmethod
    def from_cache_dict(cls, data: dict) -> "RetrievalResult":
        buckets = (
            "changed_files",
            "related_files",
            "test_files",
            "config_files",
            "api_endpoints",
            "db_schemas",
            "security_context",
            "impact_context",
            "historical_context",
            "rule_context",
            "documentation_context",
        )
        kwargs = {
            bucket: [
                RetrievedContext.from_cache_dict(item)
                for item in (data.get(bucket) or [])
                if isinstance(item, dict)
            ]
            for bucket in buckets
        }
        kwargs.update(
            {
                "total_tokens": int(data.get("total_tokens", 0) or 0),
                "budget_used": float(data.get("budget_used", 0.0) or 0.0),
                "budget_limit": int(data.get("budget_limit", 10000) or 10000),
                "retrieval_time_ms": float(data.get("retrieval_time_ms", 0.0) or 0.0),
                "cache_hit": True,
                "fallback_used": data.get("fallback_used"),
            }
        )
        return cls(**kwargs)


@dataclass
class RetrievalConfig:
    budget: int = 10000
    max_related_files: int = 15
    max_test_files: int = 5
    max_depth: int = 2
    enable_ranking: bool = True
    enable_compression: bool = True
    enable_cache: bool = True
    enable_fallback: bool = True
    enable_graph_traversal: bool = True
    enable_security_context: bool = True
    enable_impact_analysis: bool = True
    enable_historical_context: bool = False
    enable_documentation: bool = True
    enable_similar_code: bool = False
    cache_ttl_seconds: int = 300
    fallback_strategy: str = "graceful"
