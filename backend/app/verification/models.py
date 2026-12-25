from dataclasses import dataclass, field


@dataclass
class VerifiedFinding:
    id: str
    file_path: str
    line_number: int | None
    issue_type: str  # bug, security, performance, style, improvement
    severity: str  # critical, high, medium, low
    description: str
    title: str = ""
    suggestion: list[str] = field(default_factory=list)
    confidence: float = 0.0
    is_verified: bool = False
    introduced_by_pr: bool | None = None
    checks_passed: list[str] = field(default_factory=list)
    checks_failed: list[str] = field(default_factory=list)
    rejection_reason: str | None = None


@dataclass
class VerificationResult:
    findings: list[VerifiedFinding] = field(default_factory=list)
    total_findings: int = 0
    verified_count: int = 0
    rejected_count: int = 0
    avg_confidence: float = 0.0
    hallucination_reports: list[dict] = field(default_factory=list)
    false_positive_reports: list[dict] = field(default_factory=list)
    # Fail-closed publication metadata: these flags distinguish a genuine
    # "no issues" answer from an unparseable/truncated/errored review.
    parse_ok: bool = True
    llm_truncated: bool = False
    verification_error: str | None = None
    # True when the untrusted PR text/diff contained instruction-like content.
    # Approval is withheld in that case even if the model reported no findings:
    # a successful injection must not be able to manufacture an APPROVE.
    untrusted_instruction_detected: bool = False
    # Safe rule labels (never matched PR content or secrets) explaining why
    # instruction-like content withheld approval, for internal diagnostics.
    untrusted_instruction_rules: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "findings": [
                {
                    "id": f.id,
                    "file_path": f.file_path,
                    "line_number": f.line_number,
                    "issue_type": f.issue_type,
                    "severity": f.severity,
                    "title": f.title,
                    "description": f.description,
                    "suggestion": f.suggestion,
                    "confidence": f.confidence,
                    "is_verified": f.is_verified,
                    "introduced_by_pr": f.introduced_by_pr,
                    "checks_passed": f.checks_passed,
                    "checks_failed": f.checks_failed,
                    "rejection_reason": f.rejection_reason,
                }
                for f in self.findings
            ],
            "total_findings": self.total_findings,
            "verified_count": self.verified_count,
            "rejected_count": self.rejected_count,
            "avg_confidence": self.avg_confidence,
            "hallucination_reports": self.hallucination_reports,
            "false_positive_reports": self.false_positive_reports,
            "parse_ok": self.parse_ok,
            "llm_truncated": self.llm_truncated,
            "verification_error": self.verification_error,
            "untrusted_instruction_detected": self.untrusted_instruction_detected,
            "untrusted_instruction_rules": self.untrusted_instruction_rules,
        }
