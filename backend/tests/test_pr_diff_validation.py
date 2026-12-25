"""Strict PR diff evidence validation regression tests."""

from __future__ import annotations

import json

import pytest

from app.github_review.generator import GitHubReviewGenerator
from app.verification.engine import VerificationEngine

CI_DIFF = """diff --git a/.github/workflows/ci.yml b/.github/workflows/ci.yml
--- a/.github/workflows/ci.yml
+++ b/.github/workflows/ci.yml
@@ -1,2 +1,3 @@
 name: ci
+timeout: 15
 on: push
 jobs: {}
"""

MULTI_HUNK_DIFF = """diff --git a/app/service.py b/app/service.py
--- a/app/service.py
+++ b/app/service.py
@@ -1,2 +1,3 @@
 def one():
+    return 1
     return 0
@@ -4,2 +5,3 @@
 def two():
+    return 2
     return 0
"""

RENAME_DIFF = """diff --git a/old.py b/new.py
similarity index 90%
rename from old.py
rename to new.py
--- a/old.py
+++ b/new.py
@@ -1,1 +1,2 @@
 def value():
+    return 1
"""

DELETION_DIFF = """diff --git a/app/deleted.py b/app/deleted.py
--- a/app/deleted.py
+++ b/app/deleted.py
@@ -1,2 +1,1 @@
 keep = True
-removed = True
"""


def _finding(**overrides):
    data = {
        "title": "Issue",
        "file_path": "app/service.py",
        "line_number": 2,
        "category": "BUG",
        "severity": "HIGH",
        "description": "return value is wrong and causes a real failure",
        "suggested_fix": "fix it",
    }
    data.update(overrides)
    return data


async def _verify(tmp_path, findings, diff, file_paths):
    for rel, content in file_paths.items():
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    response = json.dumps({"summary": "review", "findings": findings})
    return await VerificationEngine().verify(
        response,
        str(tmp_path),
        [rel for rel in file_paths],
        context={"diff_content": diff},
    )


@pytest.mark.asyncio
async def test_changed_file_changed_line_is_accepted(tmp_path):
    result = await _verify(
        tmp_path,
        [_finding(file_path=".github/workflows/ci.yml", line_number=2)],
        CI_DIFF,
        {".github/workflows/ci.yml": "name: ci\ntimeout: 15\non: push\njobs: {}\n"},
    )
    assert len(result.findings) == 1
    assert result.findings[0].introduced_by_pr is True


@pytest.mark.asyncio
async def test_changed_file_unchanged_context_line_is_rejected(tmp_path):
    result = await _verify(
        tmp_path,
        [_finding(file_path=".github/workflows/ci.yml", line_number=1)],
        CI_DIFF,
        {".github/workflows/ci.yml": "name: ci\ntimeout: 15\non: push\njobs: {}\n"},
    )
    assert result.findings == []
    assert any(
        report.get("reason_category") == "UNCHANGED_LINE"
        for report in result.false_positive_reports
    )


@pytest.mark.asyncio
async def test_pr221_test_py_is_rejected_as_not_in_diff(tmp_path):
    # Reproduces OpenBridge PR #221: only the three listed files changed.
    diff = """diff --git a/.github/workflows/ci.yml b/.github/workflows/ci.yml
--- a/.github/workflows/ci.yml
+++ b/.github/workflows/ci.yml
@@ -1,1 +1,2 @@
 name: ci
+timeout: 15
diff --git a/test/gateway-regressions.test.js b/test/gateway-regressions.test.js
--- a/test/gateway-regressions.test.js
+++ b/test/gateway-regressions.test.js
@@ -1,1 +1,2 @@
 const a = 1;
+const b = 2;
diff --git a/test/proxy.test.js b/test/proxy.test.js
--- a/test/proxy.test.js
+++ b/test/proxy.test.js
@@ -1,1 +1,2 @@
 const a = 1;
+const b = 2;
"""
    result = await _verify(
        tmp_path,
        [_finding(file_path="test.py", line_number=3, severity="HIGH")],
        diff,
        {
            ".github/workflows/ci.yml": "name: ci\ntimeout: 15\n",
            "test/gateway-regressions.test.js": "const a = 1;\nconst b = 2;\n",
            "test/proxy.test.js": "const a = 1;\nconst b = 2;\n",
            "test.py": "a = 1\nb = 2\nfor x in b:\n    b.remove(x)\n",
        },
    )
    assert result.findings == []
    assert any(
        report.get("reason_category") == "NOT_IN_PR_DIFF"
        for report in result.false_positive_reports
    )
    summary = await GitHubReviewGenerator().generate(result)
    assert summary.risk_score == "low"
    assert "test.py" not in summary.body


@pytest.mark.asyncio
async def test_nonexistent_file_and_invalid_line_are_rejected(tmp_path):
    result = await _verify(
        tmp_path,
        [
            _finding(file_path="missing.py", line_number=3),
            _finding(file_path="app/service.py", line_number=999),
        ],
        MULTI_HUNK_DIFF,
        {"app/service.py": "def one():\n    return 1\n    return 0\n"},
    )
    assert result.findings == []
    reasons = {r.get("reason_category") for r in result.false_positive_reports}
    assert "NOT_IN_PR_DIFF" in reasons
    assert "INVALID_LINE_ANCHOR" in reasons


@pytest.mark.asyncio
async def test_deleted_line_is_rejected(tmp_path):
    result = await _verify(
        tmp_path,
        [_finding(file_path="app/deleted.py", line_number=2)],
        DELETION_DIFF,
        {"app/deleted.py": "keep = True\n"},
    )
    assert result.findings == []
    assert any(
        report.get("reason_category") == "INVALID_LINE_ANCHOR"
        for report in result.false_positive_reports
    )


@pytest.mark.asyncio
async def test_renamed_file_new_path_is_accepted_old_path_rejected(tmp_path):
    result = await _verify(
        tmp_path,
        [
            _finding(file_path="new.py", line_number=2),
            _finding(file_path="old.py", line_number=2),
        ],
        RENAME_DIFF,
        {"new.py": "def value():\n    return 1\n"},
    )
    assert [f.file_path for f in result.findings] == ["new.py"]


@pytest.mark.asyncio
async def test_multiple_hunks_anchor_to_changed_lines(tmp_path):
    result = await _verify(
        tmp_path,
        [
            _finding(file_path="app/service.py", line_number=2),
            _finding(
                file_path="app/service.py",
                line_number=6,
                title="Second hunk issue",
                description="the second hunk returns a different wrong value",
            ),
        ],
        MULTI_HUNK_DIFF,
        {
            "app/service.py": (
                "def one():\n    return 1\n    return 0\n\n"
                "def two():\n    return 2\n    return 0\n"
            )
        },
    )
    assert len(result.findings) == 2
    assert all(f.introduced_by_pr is True for f in result.findings)


@pytest.mark.asyncio
async def test_missing_diff_metadata_does_not_claim_pr_introduction(tmp_path):
    result = await _verify(
        tmp_path,
        [_finding()],
        "",
        {"app/service.py": "def one():\n    return 1\n"},
    )
    assert len(result.findings) == 1
    assert result.findings[0].introduced_by_pr is None


@pytest.mark.asyncio
async def test_rejected_finding_does_not_influence_risk(tmp_path):
    result = await _verify(
        tmp_path,
        [_finding(file_path="test.py", line_number=3, severity="HIGH")],
        CI_DIFF,
        {
            ".github/workflows/ci.yml": "name: ci\ntimeout: 15\n",
            "test.py": "a = 1\nb = 2\nfor x in b:\n    b.remove(x)\n",
        },
    )
    summary = await GitHubReviewGenerator().generate(result)
    assert summary.risk_score == "low"
    assert summary.event == "APPROVE"


@pytest.mark.asyncio
async def test_missing_diff_metadata_fails_closed(tmp_path):
    (tmp_path / "app").mkdir()
    (tmp_path / "app/service.py").write_text(
        "def one():\n    return 1\n", encoding="utf-8"
    )
    result = await VerificationEngine().verify(
        json.dumps({"summary": "review", "findings": []}),
        str(tmp_path),
        ["app/service.py"],
        context={"diff_content": None, "diff_metadata_available": False},
    )
    assert result.verification_error
    assert result.findings == []
    summary = await GitHubReviewGenerator().generate(result)
    assert summary.event == "COMMENT"
    assert "Automated review incomplete" in summary.body


@pytest.mark.asyncio
async def test_valid_empty_diff_is_a_complete_empty_review(tmp_path):
    (tmp_path / "app").mkdir()
    (tmp_path / "app/service.py").write_text(
        "def one():\n    return 1\n", encoding="utf-8"
    )
    result = await VerificationEngine().verify(
        json.dumps({"summary": "no changes", "findings": []}),
        str(tmp_path),
        ["app/service.py"],
        context={"diff_content": "", "diff_metadata_available": True},
    )
    assert result.verification_error is None
    summary = await GitHubReviewGenerator().generate(result)
    assert summary.event == "APPROVE"
    assert summary.risk_score == "low"
