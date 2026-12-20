"""Review workspace policy catalogue, context skill selection, and prompt grounding.

Built-in agents and skills are review lenses, not a second execution runtime.
When a repository has no explicit skill policy override, context signals from
repository intelligence and changed files recommend relevant skills. Active
choices become concise rules appended to the repository-rules prompt section.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import PurePosixPath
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
    {
        "id": "fastapi_python",
        "label": "FastAPI / Python",
        "description": "Check async correctness, Pydantic validation, dependency injection and status codes.",
        "focus": ["API", "CORRECTNESS", "SECURITY"],
    },
    {
        "id": "react_nextjs",
        "label": "React / Next.js / TypeScript",
        "description": "Check server/client boundaries, hooks rules, XSS sinks and type safety.",
        "focus": ["CORRECTNESS", "SECURITY", "ACCESSIBILITY"],
    },
    {
        "id": "sqlalchemy_postgres",
        "label": "SQLAlchemy / PostgreSQL",
        "description": "Check async session safety, N+1 queries, indexing, transactions and SQL injection.",
        "focus": ["DATABASE", "PERFORMANCE", "SECURITY"],
    },
    {
        "id": "docker_ci",
        "label": "Docker / CI",
        "description": "Check least-privilege containers, pinned images, secret hygiene and CI permissions.",
        "focus": ["SECURITY", "RELIABILITY"],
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
# Sentinel stored in ``enabled_skills`` when a repository turns off context
# recommendations without pinning any skill. An empty list is the database
# default and means "no explicit skill choice", so context skills still apply.
SKILL_OPT_OUT = "__no_skills__"
SKILL_LABELS = {item["id"]: item["label"] for item in SKILLS}
CATEGORY_SET = set(CATEGORIES)

_FRAMEWORK_SKILL_MAP: dict[str, list[tuple[str, str]]] = {
    "fastapi": [("fastapi_python", "framework"), ("api_contract", "API framework")],
    "starlette": [("fastapi_python", "framework"), ("api_contract", "API framework")],
    "react": [("react_nextjs", "framework"), ("accessibility", "UI framework")],
    "next.js": [("react_nextjs", "framework"), ("accessibility", "UI framework")],
    "nextjs": [("react_nextjs", "framework"), ("accessibility", "UI framework")],
    "vue.js": [("accessibility", "UI framework")],
    "vue": [("accessibility", "UI framework")],
    "nuxt": [("accessibility", "UI framework")],
    "svelte": [("accessibility", "UI framework")],
    "angular": [("accessibility", "UI framework")],
    "remix": [("accessibility", "UI framework")],
    "django": [("api_contract", "API framework")],
    "flask": [("api_contract", "API framework")],
    "express.js": [("api_contract", "API framework")],
    "express": [("api_contract", "API framework")],
    "fastify": [("api_contract", "API framework")],
    "nestjs": [("api_contract", "API framework")],
    "gin": [("api_contract", "API framework")],
    "echo": [("api_contract", "API framework")],
    "fiber": [("api_contract", "API framework")],
    "chi": [("api_contract", "API framework")],
    "spring boot": [("api_contract", "API framework")],
    "actix web": [("api_contract", "API framework")],
    "axum": [("api_contract", "API framework")],
    "rocket": [("api_contract", "API framework")],
    "rails": [("api_contract", "API framework")],
}

_API_PATH_SEGMENTS = {"api", "endpoints", "routers", "routes", "schemas"}
_SECURITY_PATH_SEGMENTS = {
    "auth",
    "security",
    "oauth",
    "jwt",
    "webhook",
    "webhooks",
    "permission",
    "permissions",
    "middleware",
}
_CI_FILENAMES = {
    ".gitlab-ci.yml",
    ".travis.yml",
    "jenkinsfile",
    "azure-pipelines.yml",
    "bitbucket-pipelines.yml",
    ".drone.yml",
}
_DEPENDENCY_FILENAMES = {
    "requirements.txt",
    "requirements-dev.txt",
    "pyproject.toml",
    "poetry.lock",
    "uv.lock",
    "pipfile",
    "pipfile.lock",
    "package.json",
    "package-lock.json",
    "pnpm-lock.yaml",
    "yarn.lock",
    "cargo.toml",
    "cargo.lock",
    "go.mod",
    "go.sum",
    "gemfile",
    "gemfile.lock",
}


@dataclass(frozen=True)
class SkillSelection:
    """Result of resolving context-recommended skills against a repo policy."""

    selected_skills: list[str]
    recommended_skills: list[str]
    reasons: dict[str, list[str]]
    override_applied: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "selected_skills": list(self.selected_skills),
            "recommended_skills": list(self.recommended_skills),
            "reasons": {k: list(v) for k, v in self.reasons.items()},
            "override_applied": self.override_applied,
        }


def _add_reason(reasons: dict[str, list[str]], skill_id: str, reason: str) -> None:
    if skill_id not in SKILL_IDS:
        return
    bucket = reasons.setdefault(skill_id, [])
    if reason not in bucket:
        bucket.append(reason)


def _entry_name(entry: Any) -> str:
    if isinstance(entry, dict):
        return str(entry.get("name") or "").strip()
    return str(entry or "").strip()


def _explicit_policy_skills(
    policy: RepositoryReviewPolicy | None,
) -> list[str] | None:
    """Pinned skills from a repository policy, or None for "no opinion".

    ``enabled_skills`` defaults to an empty list, so an empty list means the
    repository never chose skills and context recommendations may apply. The
    ``SKILL_OPT_OUT`` sentinel records a deliberate opt-out; pinned skills plus
    the sentinel keep the pinned skills and skip context recommendations.
    """
    if policy is None:
        return None
    raw_skills = getattr(policy, "enabled_skills", None)
    if not isinstance(raw_skills, (list, tuple, set)):
        return None
    cleaned: list[str] = []
    opt_out = False
    for value in raw_skills:
        item = str(value or "").strip()
        if item == SKILL_OPT_OUT:
            opt_out = True
        elif item in SKILL_IDS and item not in cleaned:
            cleaned.append(item)
    if cleaned:
        return cleaned
    return [] if opt_out else None


def _recommend_from_intelligence(
    intelligence_data: dict[str, Any], reasons: dict[str, list[str]]
) -> None:
    for entry in intelligence_data.get("frameworks") or []:
        name = _entry_name(entry)
        if not name:
            continue
        for skill_id, kind in _FRAMEWORK_SKILL_MAP.get(name.lower(), []):
            _add_reason(reasons, skill_id, f"detected {kind}: {name}")

    for entry in intelligence_data.get("languages") or []:
        name = _entry_name(entry)
        lowered = name.lower()
        if lowered in {"typescript (react)", "javascript (react)"}:
            _add_reason(reasons, "react_nextjs", f"detected language: {name}")
            _add_reason(reasons, "accessibility", f"detected UI language: {name}")
        elif lowered == "dockerfile":
            _add_reason(reasons, "docker_ci", "detected language: Dockerfile")
        elif lowered == "sql":
            _add_reason(reasons, "sqlalchemy_postgres", "detected language: SQL")

    db_info = intelligence_data.get("database")
    db_types: list[str] = []
    orms: list[str] = []
    if isinstance(db_info, dict):
        if db_info.get("type"):
            db_types.append(str(db_info["type"]).strip().lower())
        if db_info.get("orm"):
            orms.append(str(db_info["orm"]).strip().lower())
    db_types.extend(
        str(item).strip().lower()
        for item in (intelligence_data.get("databases") or [])
        if item
    )
    orms.extend(
        str(item).strip().lower()
        for item in (intelligence_data.get("orms") or [])
        if item
    )
    for db_type in db_types:
        if db_type in {"postgresql", "postgres"}:
            _add_reason(
                reasons, "sqlalchemy_postgres", f"detected database: {db_type}"
            )
    for orm in orms:
        if orm == "sqlalchemy":
            _add_reason(reasons, "sqlalchemy_postgres", "detected ORM: sqlalchemy")
        elif orm == "alembic":
            _add_reason(reasons, "sqlalchemy_postgres", "detected ORM: alembic")
            _add_reason(reasons, "migration_safety", "detected migration tool: alembic")

    build_info = intelligence_data.get("build")
    if isinstance(build_info, dict):
        if build_info.get("dockerfile"):
            _add_reason(reasons, "docker_ci", "detected Dockerfile")
        if build_info.get("docker_compose"):
            _add_reason(reasons, "docker_ci", "detected docker-compose")

    ci_providers: list[str] = []
    ci_info = intelligence_data.get("ci")
    if isinstance(ci_info, dict) and ci_info.get("provider"):
        ci_providers.append(str(ci_info["provider"]).strip())
    ci_providers.extend(
        str(item).strip()
        for item in (intelligence_data.get("ci_providers") or [])
        if item
    )
    for provider in ci_providers:
        _add_reason(reasons, "docker_ci", f"detected CI provider: {provider}")

    security_info = intelligence_data.get("security")
    if isinstance(security_info, dict) and security_info.get("auth_patterns"):
        _add_reason(reasons, "security_audit", "detected auth patterns")


def _recommend_from_changed_files(
    changed_files: Iterable[str], reasons: dict[str, list[str]]
) -> None:
    for raw_path in changed_files:
        norm = str(raw_path or "").replace("\\", "/").strip().lower()
        while norm.startswith("./"):
            norm = norm[2:]
        if not norm:
            continue
        path = PurePosixPath(norm)
        name = path.name
        segments = set(path.parts[:-1])

        if name.endswith((".tsx", ".jsx")):
            _add_reason(reasons, "react_nextjs", "changed React component file")
            _add_reason(reasons, "accessibility", "changed UI component file")

        if name.endswith(".py") and (segments & _API_PATH_SEGMENTS):
            _add_reason(reasons, "fastapi_python", "changed Python API file")
            _add_reason(reasons, "api_contract", "changed API file")

        if (
            name == "dockerfile"
            or name.startswith("dockerfile.")
            or name.endswith(".dockerfile")
            or (
                name.startswith(("docker-compose", "compose."))
                and name.endswith((".yml", ".yaml"))
            )
            or (
                ".github/workflows/" in norm
                and name.endswith((".yml", ".yaml"))
            )
            or norm.endswith(".circleci/config.yml")
            or name in _CI_FILENAMES
        ):
            _add_reason(reasons, "docker_ci", "changed Docker/CI file")

        is_migration = (
            ("alembic/versions/" in norm or "/migrations/" in norm or norm.startswith("migrations/"))
            and name.endswith((".py", ".sql"))
        )
        if is_migration:
            _add_reason(reasons, "migration_safety", "changed migration file")
            _add_reason(
                reasons, "sqlalchemy_postgres", "changed database migration file"
            )
        elif name.endswith(".sql"):
            _add_reason(reasons, "sqlalchemy_postgres", "changed SQL file")
            _add_reason(reasons, "migration_safety", "changed SQL file")

        if name in _DEPENDENCY_FILENAMES or (
            name.startswith("requirements") and name.endswith(".txt")
        ):
            _add_reason(reasons, "dependency_review", "changed dependency manifest")

        if (segments & _SECURITY_PATH_SEGMENTS) or name.startswith(
            ("auth.", "auth_", "security.", "security_")
        ) or name.endswith(("_auth.py", "_auth.ts")):
            _add_reason(reasons, "security_audit", "changed security-sensitive file")


def select_skills_for_context(
    intelligence_data: dict[str, Any] | None = None,
    changed_files: Iterable[str] | None = None,
    policy: RepositoryReviewPolicy | None = None,
) -> SkillSelection:
    """Select review skills from repo context while respecting explicit overrides.

    Pinned ``enabled_skills`` always win over context recommendations. An
    empty list is the database default (the repository never chose skills), so
    recommendations apply; a ``SKILL_OPT_OUT`` entry records a deliberate
    opt-out instead of relying on an empty list.
    """
    recommended_reasons: dict[str, list[str]] = {}
    if isinstance(intelligence_data, dict):
        _recommend_from_intelligence(intelligence_data, recommended_reasons)
    if changed_files:
        _recommend_from_changed_files(changed_files, recommended_reasons)

    recommended_skills = [
        item["id"] for item in SKILLS if item["id"] in recommended_reasons
    ]

    explicit = _explicit_policy_skills(policy)
    if explicit is not None:
        reasons: dict[str, list[str]] = {}
        for skill_id in explicit:
            entry_reasons = ["explicit repository policy"]
            entry_reasons.extend(recommended_reasons.get(skill_id, []))
            reasons[skill_id] = entry_reasons
        return SkillSelection(
            selected_skills=explicit,
            recommended_skills=recommended_skills,
            reasons=reasons,
            override_applied=True,
        )

    return SkillSelection(
        selected_skills=recommended_skills,
        recommended_skills=recommended_skills,
        reasons={sid: list(recommended_reasons[sid]) for sid in recommended_skills},
        override_applied=False,
    )


def format_skill_selection_message(selection: SkillSelection) -> str:
    """Format a concise SSE/log summary of active review skills and reasons."""
    if not selection.selected_skills:
        if selection.override_applied:
            return "No review skills enabled (explicit repository policy)."
        return "No context-specific review skills selected."
    parts: list[str] = []
    for skill_id in selection.selected_skills:
        label = SKILL_LABELS.get(skill_id, skill_id)
        reason_list = selection.reasons.get(skill_id) or []
        if reason_list:
            parts.append(f"{label} ({'; '.join(reason_list)})")
        else:
            parts.append(label)
    prefix = (
        "Selected review skills (policy override): "
        if selection.override_applied
        else "Selected review skills: "
    )
    return prefix + ", ".join(parts)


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
    # ``SKILL_OPT_OUT`` is not a catalogue entry but must survive normalization
    # so an explicit opt-out is persisted verbatim.
    raw_skills = payload.get("enabled_skills")
    has_opt_out = isinstance(raw_skills, (list, tuple, set)) and any(
        str(item or "").strip() == SKILL_OPT_OUT for item in raw_skills
    )
    pinned = (
        [
            item
            for item in raw_skills
            if str(item or "").strip() != SKILL_OPT_OUT
        ]
        if isinstance(raw_skills, (list, tuple, set))
        else raw_skills
    )
    skills = _clean_ids(pinned, SKILL_IDS, "skill")
    if has_opt_out:
        skills = [*skills, SKILL_OPT_OUT]
    return {
        "persona": persona,
        "strictness": strictness,
        "custom_instructions": instructions,
        "enabled_agents": _clean_ids(payload.get("enabled_agents"), AGENT_IDS, "agent"),
        "enabled_skills": skills,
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


def build_policy_rules(
    policy: RepositoryReviewPolicy | None,
    *,
    skill_selection: SkillSelection | None = None,
) -> list[str]:
    rules: list[str] = []
    if policy:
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

    if skill_selection is not None:
        active_skill_ids = set(skill_selection.selected_skills)
    elif policy:
        active_skill_ids = set(policy.enabled_skills or [])
    else:
        active_skill_ids = set()

    skill_labels = [s["label"] for s in SKILLS if s["id"] in active_skill_ids]
    if skill_labels:
        rules.append("Apply review skills: " + ", ".join(skill_labels) + ".")

    if not policy:
        return rules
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
