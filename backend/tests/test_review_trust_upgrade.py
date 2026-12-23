"""Regression tests for review trust hardening (fail-closed, diff scope, evidence)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.github_review.generator import GitHubReviewGenerator
from app.indexing.call_graph import build_call_graph
from app.indexing.models import RepositoryIndex
from app.prompt_engine.optimizer import PromptOptimizer
from app.retrieval.models import RetrievalConfig
from app.retrieval.retrievers.call_graph_retriever import CallGraphRetriever
from app.verification.diff_scope import (
    inline_anchor_allowed,
    parse_diff_scope,
)
from app.verification.engine import VerificationEngine
from app.verification.models import VerificationResult, VerifiedFinding
from app.verification.validators import (
    ArchitectureValidator,
    PerformanceValidator,
    RuleValidator,
)

SAMPLE_DIFF = """diff --git a/app/calc.py b/app/calc.py
index 0000000..1111111 100644
--- a/app/calc.py
+++ b/app/calc.py
@@ -1,3 +1,4 @@
 def divide(a, b):
+    return a / b
+
     return 0
"""


def _finding(**overrides) -> VerifiedFinding:
    data = {
        "id": "f-1",
        "file_path": "app/calc.py",
        "line_number": 2,
        "issue_type": "BUG",
        "severity": "HIGH",
        "title": "Division by zero",
        "description": "return a / b raises ZeroDivisionError when b is 0",
        "suggestion": ["guard b == 0"],
        "confidence": 0.9,
        "is_verified": True,
        "introduced_by_pr": True,
    }
    data.update(overrides)
    return VerifiedFinding(**data)


def test_diff_scope_identifies_added_context_and_missing_lines():
    scope = parse_diff_scope(SAMPLE_DIFF)
    assert scope.has_line("app/calc.py", 2)
    assert scope.has_added_line("app/calc.py", 2)
    assert scope.is_introduced("app/calc.py", 2) is True
    assert scope.is_introduced("app/calc.py", 1) is False
    assert scope.is_introduced("app/calc.py", 99) is None
    assert scope.is_introduced("other.py", 2) is None
    assert inline_anchor_allowed(scope, "app/calc.py", 2, True) is True
    # Context lines inside a hunk can still receive an inline comment.
    assert inline_anchor_allowed(scope, "app/calc.py", 1, True) is True
    assert inline_anchor_allowed(scope, "app/calc.py", 99, True) is False
    # Without a diff we cannot prove the anchor is wrong, so anchors stay allowed.
    assert inline_anchor_allowed(scope, "app/calc.py", 99, False) is True


@pytest.mark.asyncio
async def test_generator_fails_closed_on_unparseable_and_truncated_results():
    generator = GitHubReviewGenerator()
    unparsed = VerificationResult(findings=[], parse_ok=False)
    summary = await generator.generate(unparsed, pr_title="x", reviewed_commit="a" * 40)
    assert summary.event == "COMMENT"
    assert "Automated review incomplete" in summary.body
    assert "code looks good" not in summary.body.lower()
    assert "a" * 12 in summary.body

    truncated = VerificationResult(findings=[], llm_truncated=True)
    summary = await generator.generate(truncated)
    assert summary.event == "COMMENT"
    assert "truncated" in summary.body

    errored = VerificationResult(
        findings=[], parse_ok=False, verification_error="provider timeout"
    )
    summary = await generator.generate(errored)
    assert summary.event == "COMMENT"
    assert "provider timeout" in summary.body


@pytest.mark.asyncio
async def test_generator_only_approves_valid_empty_result_and_labels_origin():
    generator = GitHubReviewGenerator()
    clean = VerificationResult(findings=[], parse_ok=True)
    summary = await generator.generate(clean)
    assert summary.event == "APPROVE"
    assert summary.comments == []

    finding = _finding()
    result = VerificationResult(findings=[finding], total_findings=1, verified_count=1)
    summary = await generator.generate(result, reviewed_commit="b" * 40)
    # Policy: a single PR-introduced high-severity defect blocks the PR.
    assert summary.event == "REQUEST_CHANGES"
    assert "introduced by this PR" in summary.body
    assert summary.comments and "Introduced by this PR." in summary.comments[0].body
    assert "b" * 12 in summary.body

    # A pre-existing defect is labelled context and never blocks.
    preexisting = VerificationResult(
        findings=[_finding(introduced_by_pr=False)],
        total_findings=1,
        verified_count=1,
    )
    summary = await generator.generate(preexisting)
    assert summary.event == "COMMENT"

    rejected = VerificationResult(findings=[], total_findings=1, rejected_count=1)
    summary = await generator.generate(rejected)
    assert summary.event == "COMMENT"
    assert "Automated review incomplete" in summary.body
    assert "code looks good" not in summary.body.lower()


@pytest.mark.asyncio
async def test_verification_pipeline_rejects_missing_evidence_and_duplicates(tmp_path):
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "calc.py").write_text(
        "def divide(a, b):\n    return a / b\n\n    return 0\n", encoding="utf-8"
    )
    engine = VerificationEngine()
    response = (
        '{"summary": "bugs", "findings": ['
        '{"title": "Div0", "file_path": "app/calc.py", "line_number": 2, '
        '"category": "BUG", "severity": "HIGH", '
        '"description": "return a / b raises ZeroDivisionError when denominator is zero"},'
        '{"title": "Div0 duplicate", "file_path": "app/calc.py", "line_number": 3, '
        '"category": "BUG", "severity": "HIGH", '
        '"description": "return a / b raises ZeroDivisionError when denominator is set zero"},'
        '{"title": "No file", "file_path": "app/missing.py", "line_number": 10, '
        '"category": "BUG", "severity": "HIGH", '
        '"description": "file that does not exist cannot have evidence"}'
        "]}"
    )
    verified = await engine.verify(
        response,
        str(tmp_path),
        ["app/calc.py"],
        context={"diff_content": SAMPLE_DIFF},
    )
    assert len(verified.findings) == 1
    assert verified.findings[0].introduced_by_pr is True
    assert verified.rejected_count >= 2
    assert all(f.is_verified for f in verified.findings)


@pytest.mark.asyncio
async def test_non_evidence_validators_no_longer_boost_scores(tmp_path):
    finding = {
        "file_path": "a.py",
        "line_number": 1,
        "category": "PERFORMANCE",
        "description": "slow",
    }
    for validator in (
        PerformanceValidator(),
        ArchitectureValidator(),
        RuleValidator(),
    ):
        result = await validator.validate(finding, str(tmp_path), {})
        assert result.score_modifier == 0.0


@pytest.mark.asyncio
async def test_call_graph_retriever_finds_callers_and_callees(tmp_path):
    (tmp_path / "main.py").write_text(
        "from helper import helper_fn\n\ndef main():\n    return helper_fn()\n",
        encoding="utf-8",
    )
    (tmp_path / "helper.py").write_text(
        "def helper_fn():\n    return 1\n", encoding="utf-8"
    )
    (tmp_path / "caller.py").write_text(
        "from helper import helper_fn\n\ndef entry():\n    return helper_fn()\n",
        encoding="utf-8",
    )
    graph = build_call_graph(str(tmp_path))
    index = RepositoryIndex(call_graph=graph)
    result = SimpleNamespace(
        _index=index,
        _repo_path=str(tmp_path),
        _changed_file_paths=["helper.py"],
    )
    contexts = await CallGraphRetriever().retrieve(RetrievalConfig(), result)
    paths = {c.file_path for c in contexts}
    assert "caller.py" in paths
    assert "main.py" in paths
    assert "helper.py" not in paths


def test_optimizer_middle_truncation_keeps_head_and_tail():
    optimizer = PromptOptimizer()
    content = "HEAD" + ("x" * 10000) + "TAIL"
    truncated = optimizer._truncate_to_tokens(content, 500, middle=True)
    assert truncated.startswith("HEAD")
    assert truncated.endswith("TAIL")
    assert "middle omitted" in truncated
    assert len(truncated) <= 2000


@pytest.mark.asyncio
async def test_pr_diff_is_pinned_to_queued_snapshot(monkeypatch):
    import app.github.webhooks as webhooks

    calls: list[tuple[str, dict]] = []

    class FakeResponse:
        def __init__(self, payload=None, text=""):
            self._payload = payload
            self.text = text

        def raise_for_status(self):
            return None

        def json(self):
            return self._payload

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url, headers=None):
            calls.append((url, headers or {}))
            if url.endswith("/pulls/7"):
                if "vnd.github+json" in headers.get("Accept", ""):
                    return FakeResponse(
                        {"head": {"sha": "b" * 40}, "base": {"sha": "a" * 40}}
                    )
                return FakeResponse(text="live-diff")
            if "/compare/" in url:
                return FakeResponse(text="pinned-diff")
            raise AssertionError(url)

    monkeypatch.setattr(webhooks.httpx, "AsyncClient", FakeClient)
    pinned = await webhooks.get_pr_diff(
        "o", "r", 7, "tok", expected_head_sha="c" * 40, base_sha="a" * 40
    )
    assert pinned == "pinned-diff"
    compare_url = calls[-1][0]
    assert compare_url.endswith(f"/compare/{'a' * 40}...{'c' * 40}")

    calls.clear()
    with pytest.raises(webhooks.PRSnapshotMismatchError):
        await webhooks.get_pr_diff(
            "o", "r", 7, "tok", expected_head_sha="c" * 40, base_sha=None
        )
    with pytest.raises(ValueError):
        await webhooks.get_pr_diff(
            "o", "r", 7, "tok", expected_head_sha="not/a/sha", base_sha=None
        )
