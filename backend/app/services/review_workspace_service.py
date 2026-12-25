"""Read-only review workspace services.

Findings come from persisted verification rows. Story mode and test
intelligence are deterministic views over changed-file metadata and the
existing repository index; neither executes repository code nor persists
plaintext paths beyond the review data already stored.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.execution import ReviewExecution
from app.models.github import PullRequest, Repository
from app.models.knowledge import RepositoryIndex
from app.models.user import User
from app.models.verification import ReviewEvidenceModel, VerificationResultModel
from app.models.workspace import ReviewFindingFeedback
from app.services.github_service import github_service

SEVERITY_ORDER = {"CRITICAL": 0, "HIGH": 1, "MEDIUM": 2, "LOW": 3}
SEVERITY_WEIGHT = {"CRITICAL": 4, "HIGH": 3, "MEDIUM": 2, "LOW": 1}


def _fmt_dt(dt: datetime | None) -> str | None:
    if not dt:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.isoformat()


def _feedback_dict(row: ReviewFindingFeedback) -> dict[str, Any]:
    return {
        "id": row.id,
        "finding_id": row.finding_id,
        "user_id": row.user_id,
        "verdict": row.verdict,
        "note": row.note,
        "created_at": _fmt_dt(row.created_at),
        "updated_at": _fmt_dt(row.updated_at),
    }


async def _current_results(
    db: AsyncSession, review_id: uuid.UUID
) -> list[VerificationResultModel]:
    # The current run is the review's latest execution, not the newest finding
    # row: a clean rerun writes a metrics row but zero finding rows, and must
    # therefore return no findings instead of reviving the previous run's rows.
    latest_execution = await db.scalar(
        select(ReviewExecution.id)
        .where(ReviewExecution.review_id == review_id)
        .order_by(ReviewExecution.execution_number.desc())
        .limit(1)
    )
    if latest_execution is not None:
        result = await db.execute(
            select(VerificationResultModel)
            .where(
                VerificationResultModel.review_id == review_id,
                VerificationResultModel.execution_id == latest_execution,
            )
            .order_by(VerificationResultModel.created_at.desc())
        )
        return list(result.scalars().all())

    # Legacy/manual verification rows may predate execution attribution.
    result = await db.execute(
        select(VerificationResultModel)
        .where(
            VerificationResultModel.review_id == review_id,
            VerificationResultModel.execution_id.is_(None),
        )
        .order_by(VerificationResultModel.created_at.desc())
    )
    return list(result.scalars().all())


async def list_findings(
    db: AsyncSession, review_id: uuid.UUID
) -> list[dict[str, Any]]:
    rows = await _current_results(db, review_id)
    if not rows:
        return []

    evidence_by_result: dict[uuid.UUID, list[dict[str, Any]]] = defaultdict(list)
    evidence_result = await db.execute(
        select(ReviewEvidenceModel).where(
            ReviewEvidenceModel.verification_result_id.in_([r.id for r in rows])
        )
    )
    for evidence in evidence_result.scalars().all():
        evidence_by_result[evidence.verification_result_id].append(
            {
                "evidence_type": evidence.evidence_type,
                "content": evidence.content,
                "metadata": evidence.metadata_json or {},
            }
        )

    feedback_by_finding: dict[str, list[dict[str, Any]]] = defaultdict(list)
    feedback_result = await db.execute(
        select(ReviewFindingFeedback).where(
            ReviewFindingFeedback.review_id == review_id
        )
    )
    for feedback in feedback_result.scalars().all():
        feedback_by_finding[feedback.finding_id].append(_feedback_dict(feedback))

    findings: list[dict[str, Any]] = []
    for row in rows:
        findings.append(
            {
                "id": row.finding_id,
                "execution_id": str(row.execution_id) if row.execution_id else None,
                "file_path": row.file_path,
                "line_number": row.line_number,
                "category": row.category,
                "severity": row.severity,
                "title": row.title,
                "description": row.description,
                "suggested_fix": row.suggested_fix,
                "is_verified": row.is_verified,
                "introduced_by_pr": row.introduced_by_pr,
                "confidence": row.confidence_score,
                "rejection_reason": row.rejection_reason,
                "evidence": evidence_by_result.get(row.id, []),
                "feedback": feedback_by_finding.get(row.finding_id, []),
            }
        )

    findings.sort(
        key=lambda item: (
            SEVERITY_ORDER.get(str(item["severity"]).upper(), 9),
            -float(item["confidence"] or 0),
            item["file_path"],
        )
    )
    return findings


async def upsert_feedback(
    db: AsyncSession,
    review_id: uuid.UUID,
    finding_id: str,
    user: User,
    verdict: str,
    note: str | None,
) -> dict[str, Any]:
    finding_result = await db.execute(
        select(VerificationResultModel)
        .where(
            VerificationResultModel.review_id == review_id,
            VerificationResultModel.finding_id == finding_id,
        )
        .order_by(VerificationResultModel.created_at.desc())
        .limit(1)
    )
    finding = finding_result.scalars().first()
    if not finding:
        raise LookupError("Finding not found for this review.")

    existing_result = await db.execute(
        select(ReviewFindingFeedback).where(
            ReviewFindingFeedback.review_id == review_id,
            ReviewFindingFeedback.finding_id == finding_id,
            ReviewFindingFeedback.user_id == user.id,
        )
    )
    feedback = existing_result.scalars().first()
    clean_note = (note or "").strip() or None
    if feedback:
        feedback.verdict = verdict
        feedback.note = clean_note
        feedback.fingerprint = finding.fingerprint
    else:
        feedback = ReviewFindingFeedback(
            review_id=review_id,
            finding_id=finding_id,
            fingerprint=finding.fingerprint,
            user_id=user.id,
            verdict=verdict,
            note=clean_note,
        )
        db.add(feedback)
    await db.commit()
    await db.refresh(feedback)
    return _feedback_dict(feedback)


async def delete_feedback(
    db: AsyncSession, review_id: uuid.UUID, finding_id: str, user: User
) -> None:
    result = await db.execute(
        select(ReviewFindingFeedback).where(
            ReviewFindingFeedback.review_id == review_id,
            ReviewFindingFeedback.finding_id == finding_id,
            ReviewFindingFeedback.user_id == user.id,
        )
    )
    feedback = result.scalars().first()
    if feedback:
        await db.delete(feedback)
        await db.commit()


def _risk_bucket(path: str, findings: list[dict[str, Any]]) -> str:
    normalized = path.replace("\\", "/").lower()
    if findings:
        highest = min(
            (
                SEVERITY_ORDER.get(str(f.get("severity") or "").strip().upper(), 9)
                for f in findings
            ),
            default=9,
        )
        return {0: "critical", 1: "high", 2: "medium", 3: "low"}.get(highest, "medium")
    if any(
        token in normalized
        for token in ("auth", "security", "migration", "payment", "crypto")
    ):
        return "high"
    return "medium"


def _chapter_for(path: str) -> tuple[str, str]:
    normalized = path.replace("\\", "/")
    lower = normalized.lower()
    top = normalized.split("/", 1)[0] if "/" in normalized else "Repository root"
    if "test" in lower or "spec" in lower:
        return "Tests", "tests"
    if lower.endswith((".md", ".mdx", ".rst")) or "docs/" in lower:
        return "Documentation", "documentation"
    if lower.endswith((".yml", ".yaml", ".toml", ".ini", ".env")) or "config" in lower:
        return "Configuration", "configuration"
    if "migration" in lower or "schema" in lower or lower.endswith(".sql"):
        return "Data and migrations", "data"
    if top in ("frontend", "web", "ui", "app"):
        return "Frontend", "frontend"
    if top in ("backend", "server", "api", "services"):
        return "Backend", "backend"
    if top in (".github", "ci", "docker", "deploy"):
        return "Delivery", "delivery"
    return (top[:80] if top else "Repository root"), "other"


def _story_from_files(
    files: list[dict[str, Any]], findings: list[dict[str, Any]]
) -> dict[str, Any]:
    # Rejected / hallucinated rows are shown in the findings API for
    # transparency, but they must not drive file or chapter risk buckets.
    verified_findings = [f for f in findings if f.get("is_verified")]
    by_file: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for finding in verified_findings:
        by_file[finding["file_path"]].append(finding)

    chapters: dict[str, dict[str, Any]] = {}
    for item in files:
        path = str(item.get("filename") or "")
        if not path:
            continue
        title, kind = _chapter_for(path)
        chapter = chapters.setdefault(
            title,
            {
                "title": title,
                "kind": kind,
                "files": [],
                "additions": 0,
                "deletions": 0,
                "risk": "medium",
            },
        )
        file_findings = by_file.get(path, [])
        chapter["files"].append(
            {
                "path": path,
                "status": item.get("status") or "modified",
                "additions": int(item.get("additions") or 0),
                "deletions": int(item.get("deletions") or 0),
                "risk": _risk_bucket(path, file_findings),
                "finding_count": len(file_findings),
            }
        )
        chapter["additions"] += int(item.get("additions") or 0)
        chapter["deletions"] += int(item.get("deletions") or 0)

    ordered: list[dict[str, Any]] = []
    rank = {"critical": 0, "high": 1, "medium": 2, "low": 3}
    for chapter in chapters.values():
        chapter["files"].sort(
            key=lambda f: (rank.get(f["risk"], 9), -f["finding_count"], f["path"])
        )
        chapter["risk"] = chapter["files"][0]["risk"] if chapter["files"] else "medium"
        if chapter["kind"] == "tests":
            chapter["narrative"] = (
                f"{len(chapter['files'])} test file(s) changed; verify that the new coverage exercises the risky branches."
            )
        elif chapter["kind"] == "documentation":
            chapter["narrative"] = (
                f"{len(chapter['files'])} documentation file(s) changed; check accuracy against the implementation."
            )
        else:
            chapter["narrative"] = (
                f"{len(chapter['files'])} file(s), +{chapter['additions']}/-{chapter['deletions']} lines. "
                f"Highest risk: {chapter['risk']}."
            )
        ordered.append(chapter)

    ordered.sort(key=lambda c: (rank.get(c["risk"], 9), -len(c["files"]), c["title"]))
    for index, chapter in enumerate(ordered, start=1):
        chapter["order"] = index
    return {
        "chapters": ordered,
        "total_files": len(files),
        "total_additions": sum(int(f.get("additions") or 0) for f in files),
        "total_deletions": sum(int(f.get("deletions") or 0) for f in files),
    }


async def build_story(
    db: AsyncSession, review_id: uuid.UUID, pr: PullRequest, repo: Repository
) -> dict[str, Any]:
    findings = await list_findings(db, review_id)
    files: list[dict[str, Any]] = []
    github_available = False
    if repo.installation_id:
        files = await github_service.get_pull_request_files(
            repo.full_name, pr.pr_number, repo.installation_id
        )
        github_available = bool(files)

    if not files and findings:
        seen: set[str] = set()
        for finding in findings:
            path = finding["file_path"]
            if path in seen:
                continue
            seen.add(path)
            files.append(
                {
                    "filename": path,
                    "status": "changed",
                    "additions": 0,
                    "deletions": 0,
                }
            )

    story = _story_from_files(files, findings)
    story.update(
        {
            "review_id": str(review_id),
            "github_available": github_available,
            "finding_count": sum(1 for f in findings if f.get("is_verified")),
            "source": "github_files" if github_available else "findings_only",
        }
    )
    return story


def _suggest_test_paths(source: str) -> list[str]:
    normalized = source.replace("\\", "/")
    stem, dot, ext = normalized.rpartition(".")
    if not dot:
        stem, ext = normalized, "py"
    directory, _, name = stem.rpartition("/")
    prefix = f"{directory}/" if directory else ""
    if ext == "py":
        return [f"{prefix}test_{name}.py", f"{prefix}tests/test_{name}.py"]
    if ext in ("ts", "tsx", "js", "jsx"):
        return [f"{stem}.test.{ext}", f"{stem}.spec.{ext}"]
    if ext == "go":
        return [f"{stem}_test.go"]
    return []


async def build_test_intelligence(
    db: AsyncSession, review_id: uuid.UUID, pr: PullRequest, repo: Repository
) -> dict[str, Any]:
    findings = await list_findings(db, review_id)
    changed: set[str] = {finding["file_path"] for finding in findings}
    if repo.installation_id:
        files = await github_service.get_pull_request_files(
            repo.full_name, pr.pr_number, repo.installation_id
        )
        changed.update(str(item.get("filename") or "") for item in files)
    changed = {path for path in changed if path}

    index_result = await db.execute(
        select(RepositoryIndex)
        .where(RepositoryIndex.repo_id == repo.id)
        .order_by(RepositoryIndex.created_at.desc())
        .limit(1)
    )
    index = index_result.scalars().first()
    test_graph = (index.graphs or {}).get("test_graph", {}) if index else {}
    edges = test_graph.get("edges", []) if isinstance(test_graph, dict) else []
    nodes = test_graph.get("nodes", []) if isinstance(test_graph, dict) else []
    node_paths = {
        str(node.get("id")): str(node.get("file_path") or "")
        for node in nodes
        if isinstance(node, dict)
    }

    tests_by_source: dict[str, list[str]] = defaultdict(list)
    for edge in edges:
        if not isinstance(edge, dict) or edge.get("type") != "tests":
            continue
        source_path = node_paths.get(str(edge.get("target") or ""), "")
        test_path = node_paths.get(str(edge.get("source") or ""), "")
        if source_path and test_path:
            tests_by_source[source_path].append(test_path)

    existing_tests: list[dict[str, Any]] = []
    missing_tests: list[dict[str, Any]] = []
    covered_sources = 0
    risky_sources = [path for path in changed if not _looks_like_test(path)]
    for path in sorted(risky_sources):
        related = sorted(set(tests_by_source.get(path, [])))
        if related:
            covered_sources += 1
            existing_tests.append({"source_file": path, "tests": related})
        else:
            missing_tests.append(
                {
                    "source_file": path,
                    "suggested_test_files": _suggest_test_paths(path),
                    "reason": "No indexed test file covers this changed source.",
                }
            )

    risky_findings = [
        f for f in findings if not _looks_like_test(f["file_path"])
    ]
    coverage = (
        round(covered_sources / len(risky_sources), 3) if risky_sources else 1.0
    )
    if not changed:
        summary = "No changed files were available yet. Refresh after the review finishes."
    elif missing_tests:
        summary = (
            f"{len(missing_tests)} changed source file(s) have no indexed test coverage. "
            f"Start with the files carrying the highest-severity findings."
        )
    else:
        summary = "Every changed source file has at least one indexed test relation."

    return {
        "review_id": str(review_id),
        "changed_source_files": len(risky_sources),
        "indexed_test_relations": sum(len(v) for v in tests_by_source.values()),
        "coverage_estimate": coverage,
        "existing_tests": existing_tests[:50],
        "missing_tests": missing_tests[:50],
        "findings_without_tests": [
            {
                "finding_id": finding["id"],
                "file_path": finding["file_path"],
                "severity": finding["severity"],
            }
            for finding in risky_findings[:50]
        ],
        "summary": summary,
    }


def _looks_like_test(path: str) -> bool:
    normalized = path.replace("\\", "/").lower()
    name = normalized.rsplit("/", 1)[-1]
    return (
        normalized.startswith("tests/")
        or "/tests/" in normalized
        or name.startswith("test_")
        or name.endswith(("_test.py", "_test.go"))
        or ".test." in name
        or ".spec." in name
    )
