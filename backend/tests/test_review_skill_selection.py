"""Tests for context-aware review skill selection and pipeline surfacing."""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.services import review_policy_service


def test_catalog_includes_framework_skills():
    catalog = review_policy_service.catalog()
    skill_ids = {entry["id"] for entry in catalog["skills"]}
    assert {
        "fastapi_python",
        "react_nextjs",
        "sqlalchemy_postgres",
        "docker_ci",
    }.issubset(skill_ids)


def test_fastapi_context_recommends_fastapi_skill():
    selection = review_policy_service.select_skills_for_context(
        intelligence_data={
            "languages": [{"name": "Python", "file_count": 10, "percentage": 100.0}],
            "frameworks": [{"name": "FastAPI", "config_file": "requirements.txt"}],
        }
    )

    assert selection.override_applied is False
    assert "fastapi_python" in selection.selected_skills
    assert "api_contract" in selection.selected_skills
    assert "react_nextjs" not in selection.selected_skills
    assert "docker_ci" not in selection.selected_skills
    assert any("FastAPI" in r for r in selection.reasons["fastapi_python"])


def test_react_and_nextjs_context_recommends_react_skill():
    selection = review_policy_service.select_skills_for_context(
        intelligence_data={
            "languages": [
                {"name": "TypeScript (React)", "file_count": 8, "percentage": 80.0}
            ],
            "frameworks": [{"name": "React"}, {"name": "Next.js"}],
        }
    )

    assert "react_nextjs" in selection.selected_skills
    assert "accessibility" in selection.selected_skills
    assert "fastapi_python" not in selection.selected_skills
    assert any("React" in r for r in selection.reasons["react_nextjs"])


def test_sqlalchemy_postgres_and_alembic_context():
    selection = review_policy_service.select_skills_for_context(
        intelligence_data={
            "database": {"type": "postgresql", "orm": "sqlalchemy"},
            "orms": ["sqlalchemy", "alembic"],
        }
    )

    assert "sqlalchemy_postgres" in selection.selected_skills
    assert "migration_safety" in selection.selected_skills
    assert "detected database: postgresql" in selection.reasons["sqlalchemy_postgres"]
    assert "detected ORM: sqlalchemy" in selection.reasons["sqlalchemy_postgres"]
    assert "detected migration tool: alembic" in selection.reasons["migration_safety"]


def test_docker_and_ci_context():
    selection = review_policy_service.select_skills_for_context(
        intelligence_data={
            "build": {"tools": ["vite"], "dockerfile": True, "docker_compose": True},
            "ci": {"provider": "github_actions", "workflows": ["ci.yml"]},
            "ci_providers": ["github_actions"],
        }
    )

    assert selection.selected_skills == ["docker_ci"]
    assert "detected Dockerfile" in selection.reasons["docker_ci"]
    assert "detected docker-compose" in selection.reasons["docker_ci"]
    assert "detected CI provider: github_actions" in selection.reasons["docker_ci"]


def test_changed_files_recommend_relevant_skills_without_intelligence():
    selection = review_policy_service.select_skills_for_context(
        changed_files=[
            "frontend/src/components/Button.tsx",
            "backend/app/api/v1/endpoints/users.py",
            "backend/alembic/versions/001_init.py",
            ".github/workflows/backend-ci.yml",
            "backend/requirements.txt",
            "backend/app/core/auth.py",
        ]
    )

    assert set(selection.selected_skills) == {
        "security_audit",
        "dependency_review",
        "api_contract",
        "migration_safety",
        "accessibility",
        "fastapi_python",
        "react_nextjs",
        "sqlalchemy_postgres",
        "docker_ci",
    }

    dotfile_ci = review_policy_service.select_skills_for_context(
        changed_files=[".gitlab-ci.yml", "./.circleci/config.yml", "Dockerfile"]
    )
    assert dotfile_ci.selected_skills == ["docker_ci"]


def test_plain_script_change_does_not_overselect_framework_skills():
    selection = review_policy_service.select_skills_for_context(
        intelligence_data={"languages": [{"name": "Python"}]},
        changed_files=["scripts/format_notes.py"],
    )

    assert selection.selected_skills == []
    assert selection.reasons == {}


def test_explicit_policy_override_wins_over_context():
    policy = SimpleNamespace(
        persona="security",
        strictness="strict",
        custom_instructions=None,
        enabled_agents=[],
        enabled_skills=["security_audit"],
        enabled_categories=[],
        ignore_patterns=[],
    )
    selection = review_policy_service.select_skills_for_context(
        intelligence_data={"frameworks": [{"name": "FastAPI"}, {"name": "React"}]},
        policy=policy,
    )

    assert selection.override_applied is True
    assert selection.selected_skills == ["security_audit"]
    assert "fastapi_python" in selection.recommended_skills
    assert "react_nextjs" in selection.recommended_skills
    assert selection.reasons == {"security_audit": ["explicit repository policy"]}

    rules = review_policy_service.build_policy_rules(
        policy, skill_selection=selection
    )
    joined = "\n".join(rules)
    assert "Apply review skills: Security audit." in joined
    assert "FastAPI / Python" not in joined
    assert "React / Next.js / TypeScript" not in joined


def _policy_with_skills(skills):
    return SimpleNamespace(
        persona="balanced",
        strictness="standard",
        custom_instructions=None,
        enabled_agents=[],
        enabled_skills=skills,
        enabled_categories=[],
        ignore_patterns=[],
    )


def test_empty_skill_policy_keeps_context_recommendations():
    """``enabled_skills`` defaults to [] in the database, so [] is no opinion."""
    policy = _policy_with_skills([])
    selection = review_policy_service.select_skills_for_context(
        intelligence_data={"frameworks": [{"name": "FastAPI"}]},
        policy=policy,
    )

    assert selection.override_applied is False
    assert "fastapi_python" in selection.selected_skills

    rules = review_policy_service.build_policy_rules(
        policy, skill_selection=selection
    )
    assert any("Apply review skills:" in rule for rule in rules)


def test_skill_opt_out_sentinel_disables_context_skills():
    policy = _policy_with_skills([review_policy_service.SKILL_OPT_OUT])
    selection = review_policy_service.select_skills_for_context(
        intelligence_data={"frameworks": [{"name": "FastAPI"}]},
        policy=policy,
    )

    assert selection.override_applied is True
    assert selection.selected_skills == []
    assert "fastapi_python" in selection.recommended_skills

    rules = review_policy_service.build_policy_rules(
        policy, skill_selection=selection
    )
    assert all("Apply review skills:" not in rule for rule in rules)
    assert (
        "explicit repository policy"
        in review_policy_service.format_skill_selection_message(selection)
    )


def test_pinned_skills_survive_an_opt_out_sentinel():
    policy = _policy_with_skills(
        ["security_audit", review_policy_service.SKILL_OPT_OUT]
    )
    selection = review_policy_service.select_skills_for_context(
        intelligence_data={"frameworks": [{"name": "FastAPI"}]},
        policy=policy,
    )

    assert selection.override_applied is True
    assert selection.selected_skills == ["security_audit"]
    rules = review_policy_service.build_policy_rules(
        policy, skill_selection=selection
    )
    joined = "\n".join(rules)
    assert "Apply review skills: Security audit." in joined
    assert "FastAPI / Python" not in joined


def test_normalize_policy_preserves_skill_opt_out():
    sentinel = review_policy_service.SKILL_OPT_OUT
    values = review_policy_service.normalize_policy_values(
        {
            "persona": "balanced",
            "strictness": "standard",
            "enabled_skills": [sentinel],
        }
    )
    assert values["enabled_skills"] == [sentinel]

    mixed = review_policy_service.normalize_policy_values(
        {
            "persona": "balanced",
            "strictness": "standard",
            "enabled_skills": ["security_audit", sentinel],
        }
    )
    assert mixed["enabled_skills"] == ["security_audit", sentinel]


def test_build_policy_rules_without_policy_includes_selected_skills():
    selection = review_policy_service.select_skills_for_context(
        intelligence_data={"frameworks": [{"name": "FastAPI"}]}
    )

    rules = review_policy_service.build_policy_rules(None, skill_selection=selection)
    assert rules == [
        "Apply review skills: API contract, FastAPI / Python.",
        "Review skill api_contract@1.0.0: Compare required parameters and response fields with existing callers.",
        "Review skill fastapi_python@1.0.0: Check blocking work in async routes and validation at the request boundary.",
    ]
    message = review_policy_service.format_skill_selection_message(selection)
    assert "FastAPI / Python" in message
    assert "detected framework: FastAPI" in message


def test_normalize_policy_accepts_framework_skills():
    values = review_policy_service.normalize_policy_values(
        {
            "persona": "balanced",
            "enabled_skills": [
                "fastapi_python",
                "react_nextjs",
                "sqlalchemy_postgres",
                "docker_ci",
            ],
        }
    )
    assert values["enabled_skills"] == [
        "fastapi_python",
        "react_nextjs",
        "sqlalchemy_postgres",
        "docker_ci",
    ]


@pytest.mark.asyncio
async def test_stage_knowledge_emits_context_skills_and_adds_rules():
    import app.pipeline.orchestrator as orch_mod
    from app.pipeline.orchestrator import ReviewPipeline

    emitter = MagicMock()
    emitter.emit = AsyncMock()
    mock_db = MagicMock()
    mock_db.__aenter__ = AsyncMock(return_value=mock_db)
    mock_db.__aexit__ = AsyncMock(return_value=None)
    mock_repo = SimpleNamespace(id=uuid.uuid4())
    mock_db.get = AsyncMock(return_value=mock_repo)
    review_metrics: dict = {}

    with (
        patch.object(orch_mod, "AsyncSessionLocal", return_value=mock_db),
        patch.object(
            orch_mod.knowledge_store,
            "load_or_generate_conventions",
            new=AsyncMock(return_value="conv"),
        ),
        patch.object(
            orch_mod.knowledge_store,
            "load_rules",
            new=AsyncMock(return_value=["Base rule"]),
        ),
        patch.object(orch_mod, "get_policy", new=AsyncMock(return_value=None)),
    ):
        pipeline = ReviewPipeline()
        conventions, rules, repo_id = await pipeline._stage_knowledge(
            emitter,
            "owner",
            "repo",
            repository_id=mock_repo.id,
            intelligence_data={"frameworks": [{"name": "FastAPI"}]},
            changed_files=["backend/app/api/items.py"],
            review_metrics=review_metrics,
        )

    assert conventions == "conv"
    assert repo_id == mock_repo.id
    assert any("FastAPI / Python" in rule for rule in rules)
    assert review_metrics["review_skills"]["override_applied"] is False
    assert "fastapi_python" in review_metrics["review_skills"]["selected_skills"]

    rule_emit = next(
        call
        for call in emitter.emit.await_args_list
        if call.args[:2] == ("loading_repository_rules", "completed")
    )
    assert "FastAPI / Python" in rule_emit.kwargs["message"]
    assert "fastapi_python" in rule_emit.kwargs["metrics"]["selected_skills"]
    assert rule_emit.kwargs["metrics"]["reasons"]["fastapi_python"]


@pytest.mark.asyncio
async def test_stage_knowledge_respects_explicit_policy_override():
    import app.pipeline.orchestrator as orch_mod
    from app.pipeline.orchestrator import ReviewPipeline

    emitter = MagicMock()
    emitter.emit = AsyncMock()
    mock_db = MagicMock()
    mock_db.__aenter__ = AsyncMock(return_value=mock_db)
    mock_db.__aexit__ = AsyncMock(return_value=None)
    mock_repo = SimpleNamespace(id=uuid.uuid4())
    mock_db.get = AsyncMock(return_value=mock_repo)
    explicit_policy = SimpleNamespace(
        persona="security",
        strictness="strict",
        custom_instructions=None,
        enabled_agents=[],
        enabled_skills=["security_audit"],
        enabled_categories=[],
        ignore_patterns=[],
    )
    review_metrics: dict = {}

    with (
        patch.object(orch_mod, "AsyncSessionLocal", return_value=mock_db),
        patch.object(
            orch_mod.knowledge_store,
            "load_or_generate_conventions",
            new=AsyncMock(return_value=""),
        ),
        patch.object(
            orch_mod.knowledge_store,
            "load_rules",
            new=AsyncMock(return_value=[]),
        ),
        patch.object(
            orch_mod, "get_policy", new=AsyncMock(return_value=explicit_policy)
        ),
    ):
        pipeline = ReviewPipeline()
        _conventions, rules, _repo_id = await pipeline._stage_knowledge(
            emitter,
            "owner",
            "repo",
            repository_id=mock_repo.id,
            intelligence_data={"frameworks": [{"name": "React"}]},
            changed_files=["src/App.tsx"],
            review_metrics=review_metrics,
        )

    joined = "\n".join(rules)
    assert "Apply review skills: Security audit." in joined
    assert "React / Next.js / TypeScript" not in joined
    assert review_metrics["review_skills"]["override_applied"] is True
    assert review_metrics["review_skills"]["selected_skills"] == ["security_audit"]
    assert "react_nextjs" in review_metrics["review_skills"]["recommended_skills"]

    rule_emit = next(
        call
        for call in emitter.emit.await_args_list
        if call.args[:2] == ("loading_repository_rules", "completed")
    )
    assert "policy override" in rule_emit.kwargs["message"]
    assert rule_emit.kwargs["metrics"]["selected_skills"] == ["security_audit"]
    assert rule_emit.kwargs["metrics"]["skill_versions"] == {"security_audit": "1.0.0"}
    assert review_metrics["review_skills"]["skill_versions"] == {"security_audit": "1.0.0"}


@pytest.mark.asyncio
async def test_stage_knowledge_selects_skills_when_repo_not_found():
    import app.pipeline.orchestrator as orch_mod
    from app.pipeline.orchestrator import ReviewPipeline

    emitter = MagicMock()
    emitter.emit = AsyncMock()
    mock_db = MagicMock()
    mock_db.__aenter__ = AsyncMock(return_value=mock_db)
    mock_db.__aexit__ = AsyncMock(return_value=None)
    mock_execute = MagicMock()
    mock_execute.scalars.return_value.first.return_value = None
    mock_db.execute = AsyncMock(return_value=mock_execute)
    review_metrics: dict = {}

    with patch.object(orch_mod, "AsyncSessionLocal", return_value=mock_db):
        pipeline = ReviewPipeline()
        _conventions, rules, repo_id = await pipeline._stage_knowledge(
            emitter,
            "owner",
            "untracked-repo",
            intelligence_data={"frameworks": [{"name": "React"}]},
            changed_files=["src/Page.tsx"],
            review_metrics=review_metrics,
        )

    assert repo_id is None
    assert any("React / Next.js / TypeScript" in rule for rule in rules)
    assert "react_nextjs" in review_metrics["review_skills"]["selected_skills"]
