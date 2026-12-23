# Adding a review skill or detector

## Teach the reviewer a checklist

Add a definition to `SKILL_DEFINITIONS` in
`backend/app/services/review_skill_registry.py`. Restart the backend to reload
the catalog. Only server code supplies definitions. A repository under review
cannot install a skill or execute a callback.

```python
{
    "id": "schema_review",
    "version": "1.0.0",
    "label": "Schema review",
    "description": "Check compatibility with existing clients.",
    "focus": ["API"],
    "criteria": ["Compare required fields with existing clients."],
    "globs": ["schemas/*.json"],
}
```

Use a unique lowercase identifier and a three-part numeric version. Bump the
version when changing behavior. Pick focus values from `CATEGORIES` in
`review_policy_service.py`. Each skill has one to four criteria of at most
240 characters each. Up to eight optional patterns of at most 128 characters
each recommend a skill automatically. Matching uses case-insensitive Python
`fnmatchcase` on normalized repository paths, so `*` also matches directory
separators. A repository can pin skills regardless of path or opt out.

`load_skills` validates entries independently at startup. It logs and skips
invalid entries and keeps the first valid definition of each ID. Unknown IDs
are rejected when saving a repository policy.

Check the skills in `GET /api/v1/repositories/review-policy/catalog`. With
the example above, change `schemas/item.json` in a review with automatic skill
selection. Look for `schema_review@1.0.0` and its criterion in repository
rules and `review_skills.skill_versions.schema_review` in the completed
execution stats. The version records selection even if the prompt's token
budget later trims the rules section.

## Add a deterministic detector

Subclass `BaseDetector` in `backend/app/intelligence/`. Give it a unique
`name` and a `version`, and implement asynchronous `detect(walker)` returning
a `DetectorResult`. Use the shared walker and bound file sizes and work.
Register the instance with `IntelligenceEngine.register_detector` before
analysis or add it to the built-in list in the engine constructor. Map the
result in `_build_result` if it needs a new intelligence field. The engine
calls `safe_detect` so failed detection does not cancel sibling detectors.
Test success, irrelevant input and failure in an isolated repository.

From `backend/`, run `pytest tests/test_review_skill_registry.py
tests/test_review_skill_selection.py` and the full backend checks in
[Testing](testing.md).
