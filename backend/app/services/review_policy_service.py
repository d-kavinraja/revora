"""Review workspace policy catalogue and prompt grounding.

The catalogue is deliberately static: agents and skills are built-in review
lenses, not a second execution runtime. Enabled choices become concise rules
appended to the existing repository-rules prompt section.
"""

from __future__ import annotations

import re
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.workspace import RepositoryReviewPolicy

PERSONAS: list[dict[str, Any]] = [
    {
        "id": "balanced",
        "label": "Balanced reviewer",
        "description": "Weigh correctness, security and maintainability evenly.",
        "focus": ["CORRECTNESS", "SECURITY", "PERFORMANCE"],
    },
    {
        "id": "security",
        "label": "Security reviewer",
        "description": "Lead with exploitability, trust boundaries and data exposure.",
        "focus": ["SECURITY", "DATABASE"],
    },
    {
        "id": "performance",
        "label": "Performance reviewer",
        "description": "Prioritise hot paths, query shape and avoidable work.",
        "focus": ["PERFORMANCE", "DATABASE"],
    },
    {
        "id": "maintainability",
        "label": "Maintainability reviewer",
        "description": "Prioritise clarity, boundaries and long-term change cost.",
        "focus": ["MAINTAINABILITY", "STYLE"],
    },
    {
        "id": "mentor",
        "label": "Mentor reviewer",
        "description": "Explain the why and teach without lowering the bar.",
        "focus": ["CORRECTNESS", "MAINTAINABILITY", "TESTING"],
    },
]

AGENTS: list[dict[str, Any]] = [
    {
        "id": "guardian",
        "label": "Guardian",
        "description": "Checks auth, injection, secrets and unsafe data flow.",
        "focus": ["SECURITY"],
    },
    {
        "id": "architect",
        "label": "Architect",
        "description": "Checks layering, coupling and API contracts.",
        "focus": ["MAINTAINABILITY", "API"],
    },
    {
        "id": "profiler",
        "label": "Profiler",
        "description": "Checks query shape, allocations and hot-path regressions.",
        "focus": ["PERFORMANCE", "DATABASE"],
    },
    {
        "id": "test_engineer",
        "label": "Test engineer",
        "description": "Checks coverage of new branches and failure paths.",
        "focus": ["TESTING"],
    },
    {
        "id": "skeptic",
        "label": "Skeptic",
        "description": "Challenges assumptions and demands concrete evidence.",
        "focus": ["CORRECTNESS"],
    },
]

SKILLS: list[dict[str, Any]] = [
    {
        "id": "security_audit",
        "label": "Security audit",
        "description": "Trace untrusted input to sinks and flag missing controls.",
        "focus": ["SECURITY"],
    },
    {
        "id": "dependency_review",
        "label": "Dependency review",
        "description": "Review new or changed dependencies for supply-chain risk.",
        "focus": ["SECURITY", "MAINTAINABILITY"],
    },
    {
        "id": "api_contract",
        "label": "API contract",
        "description": "Detect breaking response, parameter and schema changes.",
        "focus": ["API"],
    },
    {
        "id": "migration_safety",
        "label": "Migration safety",
        "description": "Check reversibility, locking and data-loss risks.",
        "focus": ["DATABASE"],
    },
    {
        "id": "test_coverage",
        "label": "Test coverage",
        "description": "Require tests for new branches and regression paths.",
        "focus": ["TESTING"],
    },
    {
        "id": "accessibility",
        "label": "Accessibility",
        "description": "Check keyboard, label, contrast and focus regressions.",
        "focus": ["ACCESSIBILITY"],
    },
    {
        "id": "docs_sync",
        "label": "Docs sync",
        "description": "Flag user-facing changes that leave docs stale.",
        "focus": ["DOCUMENTATION"],
    },
]

CATEGORIES = [
    "SECURITY",
    "PERFORMANCE",
    "CORRECTNESS",
    "MAINTAINABILITY",
    "STYLE",
    "TESTING",
    "DOCUMENTATION",
    "RELIABILITY",
    "API",
    "DATABASE",
    "ACCESSIBILITY",
]

STRICTNESS = ["lenient", "standard", "strict"]
PERSONA_IDS = {item["id"] for item in PERSONAS}
AGENT_IDS = {item["id"] for item in AGENTS}
SKILL_IDS = {item["id"] for item in SKILLS}
CATEGORY_SET = set(CATEGORIES)


def _fmt_dt(dt: datetime | None) -> str | None:
    if not dt:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.isoformat()


def catalog() -> dict[str, Any]:
    return {
        "personas": PERSONAS,
        "agents": AGENTS,
        "skills": SKILLS,
        "categories": CATEGORIES,
        "strictness_levels": STRICTNESS,
    }


def default_policy_dict(repo_id: uuid.UUID) -> dict[str, Any]:
    return {
        "repository_id": str(repo_id),
        "persona": "balanced",
        "strictness": "standard",
        "custom_instructions": None,
        "enabled_agents": [],
        "enabled_skills": [],
        "enabled_categories": [],
        "ignore_patterns": [],
        "updated_by": None,
        "created_at": None,
        "updated_at": None,
    }


def policy_dict(policy: RepositoryReviewPolicy) -> dict[str, Any]:
    return {
        "repository_id": str(policy.repo_id),
        "persona": policy.persona,
        "strictness": policy.strictness,
        "custom_instructions": policy.custom_instructions,
        "enabled_agents": list(policy.enabled_agents or []),
        "enabled_skills": list(policy.enabled_skills or []),
        "enabled_categories": list(policy.enabled_categories or []),
        "ignore_patterns": list(policy.ignore_patterns or []),
        "updated_by": str(policy.updated_by) if policy.updated_by else None,
        "created_at": _fmt_dt(policy.created_at),
        "updated_at": _fmt_dt(policy.updated_at),
    }


def _clean_ids(values: list[str] | None, allowed: set[str], label: str) -> list[str]:
    cleaned: list[str] = []
    for value in values or []:
        item = str(value or "").strip()
        if not item:
            continue
        if item not in allowed:
            raise ValueError(f"Unknown review {label}: {item}")
        if item not in cleaned:
            cleaned.append(item)
    return cleaned


def _clean_patterns(values: list[str] | None) -> list[str]:
    cleaned: list[str] = []
    for value in values or []:
        item = str(value or "").strip()
        if not item:
            continue
        if len(item) > 200 or any(ord(ch) < 32 for ch in item):
            raise ValueError("An ignore pattern is invalid.")
        if item not in cleaned:
            cleaned.append(item)
    return cleaned[:50]


def normalize_policy_values(payload: dict[str, Any]) -> dict[str, Any]:
    persona = str(payload.get("persona") or "balanced")
    if persona not in PERSONA_IDS:
        raise ValueError("Unknown review persona.")
    strictness = str(payload.get("strictness") or "standard")
    if strictness not in STRICTNESS:
        raise ValueError("Unknown review strictness.")
    instructions = payload.get("custom_instructions")
    if instructions is not None:
        instructions = str(instructions).strip() or None
        if instructions and len(instructions) > 4000:
            raise ValueError("Custom review instructions are too long.")
    categories = _clean_ids(
        payload.get("enabled_categories"), CATEGORY_SET, "category"
    )
    return {
        "persona": persona,
        "strictness": strictness,
        "custom_instructions": instructions,
        "enabled_agents": _clean_ids(payload.get("enabled_agents"), AGENT_IDS, "agent"),
        "enabled_skills": _clean_ids(payload.get("enabled_skills"), SKILL_IDS, "skill"),
        "enabled_categories": categories,
        "ignore_patterns": _clean_patterns(payload.get("ignore_patterns")),
    }


async def get_policy(
    db: AsyncSession, repo_id: uuid.UUID
) -> RepositoryReviewPolicy | None:
    result = await db.execute(
        select(RepositoryReviewPolicy).where(
            RepositoryReviewPolicy.repo_id == repo_id
        )
    )
    return result.scalars().first()


async def upsert_policy(
    db: AsyncSession,
    repo_id: uuid.UUID,
    payload: dict[str, Any],
    user_id: uuid.UUID,
) -> RepositoryReviewPolicy:
    values = normalize_policy_values(payload)
    policy = await get_policy(db, repo_id)
    if not policy:
        policy = RepositoryReviewPolicy(repo_id=repo_id, **values)
        db.add(policy)
    else:
        for key, value in values.items():
            setattr(policy, key, value)
    policy.updated_by = user_id
    await db.commit()
    await db.refresh(policy)
    return policy


def build_policy_rules(policy: RepositoryReviewPolicy | None) -> list[str]:
    if not policy:
        return []
    rules: list[str] = []
    persona = next((p for p in PERSONAS if p["id"] == policy.persona), None)
    if persona:
        rules.append(
            f"Review persona: {persona['label']}. {persona['description']}"
        )
    strictness = policy.strictness or "standard"
    if strictness == "strict":
        rules.append(
            "Strict review: report every verified correctness, security or data-integrity risk, even at low likelihood."
        )
    elif strictness == "lenient":
        rules.append(
            "Lenient review: report only high-confidence, material issues; omit stylistic nits."
        )
    else:
        rules.append(
            "Standard review: report material verified issues and omit speculative or purely stylistic nits."
        )

    agent_labels = [
        a["label"]
        for a in AGENTS
        if a["id"] in set(policy.enabled_agents or [])
    ]
    if agent_labels:
        rules.append("Apply review agents: " + ", ".join(agent_labels) + ".")
    skill_labels = [
        s["label"]
        for s in SKILLS
        if s["id"] in set(policy.enabled_skills or [])
    ]
    if skill_labels:
        rules.append("Apply review skills: " + ", ".join(skill_labels) + ".")
    if policy.enabled_categories:
        rules.append(
            "Report only these categories: "
            + ", ".join(policy.enabled_categories)
            + "."
        )
    if policy.ignore_patterns:
        rules.append(
            "Do not report findings for paths matching: "
            + ", ".join(policy.ignore_patterns)
            + "."
        )
    if policy.custom_instructions:
        safe = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", policy.custom_instructions)
        rules.append("Repository review instructions: " + safe[:4000])
    return rules
