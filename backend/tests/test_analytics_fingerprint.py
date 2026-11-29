"""Unit tests for finding identity helpers (Phase 1).

``normalize_repo_path`` and ``finding_fingerprint`` decide whether two
detections count as one recurring problem, so their stability properties are
pinned here: what they must treat as identical, and what they must keep
distinct. The backfill script and the review writer both call these, so a
regression would silently split or merge findings in the analytics view.
"""

import pytest

from app.services import analytics_shared
from app.services.analytics_shared import (
    finding_fingerprint,
    normalize_repo_path,
)


# --- normalize_repo_path -------------------------------------------------


def test_normalize_repo_path_converts_windows_separators():
    assert normalize_repo_path("src\\app\\main.py") == "src/app/main.py"


def test_normalize_repo_path_strips_leading_dot_slash():
    assert normalize_repo_path("./src/main.py") == "src/main.py"


def test_normalize_repo_path_strips_leading_slash():
    assert normalize_repo_path("/src/main.py") == "src/main.py"


def test_normalize_repo_path_strips_repeated_dot_slash_prefixes():
    assert normalize_repo_path("././src/main.py") == "src/main.py"


def test_normalize_repo_path_collapses_repeated_separators():
    assert normalize_repo_path("src//app///main.py") == "src/app/main.py"


def test_normalize_repo_path_preserves_case():
    assert normalize_repo_path("Src/App.py") == "Src/App.py"


@pytest.mark.parametrize("value", [None, "", "   "])
def test_normalize_repo_path_returns_empty_for_missing_values(value):
    assert normalize_repo_path(value) == ""


def test_normalize_repo_path_strips_surrounding_whitespace():
    assert normalize_repo_path("  src/main.py  ") == "src/main.py"


@pytest.mark.parametrize(
    "value",
    ["src\\app\\main.py", "./src/main.py", "src//main.py", "/src/main.py"],
)
def test_normalize_repo_path_is_idempotent(value):
    once = normalize_repo_path(value)
    assert normalize_repo_path(once) == once


# --- finding_fingerprint -------------------------------------------------


def test_fingerprint_is_lowercase_sha256_hex():
    digest = finding_fingerprint("src/a.py", "BUG", "Null dereference")
    assert len(digest) == 64
    assert digest == digest.lower()
    assert all(char in "0123456789abcdef" for char in digest)


def test_fingerprint_is_deterministic():
    args = ("src/a.py", "BUG", "Null dereference")
    assert finding_fingerprint(*args) == finding_fingerprint(*args)


def test_fingerprint_ignores_path_spelling():
    windows = finding_fingerprint("src\\a.py", "BUG", "Null deref")
    relative = finding_fingerprint("./src/a.py", "BUG", "Null deref")
    absolute = finding_fingerprint("/src/a.py", "BUG", "Null deref")
    assert windows == relative == absolute


def test_fingerprint_ignores_category_case():
    upper = finding_fingerprint("src/a.py", "BUG", "Null deref")
    lower = finding_fingerprint("src/a.py", "bug", "Null deref")
    assert upper == lower


def test_fingerprint_ignores_description_case_and_whitespace():
    tidy = finding_fingerprint("src/a.py", "BUG", "Null   deref")
    messy = finding_fingerprint("src/a.py", "BUG", "  null\n deref  ")
    assert tidy == messy


def test_fingerprint_separates_different_paths():
    first = finding_fingerprint("src/a.py", "BUG", "Null deref")
    second = finding_fingerprint("src/b.py", "BUG", "Null deref")
    assert first != second


def test_fingerprint_separates_different_categories():
    first = finding_fingerprint("src/a.py", "BUG", "Null deref")
    second = finding_fingerprint("src/a.py", "SECURITY", "Null deref")
    assert first != second


def test_fingerprint_separates_different_descriptions():
    first = finding_fingerprint("src/a.py", "BUG", "Null deref")
    second = finding_fingerprint("src/a.py", "BUG", "Off by one")
    assert first != second


def test_fingerprint_ignores_long_description_tail():
    head = "unbounded write " * 60
    assert len(head) > 500
    same_tail_change = head[:500] + "!!!"
    assert finding_fingerprint("src/a.py", "BUG", head) == (
        finding_fingerprint("src/a.py", "BUG", same_tail_change)
    )


def test_fingerprint_separator_prevents_field_collisions():
    # Concatenating fields without a separator would make these collide.
    first = finding_fingerprint("a", "b.pyBUG", "x")
    second = finding_fingerprint("a.py", "BUG", "x")
    assert first != second


@pytest.mark.parametrize("value", [None, ""])
def test_fingerprint_handles_missing_values(value):
    digest = finding_fingerprint(value, value, value)
    assert len(digest) == 64


def test_fingerprint_depends_on_version(monkeypatch):
    args = ("src/a.py", "BUG", "Null deref")
    original = finding_fingerprint(*args)
    monkeypatch.setattr(analytics_shared, "FINGERPRINT_VERSION", "v2")
    bumped = finding_fingerprint(*args)
    assert original != bumped
