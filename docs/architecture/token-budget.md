# Token Budget Engine (consolidated)

This page has been consolidated into [context-engine.md](context-engine.md).

The old `create_config(max_tokens=..., presets=..., allocation=...)` example is
not the current API. Use `get_budget()`, `set_custom_allocation()`,
`estimate_tokens()`, and `truncate_to_budget()` as documented there.
