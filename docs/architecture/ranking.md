# Ranking Engine (consolidated)

This page has been consolidated into [context-engine.md](context-engine.md).

The old `rank(contexts=..., weights=...)` example is not the current API. Use
`register_scorer()` and `await rank(contexts, index=None)` as documented there.
