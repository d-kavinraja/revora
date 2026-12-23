"""Registry extensions use the same selection and prompt path as built-ins."""

from types import SimpleNamespace

import pytest

from app.schemas.workspace import ReviewPolicyCatalog
from app.services import review_policy_service as policy
from app.services.review_skill_registry import load_skills


def definition(**overrides):
    return {
        "id": "schema_review",
        "version": "2.1.0",
        "label": "Schema review",
        "description": "Check schema changes.",
        "focus": ["API"],
        "criteria": ["Compare required fields with existing clients."],
        "globs": ["schemas/*.json"],
        **overrides,
    }


@pytest.mark.parametrize(
    "broken",
    [
        {"version": "latest"},
        {"criteria": []},
        {"criteria": [" "]},
        {"criteria": ["a" * 241]},
        {"focus": ["UNKNOWN"]},
        {"globs": [""]},
        {"extra": "typo"},
        {"id": "__no_skills__"},
    ],
)
def test_bad_entries_and_duplicates_do_not_shadow_valid_skills(broken, caplog):
    valid = definition()
    entries = [definition(**broken), valid, definition(version="3.0.0")]
    assert load_skills(entries, {"API"}) == [valid]
    assert "schema_review" in caplog.text


def test_new_skill_flows_through_catalog_selection_and_prompt(monkeypatch):
    skills = load_skills([definition()], set(policy.CATEGORIES))
    monkeypatch.setattr(policy, "SKILLS", skills)
    monkeypatch.setattr(policy, "SKILL_IDS", {"schema_review"})
    entry = ReviewPolicyCatalog(**policy.catalog()).skills[0]
    assert entry.version == "2.1.0"
    assert entry.criteria == definition()["criteria"]
    selection = policy.select_skills_for_context(
        changed_files=iter(["schemas/item.json"])
    )
    assert selection.selected_skills == ["schema_review"]
    assert selection.to_dict()["skill_versions"] == {"schema_review": "2.1.0"}
    rules = policy.build_policy_rules(None, skill_selection=selection)
    assert any(
        "schema_review@2.1.0" in rule and entry.criteria[0] in rule for rule in rules
    )
    assert not policy.select_skills_for_context(
        changed_files=["other.json"]
    ).selected_skills
    disabled = policy.select_skills_for_context(
        changed_files=["schemas/item.json"],
        policy=SimpleNamespace(enabled_skills=[policy.SKILL_OPT_OUT]),
    )
    assert disabled.to_dict()["skill_versions"] == {}
    assert not policy.build_policy_rules(None, skill_selection=disabled)


def test_unknown_skill_is_rejected_when_saving_policy():
    with pytest.raises(ValueError, match="Unknown review skill: misspelled"):
        policy.normalize_policy_values(
            {
                "persona": "balanced",
                "strictness": "standard",
                "enabled_skills": ["misspelled"],
            }
        )
