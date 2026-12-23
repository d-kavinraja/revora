"""Review skills shipped with the server. Never load definitions from reviewed code."""

import logging
from collections.abc import Iterable
from typing import Any

from pydantic import ValidationError

from app.schemas.workspace import ReviewSkill

logger = logging.getLogger(__name__)

SKILL_DEFINITIONS = [
    {
        "id": "security_audit",
        "label": "Security audit",
        "description": "Trace untrusted input to sinks and flag missing controls.",
        "version": "1.0.0",
        "criteria": [
            "Trace each changed input to its first privileged operation and verify authorization there."
        ],
        "focus": ["SECURITY"],
    },
    {
        "id": "dependency_review",
        "label": "Dependency review",
        "description": "Review new or changed dependencies for supply-chain risk.",
        "version": "1.0.0",
        "criteria": [
            "Check the resolved version and whether a new install script runs with access to secrets."
        ],
        "focus": ["SECURITY", "MAINTAINABILITY"],
    },
    {
        "id": "api_contract",
        "label": "API contract",
        "description": "Detect breaking response, parameter and schema changes.",
        "version": "1.0.0",
        "criteria": [
            "Compare required parameters and response fields with existing callers."
        ],
        "focus": ["API"],
    },
    {
        "id": "migration_safety",
        "label": "Migration safety",
        "description": "Check reversibility, locking and data-loss risks.",
        "version": "1.0.0",
        "criteria": [
            "Check that existing rows satisfy new constraints before the migration enforces them."
        ],
        "focus": ["DATABASE"],
    },
    {
        "id": "test_coverage",
        "label": "Test coverage",
        "description": "Require tests for new branches and regression paths.",
        "version": "1.0.0",
        "criteria": [
            "Identify the changed failure path and verify a test observes its outcome."
        ],
        "focus": ["TESTING"],
    },
    {
        "id": "accessibility",
        "label": "Accessibility",
        "description": "Check keyboard, label, contrast and focus regressions.",
        "version": "1.0.0",
        "criteria": [
            "Follow keyboard focus into and out of changed controls, including error states."
        ],
        "focus": ["ACCESSIBILITY"],
    },
    {
        "id": "docs_sync",
        "label": "Docs sync",
        "description": "Flag user-facing changes that leave docs stale.",
        "version": "1.0.0",
        "criteria": [
            "Compare changed defaults and flags with the documented invocation."
        ],
        "focus": ["DOCUMENTATION"],
    },
    {
        "id": "fastapi_python",
        "label": "FastAPI / Python",
        "description": "Check async correctness, Pydantic validation, dependency injection and status codes.",
        "version": "1.0.0",
        "criteria": [
            "Check blocking work in async routes and validation at the request boundary."
        ],
        "focus": ["API", "CORRECTNESS", "SECURITY"],
    },
    {
        "id": "react_nextjs",
        "label": "React / Next.js / TypeScript",
        "description": "Check server/client boundaries, hooks rules, XSS sinks and type safety.",
        "version": "1.0.0",
        "criteria": [
            "Check whether server-only values cross into client props or rendered markup."
        ],
        "focus": ["CORRECTNESS", "SECURITY", "ACCESSIBILITY"],
    },
    {
        "id": "sqlalchemy_postgres",
        "label": "SQLAlchemy / PostgreSQL",
        "description": "Check async session safety, N+1 queries, indexing, transactions and SQL injection.",
        "version": "1.0.0",
        "criteria": [
            "Check transaction rollback on failure and relationship loads inside loops."
        ],
        "focus": ["DATABASE", "PERFORMANCE", "SECURITY"],
    },
    {
        "id": "docker_ci",
        "label": "Docker / CI",
        "description": "Check least-privilege containers, pinned images, secret hygiene and CI permissions.",
        "version": "1.0.0",
        "criteria": [
            "Check the permissions and secret exposure of jobs that process pull requests."
        ],
        "focus": ["SECURITY", "RELIABILITY"],
    },
]


def load_skills(
    definitions: Iterable[object], categories: set[str]
) -> list[dict[str, Any]]:
    """Keep the first valid definition for each id, in registration order."""
    skills = {}
    for index, raw in enumerate(definitions):
        try:
            skill = ReviewSkill.model_validate(raw)
        except ValidationError:
            logger.warning("Invalid review skill at index %d", index)
            continue
        if skill.id in skills or not categories.issuperset(skill.focus):
            logger.warning("Duplicate or unsupported review skill: %s", skill.id)
            continue
        skills[skill.id] = skill.model_dump()
    return list(skills.values())
