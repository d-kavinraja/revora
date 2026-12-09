"""Review workspace, policy and feedback API tests."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.models.github import Installation, PullRequest, Repository
from app.models.review import Review
from app.models.verification import ReviewEvidenceModel, VerificationResultModel
from app.services import review_policy_service


async def _seed_review(test_db, mock_user):
    installation = Installation(
        installation_id=987654,
        account_id=987,
        account_login="test-org",
        account_type="Organization",
        user_id=mock_user.id,
        repository_selection="all",
        permissions={},
        events={},
    )
    test_db.add(installation)
    await test_db.flush()
    repo = Repository(
        github_id=987654,
        name="workspace-repo",
        full_name="test-org/workspace-repo",
        is_private=True,
        installation_id=installation.id,
    )
    test_db.add(repo)
    await test_db.flush()
    pr = PullRequest(
        repo_id=repo.id,
        pr_number=7,
        title="Add checkout",
        author="test-org",
        head_sha="b" * 40,
        base_branch="main",
        head_branch="feature",
        status="open",
    )
    test_db.add(pr)
    await test_db.flush()
    review = Review(pr_id=pr.id, status="completed")
    test_db.add(review)
    await test_db.flush()
    finding = VerificationResultModel(
        review_id=review.id,
        finding_id="finding-1",
        fingerprint="f" * 64,
        file_path="backend/app/checkout.py",
        line_number=42,
        category="SECURITY",
        severity="HIGH",
        title="Missing authorization",
        description="The endpoint does not check ownership.",
        suggested_fix="Scope the lookup by user_id.",
        is_verified=True,
        confidence_score=0.92,
    )
    test_db.add(finding)
    await test_db.flush()
    test_db.add(
        ReviewEvidenceModel(
            verification_result_id=finding.id,
            evidence_type="SNIPPET",
            content="order = get_order(order_id)",
            metadata_json={"line": 42},
        )
    )
    await test_db.commit()
    return review, finding


@pytest.mark.asyncio
async def test_findings_and_feedback_round_trip(client, test_db, mock_user):
    review, _finding = await _seed_review(test_db, mock_user)

    response = client.get(f"/api/v1/reviews/{review.id}/findings")
    assert response.status_code == 200, response.text
    findings = response.json()
    assert len(findings) == 1
    assert findings[0]["id"] == "finding-1"
    assert findings[0]["severity"] == "HIGH"
    assert findings[0]["evidence"][0]["evidence_type"] == "SNIPPET"
    assert findings[0]["feedback"] == []

    feedback = client.post(
        f"/api/v1/reviews/{review.id}/findings/finding-1/feedback",
        json={"verdict": "acknowledged", "note": "Confirmed on staging."},
    )
    assert feedback.status_code == 201, feedback.text
    assert feedback.json()["verdict"] == "acknowledged"

    refreshed = client.get(f"/api/v1/reviews/{review.id}/findings")
    assert refreshed.json()[0]["feedback"][0]["note"] == "Confirmed on staging."

    cleared = client.delete(
        f"/api/v1/reviews/{review.id}/findings/finding-1/feedback"
    )
    assert cleared.status_code == 204
    assert client.get(f"/api/v1/reviews/{review.id}/findings").json()[0]["feedback"] == []


@pytest.mark.asyncio
async def test_unknown_finding_feedback_is_rejected(client, test_db, mock_user):
    review, _finding = await _seed_review(test_db, mock_user)
    response = client.post(
        f"/api/v1/reviews/{review.id}/findings/not-real/feedback",
        json={"verdict": "false_positive", "note": None},
    )
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_story_and_test_intelligence_fall_back_to_findings(
    client, test_db, mock_user, monkeypatch
):
    review, _finding = await _seed_review(test_db, mock_user)

    async def no_files(*args, **kwargs):
        return []

    monkeypatch.setattr(
        "app.services.review_workspace_service.github_service.get_pull_request_files",
        no_files,
    )

    story = client.get(f"/api/v1/reviews/{review.id}/story")
    assert story.status_code == 200, story.text
    body = story.json()
    assert body["source"] == "findings_only"
    assert body["github_available"] is False
    assert body["chapters"][0]["files"][0]["path"] == "backend/app/checkout.py"

    tests = client.get(f"/api/v1/reviews/{review.id}/test-intelligence")
    assert tests.status_code == 200, tests.text
    test_body = tests.json()
    assert test_body["missing_tests"]
    assert test_body["missing_tests"][0]["source_file"] == "backend/app/checkout.py"
    assert "test_checkout.py" in test_body["missing_tests"][0]["suggested_test_files"][0]


@pytest.mark.asyncio
async def test_policy_catalog_and_round_trip(client, test_db, mock_user):
    catalog = client.get("/api/v1/repositories/review-policy/catalog")
    assert catalog.status_code == 200, catalog.text
    assert any(p["id"] == "security" for p in catalog.json()["personas"])
    assert any(s["id"] == "migration_safety" for s in catalog.json()["skills"])

    installation = Installation(
        installation_id=777777,
        account_id=777,
        account_login="test-org",
        account_type="Organization",
        user_id=mock_user.id,
        repository_selection="all",
        permissions={},
        events={},
    )
    test_db.add(installation)
    await test_db.flush()
    repo = Repository(
        github_id=777777,
        name="policy-repo",
        full_name="test-org/policy-repo",
        is_private=True,
        installation_id=installation.id,
    )
    test_db.add(repo)
    await test_db.commit()
    seeded_repo_id = repo.id

    default = client.get(
        f"/api/v1/repositories/{seeded_repo_id}/review-policy"
    )
    assert default.status_code == 200, default.text
    assert default.json()["persona"] == "balanced"

    updated = client.put(
        f"/api/v1/repositories/{seeded_repo_id}/review-policy",
        json={
            "persona": "security",
            "strictness": "strict",
            "enabled_agents": ["guardian"],
            "enabled_skills": ["migration_safety"],
            "enabled_categories": ["SECURITY", "DATABASE"],
            "ignore_patterns": ["vendor/**"],
            "custom_instructions": "Treat tenant isolation as critical.",
        },
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["persona"] == "security"
    assert updated.json()["enabled_agents"] == ["guardian"]

    invalid = client.put(
        f"/api/v1/repositories/{seeded_repo_id}/review-policy",
        json={
            "persona": "security",
            "strictness": "strict",
            "enabled_agents": ["not-a-real-agent"],
        },
    )
    assert invalid.status_code == 400


def test_policy_prompt_rules_include_selected_lenses():
    policy = SimpleNamespace(
        persona="security",
        strictness="strict",
        custom_instructions="Protect tenant boundaries.",
        enabled_agents=["guardian"],
        enabled_skills=["security_audit"],
        enabled_categories=["SECURITY"],
        ignore_patterns=["vendor/**"],
    )

    rules = review_policy_service.build_policy_rules(policy)
    joined = "\n".join(rules)
    assert "Security reviewer" in joined
    assert "Guardian" in joined
    assert "Security audit" in joined
    assert "Protect tenant boundaries." in joined


def test_policy_service_rejects_unknown_ids():
    with pytest.raises(ValueError):
        review_policy_service.normalize_policy_values(
            {"persona": "balanced", "enabled_skills": ["nope"]}
        )
