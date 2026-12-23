"""Offline review-quality benchmark for the PR review verification/publish gate.

Runs a small, independently specified fixture set through the real
VerificationEngine + GitHubReviewGenerator and reports gate accuracy,
precision/recall on expected findings, false positives, duplicates, evidence
validity and inline anchor validity.

This is a deterministic regression benchmark, not a claim of real-world
precision/recall. Extend ``tests/fixtures/review_eval/cases.json`` from
maintainer-verified PR examples before using it to gate prompt/model changes.

Usage: python scripts/eval_reviews.py [--json]
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


async def _run_case(case: dict, files: dict[str, str], fixture: dict) -> dict:
    from app.github_review.generator import GitHubReviewGenerator
    from app.verification.diff_scope import filter_anchorable_comments
    from app.verification.engine import VerificationEngine

    started = time.perf_counter()
    with tempfile.TemporaryDirectory(prefix="revora-eval-") as tmp:
        root = Path(tmp)
        for rel, content in files.items():
            target = root / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
        diff_key = case.get("diff_key")
        diff = fixture.get(diff_key, "") if diff_key else case.get("diff", "")
        engine = VerificationEngine()
        verified = await engine.verify(
            case["llm_response"],
            tmp,
            case.get("changed_files", []),
            context={
                "diff_content": diff,
                "llm_truncated": bool(case.get("llm_truncated", False)),
            },
        )
        summary = await GitHubReviewGenerator().generate(
            verified,
            pr_title=case.get("title", case["id"]),
            reviewed_commit="a" * 40,
        )
        # Evidence is only meaningful if the published location really exists
        # in the reviewed tree and the cited line is inside that file. This is
        # a location check - not a proof that the claim is correct.
        evidence_ok = True
        for finding in verified.findings:
            target = root / finding.file_path
            if not target.is_file():
                evidence_ok = False
                break
            if isinstance(finding.line_number, int):
                line_count = len(
                    target.read_text(encoding="utf-8", errors="ignore").splitlines()
                )
                if not 0 < finding.line_number <= line_count:
                    evidence_ok = False
                    break
    latency_ms = (time.perf_counter() - started) * 1000

    published_titles = [f.title for f in verified.findings]
    expected = case.get("expected", {})
    expected_titles = expected.get("published_titles", [])

    true_positive = [
        title for title in published_titles if title in set(expected_titles)
    ]
    false_positive = [
        title for title in published_titles if title not in set(expected_titles)
    ]
    missed = [
        title for title in expected_titles if title not in set(published_titles)
    ]
    approve = summary.event == "APPROVE"
    gate_ok = approve == bool(expected.get("approve", False))
    incomplete_ok = (
        ("incomplete" in summary.body.lower())
        == bool(expected.get("incomplete_summary", False))
    )
    introduced_ok = True
    if "introduced" in expected:
        actual_flags = [f.introduced_by_pr for f in verified.findings]
        introduced_ok = actual_flags == expected["introduced"]
    rejected_ok = verified.rejected_count >= int(expected.get("rejected_min", 0))
    max_ok = len(verified.findings) <= int(expected.get("max_published", 10**9))
    anchor_candidates = [
        {"path": c.path, "line": c.line} for c in summary.comments
    ]
    _kept, anchors_skipped = filter_anchorable_comments(anchor_candidates, diff)
    anchors_ok = anchors_skipped == 0
    passed = all(
        [
            gate_ok,
            incomplete_ok,
            introduced_ok,
            rejected_ok,
            max_ok,
            anchors_ok,
            evidence_ok,
            not false_positive,
            not missed,
        ]
    )
    return {
        "id": case["id"],
        "passed": passed,
        "event": summary.event,
        "published": len(verified.findings),
        "rejected": verified.rejected_count,
        "true_positive": len(true_positive),
        "false_positive": len(false_positive),
        "missed": len(missed),
        "duplicate_count": max(0, len(published_titles) - len(set(published_titles))),
        "evidence_valid": evidence_ok,
        "anchors_valid": anchors_ok,
        "anchor_count": len(summary.comments),
        "latency_ms": round(latency_ms, 2),
    }


async def evaluate() -> dict:
    fixture_path = ROOT / "tests/fixtures/review_eval/cases.json"
    fixture = json.loads(fixture_path.read_text(encoding="utf-8"))
    results = [
        await _run_case(case, fixture["files"], fixture)
        for case in fixture["cases"]
    ]
    tp = sum(r["true_positive"] for r in results)
    fp = sum(r["false_positive"] for r in results)
    fn = sum(r["missed"] for r in results)
    duplicates = sum(r["duplicate_count"] for r in results)
    published = sum(r["published"] for r in results)
    return {
        "cases": len(results),
        "passed": sum(1 for r in results if r["passed"]),
        "gate_accuracy": round(
            sum(1 for r in results if r["passed"]) / max(len(results), 1), 4
        ),
        "precision": round(tp / (tp + fp), 4) if tp + fp else 1.0,
        "recall": round(tp / (tp + fn), 4) if tp + fn else 1.0,
        "false_positive_rate": round(fp / max(published, 1), 4),
        "duplicate_rate": round(duplicates / max(published, 1), 4),
        "evidence_validity": round(
            sum(1 for r in results if r["evidence_valid"]) / max(len(results), 1), 4
        ),
        "anchor_validity": round(
            sum(1 for r in results if r["anchors_valid"]) / max(len(results), 1), 4
        ),
        "avg_latency_ms": round(
            sum(r["latency_ms"] for r in results) / max(len(results), 1), 2
        ),
        "results": results,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="Print JSON metrics")
    args = parser.parse_args()
    report = asyncio.run(evaluate())
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(
            "Review quality benchmark: "
            f"{report['passed']}/{report['cases']} cases passed | "
            f"precision={report['precision']:.2f} "
            f"recall={report['recall']:.2f} "
            f"fpr={report['false_positive_rate']:.2f} "
            f"dupes={report['duplicate_rate']:.2f} "
            f"evidence={report['evidence_validity']:.2f} "
            f"anchors={report['anchor_validity']:.2f} "
            "(precision/recall are exploratory - synthetic fixtures, not real PRs)"
        )
        for row in report["results"]:
            print(
                f"  {'PASS' if row['passed'] else 'FAIL'} {row['id']}: "
                f"event={row['event']} published={row['published']} "
                f"rejected={row['rejected']} fp={row['false_positive']} "
                f"missed={row['missed']}"
            )
    return 0 if report["passed"] == report["cases"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
