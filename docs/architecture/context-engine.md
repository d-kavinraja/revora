# Context engine (as built)

The context engine selects the repository context that matters for a change,
orders it, shrinks it, and fits it into a token budget before the prompt builder
runs. It is one pipeline:

```text
retrievers -> fallback chain -> ranking -> compression -> token budget -> RetrievalResult
```

Source modules:

- `backend/app/retrieval/engine.py` — orchestration and cache.
- `backend/app/retrieval/models.py` — `RetrievalConfig`, `RetrievalResult`,
  `RetrievedContext`.
- `backend/app/retrieval/fallback.py` — fallback chain.
- `backend/app/retrieval/retrievers/` — 13 retrievers.
- `backend/app/retrieval/ranking/` — scorers and normalizer.
- `backend/app/retrieval/compression/` — strategies and budget allocator.
- `backend/app/retrieval/token_budget_engine.py` — presets and section budgets.
- `backend/app/cache/` — memory/Redis caches and metrics.

This page replaces the older separate retrieval, ranking, token-budget,
compression, and cache notes, which had drifted from the code.

## Contract

```python
from app.retrieval import RetrievalConfig, retrieval_engine

result = await retrieval_engine.retrieve(
    changed_files=["src/app/main.py"],
    repo_path="/path/to/repo",
    index=repository_index,          # optional
    diff_content=diff_text,           # optional
    config=RetrievalConfig(budget=16000),
)
```

`retrieve` signature (`engine.py`):

```python
async def retrieve(
    changed_files: list[str],
    repo_path: str,
    index: RepositoryIndex | None = None,
    diff_content: str | None = None,
    config: RetrievalConfig | None = None,
) -> RetrievalResult
```

`RetrievalConfig` fields (`models.py`):

| Field | Default | Meaning |
| --- | --- | --- |
| `budget` | `10000` | Total token budget |
| `max_related_files` | `15` | Related-file cap |
| `max_test_files` | `5` | Test-file cap |
| `max_depth` | `2` | Graph traversal depth |
| `enable_ranking` | `True` | Run the ranking engine |
| `enable_compression` | `True` | Run compression |
| `enable_cache` | `True` | Use the retrieval cache |
| `enable_fallback` | `True` | Use the fallback chain |
| `enable_graph_traversal` | `True` | Traverse graphs when an index exists |
| `enable_security_context` | `True` | Include security context |
| `enable_impact_analysis` | `True` | Include impact context |
| `enable_historical_context` | `False` | Include git-history context |
| `enable_documentation` | `True` | Include documentation context |
| `enable_similar_code` | `False` | Include similar-code context |
| `cache_ttl_seconds` | `300` | Retrieval cache TTL |
| `fallback_strategy` | `"graceful"` | Fallback behavior |

There is no `max_tokens`, `presets`, or `allocation` field on `RetrievalConfig`,
and no `repo_id` parameter. Use `budget` and `set_custom_allocation()`.

`RetrievalResult` exposes section lists, not a single `context` string:

`changed_files`, `related_files`, `test_files`, `config_files`,
`api_endpoints`, `db_schemas`, `security_context`, `impact_context`,
`historical_context`, `rule_context`, `documentation_context`, plus
`total_tokens`, `budget_used`, `budget_limit`, `retrieval_time_ms`, `cache_hit`,
`fallback_used`, and `all_contexts()`.

## Retrievers

Registered in `app/retrieval/retrievers/`:

| Retriever | Source | Use |
| --- | --- | --- |
| `ChangedFileRetriever` | Change set | Files modified by the PR/local change |
| `ImportRetriever` | Import graph | Files imported by changed files |
| `DependencyRetriever` | Dependency/import graph | Direct and transitive dependencies |
| `CallGraphRetriever` | Call graph | Callers/callees of changed code (resolves `func:` targets to their owning file and reverse caller edges) |
| `ModuleRetriever` | Module graph | Sibling modules |
| `APIRetriever` | API graph | Affected endpoints |
| `DBRetriever` | DB graph | Models and migrations |
| `SecurityRetriever` | Security signals | Auth/crypto/data paths |
| `ImpactRetriever` | Cross-graph | High-impact files |
| `HistoricalRetriever` | Git history | Frequently co-changed files |
| `DocumentationRetriever` | Docs/knowledge | Related docs and READMEs |
| `TestRetriever` | Test graph | Tests for changed code |
| `RuleRetriever` | Knowledge/rules | Repository conventions |

## Fallback chain

`app/retrieval/fallback.py` tries strategies in order:

```text
graph_retrieval -> knowledge_base -> static_analysis -> pr_diff_only -> graceful_failure
```

A failure narrows context; it does not fail the review. The result records the
strategy used in `fallback_used`.

## Ranking

`app/retrieval/ranking/engine.py`:

```python
engine = RankingEngine()
engine.register_scorer(GraphDistanceScorer())
ranked = await engine.rank(contexts, index=optional_index)
```

- There is no `weights=` argument. Each scorer exposes a `weight` property.
- Default scorer weights (from the classes): graph distance `0.25`, file
  importance `0.20`, dependency weight `0.15`, change frequency `0.10`, security
  impact `0.15`, test coverage `0.10`.
- `ScoreNormalizer` defaults to `min_max`; `sigmoid` and `z_score` are available.
- Ranking is advisory: it decides order, not existence. The original
  `relevance_score` is preserved and the combined score is stored in
  `metadata["ranking"]`.
- To add a scorer, subclass `BaseScorer` (implement `name`, `weight`, `score`)
  and register it; do not edit the engine's internals.

## Compression

`app/retrieval/compression/engine.py`:

```python
engine = CompressionEngine()
engine.register_strategy(DedupStrategy())
result = await engine.compress(retrieval_result, total_budget)
```

- The constructor takes no strategy list; use `register_strategy()`.
- `compress()` mutates the `RetrievalResult` and returns `None`.
- The default singleton registers four strategies: dedup, import prune, symbol
  merge, truncation. `SummarizeStrategy` exists in
  `compression/strategies/summarize.py` but is **not** registered in the default
  chain.
- Dedup uses SHA-256 content/path hashes with a per-invocation scope. It is not
  MinHash.

Strategy order and behavior:

| Strategy | Effect |
| --- | --- |
| `DedupStrategy` | Removes duplicate content/path contexts |
| `ImportPruneStrategy` | Prunes import noise while preserving local imports |
| `SymbolMergeStrategy` | Compacts signatures |
| `TruncationStrategy` | Truncates to the per-file budget |
| `SummarizeStrategy` (optional, not default) | Replaces verbose blocks with summaries |

`BudgetAllocator` (`compression/budget_allocator.py`) distributes the total
budget across sections before strategies run.

## Token budget

`app/retrieval/token_budget_engine.py`:

| Preset | Total tokens |
| --- | --- |
| `4K` | 4,000 |
| `8K` | 8,000 |
| `16K` | 16,000 |
| `32K` | 32,000 |
| `64K` | 64,000 |
| `128K` | 128,000 |

API:

```python
from app.retrieval.token_budget_engine import TokenBudgetEngine

engine = TokenBudgetEngine()
budget = engine.get_budget("16K")
engine.set_custom_allocation("CUSTOM", {"changed_files": 4000, "related_context": 5000})
tokens = engine.estimate_tokens(text)
trimmed = engine.truncate_to_budget(text, max_tokens=4000)
```

There is no `create_config()` method. `TokenBudget` exposes `remaining`,
`can_allocate()`, `allocate()`, and `reset()`.

Section keys grow with the preset: `system`, `repo_summary`, `architecture`,
`rules`, `changed_files`, `related_context`, `static_analysis`,
`output_buffer`, then `tests`, `dependencies`, `impact_analysis`,
`historical_context`, `security_context`, and `documentation` at larger budgets.
Read `DEFAULT_ALLOCATIONS` for exact per-preset values.

## Caching

`app/cache/` contains:

| Class | Backend | Purpose |
| --- | --- | --- |
| `MemoryCache` | In-process LRU | Single-process hot cache |
| `RedisCache` | Redis (optional) | Shared cache |
| `GraphCache` | Memory + optional Redis | Graph traversal results |
| `RetrievalCache` | Memory + optional Redis | Final retrieval result by key |
| `CacheMetrics` | In-process counters | Hits, misses, ratio, evictions |

There is **no** `create_cache()` factory and **no** `KnowledgeCache` class. The
retrieval engine selects memory or Redis through its own cache wiring; Redis is
optional. Read `app/cache/base_cache.py` (`BaseCache`, `CacheHit`) before adding
a layer.

## Tests

```bash
cd backend
python -m pytest tests/test_retrieval_engine.py -q
python -m pytest tests/test_ranking_engine.py -q
python -m pytest tests/test_compression_engine.py -q
python -m pytest tests/test_token_budget.py -q
python -m pytest tests/test_cache.py -q
```

## Historical notes

The old pages `context-retrieval.md`, `ranking.md`, `token-budget.md`,
`compression.md`, and `cache-strategy.md` are kept as redirects only. Their
examples used APIs that do not exist (`RetrievalConfig(max_tokens=...)`,
`create_config()`, `CompressionEngine(strategies=...)`, `create_cache()`,
`KnowledgeCache`, MinHash). Do not copy from them.
