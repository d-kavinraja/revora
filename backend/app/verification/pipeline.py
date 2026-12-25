import logging
import re
import time
import uuid
from typing import Any

from app.verification.confidence import ConfidenceEngine
from app.verification.diff_scope import parse_diff_scope
from app.verification.evidence import EvidenceEngine
from app.verification.hallucination import HallucinationDetector
from app.verification.validators import (
    ArchitectureValidator,
    PerformanceValidator,
    RepositoryValidator,
    RuleValidator,
    SecurityValidator,
    SpecificityValidator,
)

logger = logging.getLogger(__name__)

_STOPWORDS_TEXT = """the a an and or but if then else when while for with without from into this that these those
    is are was were be been being has have had do does did not no can could should would may might
    will must code file line function value use used using add added check checks issue problem
    finding error errors handler handling validation validate consider better improve improvement
    implementation implement here there it its as at by on in of to"""
_STOPWORDS = frozenset(_STOPWORDS_TEXT.split())


def _claim_tokens(text: str) -> list[str]:
    tokens = re.findall(r"[A-Za-z_][A-Za-z0-9_]{3,}", (text or "").lower())
    return [t for t in dict.fromkeys(tokens) if t not in _STOPWORDS]


def _claim_supported_by_snippet(
    finding: dict[str, Any], evidence: dict[str, Any]
) -> bool | None:
    """Whether the cited snippet plausibly relates to the claim.

    ``None`` when there is nothing to compare (no snippet, or no meaningful
    tokens in the description) - unknown is not treated as unsupported.
    """
    if evidence.get("evidence_type") != "SNIPPET":
        return None
    snippet = str(evidence.get("content") or "").lower()
    tokens = _claim_tokens(str(finding.get("description") or ""))
    if not snippet or len(tokens) < 3:
        return None
    for token in tokens:
        if token in snippet:
            return True
        # Cheap stemming so "exception" matches "exceptions" and vice versa.
        if len(token) >= 6 and token[:5] in snippet:
            return True
    return False


class VerificationPipeline:
    def __init__(self):
        self.validators = [
            RepositoryValidator(),
            SecurityValidator(),
            PerformanceValidator(),
            ArchitectureValidator(),
            RuleValidator(),
            SpecificityValidator(),
        ]
        self.hallucination_detector = HallucinationDetector()
        self.confidence_engine = ConfidenceEngine()
        self.evidence_engine = EvidenceEngine()

    async def process(
        self, findings: list[dict[str, Any]], repo_path: str, context: dict[str, Any]
    ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        start_time = time.time()

        verified_findings = []
        # Near-duplicate reconciliation: same file + category + similar text or
        # nearby line (model paraphrases the same defect across findings).
        seen_near: list[tuple[str, str, str, int | None]] = []
        metrics = {
            "total_findings": len(findings),
            "verified_findings": 0,
            "rejected_findings": 0,
            "hallucinations_detected": 0,
            "false_positives_filtered": 0,
            "avg_confidence": 0.0,
            "verification_duration_ms": 0,
            "hallucination_reports": [],
            "false_positive_reports": [],
        }

        total_confidence = 0.0
        diff_text = context.get("diff_content") if isinstance(context, dict) else None
        diff_available = isinstance(diff_text, str) and bool(diff_text.strip())
        diff_scope = parse_diff_scope(diff_text if diff_available else None)

        def _norm_path(value: object) -> str:
            text = str(value or "").strip().replace("\\", "/")
            while text.startswith("./"):
                text = text[2:]
            return text.lstrip("/")

        # Pre-validation and Deduplication
        unique_findings = []
        seen = set()
        for finding in findings:
            # Filter empty findings
            if not finding.get("description", "").strip():
                metrics["rejected_findings"] += 1
                finding_id = finding.get("id", str(uuid.uuid4()))
                metrics["false_positive_reports"].append(
                    {
                        "finding_id": finding_id,
                        "finding": finding,
                        "reason_category": "EMPTY",
                        "details": "Finding has no description.",
                    }
                )
                continue

            key = (
                finding.get("file_path"),
                finding.get("line_number"),
                finding.get("category"),
            )
            if key in seen:
                metrics["false_positives_filtered"] += 1
                metrics["rejected_findings"] += 1
                finding_id = finding.get("id", str(uuid.uuid4()))
                metrics["false_positive_reports"].append(
                    {
                        "finding_id": finding_id,
                        "finding": finding,
                        "reason_category": "DUPLICATE",
                        "details": f"Duplicate finding for {key[2]} at {key[0]}:{key[1]}",
                    }
                )
                continue
            seen.add(key)
            unique_findings.append(finding)

        def _norm_desc(value: str) -> str:
            return re.sub(r"[^a-z0-9]+", " ", value.lower()).strip()

        def _is_near_duplicate(candidate: dict[str, Any]) -> bool:
            file_path = str(candidate.get("file_path") or "")
            category = str(candidate.get("category") or "").upper()
            desc = _norm_desc(str(candidate.get("description") or ""))
            line = candidate.get("line_number")
            for seen_file, seen_cat, seen_desc, seen_line in seen_near:
                if file_path != seen_file or category != seen_cat:
                    continue
                if desc and seen_desc and (desc == seen_desc or desc[:140] == seen_desc[:140]):
                    return True
                if (
                    isinstance(line, int)
                    and isinstance(seen_line, int)
                    and abs(line - seen_line) <= 2
                    and desc
                    and seen_desc
                    and len(set(desc.split()) & set(seen_desc.split())) >= 4
                ):
                    return True
            return False

        for finding in unique_findings:
            # 0. Strict PR changed-line evidence gate. When the reviewed diff
            # is available, actionable PR findings must point to a changed file
            # and an added/modified line inside a reviewed hunk. Findings on
            # untouched files, unchanged context lines or deleted lines are
            # rejected instead of contaminating PR risk/approval.
            if diff_available:
                path = _norm_path(finding.get("file_path"))
                line = finding.get("line_number")
                if not path or path not in diff_scope.files:
                    metrics["false_positives_filtered"] += 1
                    metrics["rejected_findings"] += 1
                    metrics["false_positive_reports"].append(
                        {
                            "finding_id": finding.get("id", str(uuid.uuid4())),
                            "finding": finding,
                            "reason_category": "NOT_IN_PR_DIFF",
                            "details": (
                                f"Finding file {path or '<missing>'} was not "
                                "part of the reviewed PR diff."
                            ),
                        }
                    )
                    continue
                if not isinstance(line, int) or line <= 0:
                    metrics["false_positives_filtered"] += 1
                    metrics["rejected_findings"] += 1
                    metrics["false_positive_reports"].append(
                        {
                            "finding_id": finding.get("id", str(uuid.uuid4())),
                            "finding": finding,
                            "reason_category": "INVALID_LINE_ANCHOR",
                            "details": "Finding has no valid changed-line anchor.",
                        }
                    )
                    continue
                if not diff_scope.has_line(path, line):
                    metrics["false_positives_filtered"] += 1
                    metrics["rejected_findings"] += 1
                    metrics["false_positive_reports"].append(
                        {
                            "finding_id": finding.get("id", str(uuid.uuid4())),
                            "finding": finding,
                            "reason_category": "INVALID_LINE_ANCHOR",
                            "details": (
                                f"Line {line} is outside the reviewed diff hunks "
                                f"for {path}."
                            ),
                        }
                    )
                    continue
                if not diff_scope.has_added_line(path, line):
                    metrics["false_positives_filtered"] += 1
                    metrics["rejected_findings"] += 1
                    metrics["false_positive_reports"].append(
                        {
                            "finding_id": finding.get("id", str(uuid.uuid4())),
                            "finding": finding,
                            "reason_category": "UNCHANGED_LINE",
                            "details": (
                                f"Line {line} in {path} is an unchanged context "
                                "line, not a changed line in this PR."
                            ),
                        }
                    )
                    continue

            # 1. Hallucination Check
            hallucination = self.hallucination_detector.detect(
                finding, repo_path, context
            )
            if hallucination:
                metrics["hallucinations_detected"] += 1
                metrics["rejected_findings"] += 1
                finding_id = finding.get("id", str(uuid.uuid4()))
                metrics["hallucination_reports"].append(
                    {"finding_id": finding_id, "finding": finding, **hallucination}
                )
                continue

            # 2. Validation
            validation_results = []
            specificity_failed = None
            for validator in self.validators:
                result = await validator.validate(finding, repo_path, context)
                validation_results.append(result)
                if isinstance(validator, SpecificityValidator) and not result.is_valid:
                    specificity_failed = result

            # Specificity is a gate, not just a score modifier: a generic
            # preference with no failure mechanism must not be published as a
            # defect no matter how well the file exists.
            if specificity_failed is not None:
                metrics["false_positives_filtered"] += 1
                metrics["rejected_findings"] += 1
                metrics["false_positive_reports"].append(
                    {
                        "finding_id": finding.get("id", str(uuid.uuid4())),
                        "finding": finding,
                        "reason_category": "UNSPECIFIC",
                        "details": specificity_failed.evidence,
                    }
                )
                continue

            # 3. Confidence Scoring
            confidence_score = self.confidence_engine.calculate(
                finding, validation_results
            )
            finding["confidence"] = confidence_score

            status = self.confidence_engine.get_status(confidence_score)

            # 4. False Positive Filtering
            # Only reject clearly low-confidence findings
            if status == "REJECT":
                metrics["false_positives_filtered"] += 1
                metrics["rejected_findings"] += 1
                finding_id = finding.get("id", str(uuid.uuid4()))
                metrics["false_positive_reports"].append(
                    {
                        "finding_id": finding_id,
                        "finding": finding,
                        "reason_category": "LOW_CONFIDENCE",
                        "details": f"Finding confidence score {confidence_score:.2f} is below threshold.",
                    }
                )
                continue

            if _is_near_duplicate(finding):
                metrics["false_positives_filtered"] += 1
                metrics["rejected_findings"] += 1
                metrics["false_positive_reports"].append(
                    {
                        "finding_id": finding.get("id", str(uuid.uuid4())),
                        "finding": finding,
                        "reason_category": "DUPLICATE",
                        "details": "Near-duplicate of an earlier finding in the same file/category.",
                    }
                )
                continue

            # 5. Evidence Generation — mandatory publication gate.
            # A finding without source evidence is never marked verified.
            evidence = await self.evidence_engine.generate(finding, repo_path)
            if not evidence:
                metrics["false_positives_filtered"] += 1
                metrics["rejected_findings"] += 1
                metrics["false_positive_reports"].append(
                    {
                        "finding_id": finding.get("id", str(uuid.uuid4())),
                        "finding": finding,
                        "reason_category": "NO_EVIDENCE",
                        "details": "No source evidence could be extracted for this finding location.",
                    }
                )
                continue

            # 6. Claim-vs-snippet support. Evidence proves the location exists;
            # this check asks whether the cited snippet has anything to do with
            # the claim. It is a soft signal (never a proof of correctness):
            # a clearly unrelated snippet lowers confidence and can reject an
            # already-weak finding, but a plausible one is not a guarantee.
            claim_supported = _claim_supported_by_snippet(finding, evidence)
            finding["claim_supported"] = claim_supported
            if claim_supported is False:
                metrics["unsupported_evidence"] = (
                    metrics.get("unsupported_evidence", 0) + 1
                )
                finding["confidence"] = max(0.0, finding["confidence"] - 0.15)
                if finding["confidence"] <= self.confidence_engine.THRESHOLD_REJECT:
                    metrics["false_positives_filtered"] += 1
                    metrics["rejected_findings"] += 1
                    metrics["false_positive_reports"].append(
                        {
                            "finding_id": finding.get("id", str(uuid.uuid4())),
                            "finding": finding,
                            "reason_category": "UNSUPPORTED_EVIDENCE",
                            "details": "Cited snippet does not relate to the finding claim.",
                        }
                    )
                    continue

            finding["evidence"] = [evidence]
            finding["verified"] = True
            verified_findings.append(finding)
            seen_near.append(
                (
                    str(finding.get("file_path") or ""),
                    str(finding.get("category") or "").upper(),
                    _norm_desc(str(finding.get("description") or "")),
                    finding.get("line_number")
                    if isinstance(finding.get("line_number"), int)
                    else None,
                )
            )
            metrics["verified_findings"] += 1
            total_confidence += finding["confidence"]

        if verified_findings:
            metrics["avg_confidence"] = total_confidence / len(verified_findings)

        metrics["verification_duration_ms"] = int((time.time() - start_time) * 1000)

        return verified_findings, metrics


pipeline = VerificationPipeline()
