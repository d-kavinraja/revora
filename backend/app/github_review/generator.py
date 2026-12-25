import logging

from app.github_review.models import GitHubReviewComment, GitHubReviewSummary
from app.security.content_guard import sanitize_output
from app.verification.models import VerificationResult

logger = logging.getLogger(__name__)

SEVERITY_EMOJI = {
    "critical": "🔴",
    "high": "🟠",
    "medium": "🟡",
    "low": "🔵",
}

ISSUE_TYPE_EMOJI = {
    "bug": "🐛",
    "security": "🔒",
    "performance": "⚡",
    "style": "🎨",
    "improvement": "💡",
}


class GitHubReviewGenerator:
    """Converts verified findings to GitHub PR review format."""

    async def generate(
        self,
        verified: VerificationResult,
        pr_title: str = "",
        repo_summary: str = "",
        usage_stats: dict | None = None,
        duration_ms: float = 0,
        reviewed_commit: str | None = None,
    ) -> GitHubReviewSummary:
        incomplete_reason = self._incomplete_reason(verified)
        risk_score = self._calculate_risk_score(verified, incomplete_reason)
        summary_body = self._build_summary(
            verified,
            risk_score,
            pr_title,
            usage_stats,
            duration_ms,
            incomplete_reason=incomplete_reason,
            reviewed_commit=reviewed_commit,
        )
        comments = self._build_comments(verified)

        # Output-side defense: model output may echo injected instructions or
        # secrets from untrusted repository content. Sanitize before anything
        # can be published to the pull request.
        summary_body = sanitize_output(summary_body)
        comments = [
            GitHubReviewComment(
                path=comment.path,
                body=sanitize_output(comment.body),
                line=comment.line,
            )
            for comment in comments
        ]

        event = "COMMENT"
        if risk_score == "critical" or risk_score == "high":
            event = "REQUEST_CHANGES"

        # A pre-existing defect is context, not a regression of this PR: it is
        # shown and labelled, but never blocks. Unknown origin (no diff) is not
        # silently treated as introduced either.
        if not any(f.introduced_by_pr is True for f in verified.findings):
            event = "COMMENT"

        # Fail-closed: APPROVE only for a genuinely valid empty structured
        # review. Parse failures, truncated model output, and verification
        # errors must never look like approval (or "code looks good").
        if (
            not verified.findings
            and verified.total_findings == 0
            and getattr(verified, "parse_ok", True)
            and not getattr(verified, "llm_truncated", False)
            and not getattr(verified, "verification_error", None)
            and not getattr(verified, "untrusted_instruction_detected", False)
        ):
            event = "APPROVE"

        return GitHubReviewSummary(
            body=summary_body,
            event=event,
            risk_score=risk_score,
            comments=comments,
            stats={
                "total_findings": verified.total_findings,
                "verified_count": verified.verified_count,
                "rejected_count": verified.rejected_count,
                "avg_confidence": round(verified.avg_confidence, 2),
            },
        )

    @staticmethod
    def _incomplete_reason(verified: VerificationResult) -> str | None:
        if getattr(verified, "verification_error", None):
            return (
                "verification could not be completed "
                f"({getattr(verified, 'verification_error', None)})"
            )
        if getattr(verified, "llm_truncated", False):
            return "the model response was truncated before completion"
        if not getattr(verified, "parse_ok", True):
            return "the model response did not contain a valid structured finding set"
        if not verified.findings and verified.total_findings > 0:
            return "no candidate finding passed verification"
        return None

    def _calculate_risk_score(
        self, verified: VerificationResult, incomplete_reason: str | None = None
    ) -> str:
        """Risk of *this PR*, from the defects this PR introduces.

        Documented policy:

        * Only findings marked ``introduced_by_pr is True`` raise risk above
          ``low`` and can block. A single introduced critical -> ``critical``;
          a single introduced high -> ``high`` (one genuine high-severity
          regression is enough to request changes); five or more introduced
          findings -> ``medium``.
        * Pre-existing findings (``False``) and findings of unknown origin
          (``None``, e.g. no diff available) are context. They can raise the
          label to at most ``medium`` and never produce REQUEST_CHANGES.
        * An incomplete review with no findings is ``medium`` - unknown must
          never be displayed as low risk or approval.
        """
        if incomplete_reason and not verified.findings:
            # Unknown risk must not be presented as low risk or approval.
            return "medium"
        if (
            getattr(verified, "untrusted_instruction_detected", False)
            and not verified.findings
        ):
            # Instruction-like PR content means the clean-looking result is
            # not trustworthy enough to be labelled low risk.
            return "medium"
        if not verified.findings:
            return "low"

        introduced = [f for f in verified.findings if f.introduced_by_pr is True]
        other = [f for f in verified.findings if f.introduced_by_pr is not True]

        def _has(severity: str, items: list) -> bool:
            return any(str(f.severity).strip().lower() == severity for f in items)

        if _has("critical", introduced):
            return "critical"
        if _has("high", introduced):
            return "high"
        if _has("medium", introduced) or len(introduced) >= 5:
            return "medium"
        if introduced:
            return "low"

        # No introduced findings: context-only review.
        if _has("critical", other) or _has("high", other):
            return "medium"
        return "low"

    def _build_summary(
        self,
        verified: VerificationResult,
        risk_score: str,
        pr_title: str,
        usage_stats: dict | None,
        duration_ms: float,
        *,
        incomplete_reason: str | None = None,
        reviewed_commit: str | None = None,
    ) -> str:
        sections = []

        # Risk header
        risk_emoji = {"low": "✅", "medium": "⚠️", "high": "🔶", "critical": "🔴"}
        sections.append("## Revora AI Review\n")
        sections.append(
            f"**Risk Assessment: {risk_emoji.get(risk_score, '❓')} {risk_score.upper()}**\n"
        )

        # Summary
        if incomplete_reason:
            sections.append("### Summary\n")
            sections.append(
                "⚠️ **Automated review incomplete:** "
                f"{incomplete_reason}. No approval was issued; treat this result "
                "as incomplete and re-run the review.\n"
            )
        if not verified.findings:
            if getattr(verified, "untrusted_instruction_detected", False):
                sections.append("### Summary\n")
                sections.append(
                    "⚠️ **Approval withheld:** the PR text or diff contained "
                    "instruction-like content. It was treated as untrusted data, "
                    "and no approval is issued from this run.\n"
                )
            elif not incomplete_reason:
                sections.append("### Summary\n")
                sections.append("No significant issues found. The code looks good! ✅\n")
        else:
            sections.append("### Summary\n")
            sections.append(
                f"Found **{len(verified.findings)}** verified issues across the changed files.\n"
            )
            if getattr(verified, "untrusted_instruction_detected", False):
                sections.append(
                    "⚠️ Untrusted instruction-like content was also detected and "
                    "treated as data; findings below are based on verified code "
                    "analysis only.\n"
                )
            preexisting = sum(
                1 for f in verified.findings if f.introduced_by_pr is False
            )
            if preexisting:
                sections.append(
                    f"{preexisting} of these are pre-existing or on context "
                    "lines and do not block this PR.\n"
                )

            # Group by type
            by_type = {}
            for f in verified.findings:
                by_type.setdefault(f.issue_type, []).append(f)

            for issue_type, findings in by_type.items():
                emoji = ISSUE_TYPE_EMOJI.get(issue_type, "•")
                sections.append(f"### {emoji} {issue_type.title()} Findings\n")
                for finding in findings:
                    sev = SEVERITY_EMOJI.get(finding.severity, "•")
                    loc = f"`{finding.file_path}`"
                    if finding.line_number:
                        loc += f" line {finding.line_number}"

                    title_str = (
                        f" **{finding.title}**"
                        if getattr(finding, "title", None)
                        else ""
                    )
                    introduced = getattr(finding, "introduced_by_pr", None)
                    origin = (
                        " · introduced by this PR"
                        if introduced is True
                        else " · pre-existing/context"
                        if introduced is False
                        else ""
                    )
                    sections.append(
                        f"- {sev} **[{finding.severity.upper()}]**{title_str} at {loc}{origin}"
                    )

                    desc = finding.description.strip().replace("\n", "\n  ")
                    sections.append(f"  {desc}")
                    if finding.suggestion:
                        sug = (
                            finding.suggestion[0]
                            if isinstance(finding.suggestion, list)
                            else finding.suggestion
                        )
                        sug = sug.strip().replace("\n", "\n    ")
                        sections.append(f"  > 💡 **Suggestion:**\n    {sug}")
                    sections.append("")

        # Positive feedback
        sections.append("### Positive Feedback\n")
        if incomplete_reason:
            sections.append(
                "This review is incomplete, so no positive conclusion is made.\n"
            )
        elif getattr(verified, "untrusted_instruction_detected", False):
            sections.append(
                "Untrusted instruction-like content required withholding "
                "approval, so no positive conclusion is made for this run.\n"
            )
        elif verified.verified_count == 0 and verified.total_findings == 0:
            sections.append("The code follows good practices. No issues detected.\n")
        else:
            sections.append("Code structure and organization look solid.\n")

        # Footer
        sections.append("---")
        footer_parts = []
        if usage_stats:
            footer_parts.append(
                f"*Tokens: {usage_stats.get('input_tokens', 0)} in / {usage_stats.get('output_tokens', 0)} out*"
            )
            if usage_stats.get("total_cost_usd", 0) > 0:
                footer_parts.append(f"*Cost: ${usage_stats['total_cost_usd']:.4f}*")
        if duration_ms > 0:
            footer_parts.append(f"*Duration: {duration_ms/1000:.1f}s*")
        if reviewed_commit:
            footer_parts.append(f"*Reviewed commit: `{reviewed_commit[:12]}`*")
        if footer_parts:
            sections.append(" | ".join(footer_parts))
        sections.append("*Reviewed by Revora AI*")

        return "\n".join(sections)

    def _build_comments(
        self, verified: VerificationResult
    ) -> list[GitHubReviewComment]:
        comments = []
        for finding in verified.findings:
            body_parts = []
            sev = SEVERITY_EMOJI.get(finding.severity, "•")
            title_str = (
                f" **{finding.title}**" if getattr(finding, "title", None) else ""
            )
            origin = ""
            introduced = getattr(finding, "introduced_by_pr", None)
            if introduced is True:
                origin = "\n\n_Introduced by this PR._"
            elif introduced is False:
                origin = "\n\n_Pre-existing or context line (not added by this PR)._"
            body_parts.append(
                f"{sev} **{finding.severity.upper()}**{title_str}\n\n{finding.description}{origin}"
            )
            if finding.suggestion:
                sug = (
                    finding.suggestion[0]
                    if isinstance(finding.suggestion, list)
                    else finding.suggestion
                )
                body_parts.append(f"\n> 💡 **Suggestion:**\n> {sug}")

            comments.append(
                GitHubReviewComment(
                    path=finding.file_path,
                    body="\n".join(body_parts),
                    line=finding.line_number,
                )
            )

        return comments


github_review_generator = GitHubReviewGenerator()
