# Compression Engine (consolidated)

This page has been consolidated into [context-engine.md](context-engine.md).

The old constructor and `compress(context=..., budget=...)` example are not the
current API, and deduplication is SHA-256 based, not MinHash. Use
`CompressionEngine()` + `register_strategy()` and
`await compress(result, total_budget)` as documented there.
