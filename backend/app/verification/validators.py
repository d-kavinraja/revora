import os
import re
from dataclasses import dataclass
from typing import Any

import aiofiles

from app.utils.security import safe_join

MAX_FILE_READ_BYTES = 1024 * 1024  # 1MB limit


@dataclass
class ValidationResult:
    is_valid: bool
    evidence: str
    score_modifier: float = 0.0


class BaseValidator:
    async def validate(
        self, finding: dict[str, Any], repo_path: str, context: dict[str, Any]
    ) -> ValidationResult:
        raise NotImplementedError


class RepositoryValidator(BaseValidator):
    def _find_actual_file(self, repo_path: str, file_path: str) -> str:
        """Resolve the cited path without guessing between same-named files.

        Exact repository-relative paths win; a suffix match is accepted only
        when it is unique. The previous unconditional basename walk could
        validate a finding against an unrelated file that merely shared a
        name.
        """
        try:
            full_path = safe_join(repo_path, file_path)
        except ValueError:
            return file_path
        if os.path.isfile(full_path):
            return file_path

        normalized = file_path.replace("\\", "/").strip("/")
        candidates = []
        for root, _dirs, files in os.walk(repo_path):
            for name in files:
                candidate = os.path.join(root, name)
                relative = os.path.relpath(candidate, repo_path).replace(os.sep, "/")
                if relative == normalized or relative.endswith("/" + normalized):
                    candidates.append(relative)
        return candidates[0] if len(candidates) == 1 else file_path

    async def validate(
        self, finding: dict[str, Any], repo_path: str, context: dict[str, Any]
    ) -> ValidationResult:
        file_path = finding.get("file_path", "")
        line_number = finding.get("line_number")

        file_path = self._find_actual_file(repo_path, file_path)
        try:
            full_path = safe_join(repo_path, file_path)
        except ValueError:
            return ValidationResult(
                is_valid=False,
                evidence="Path traversal attempt detected",
                score_modifier=-0.5,
            )

        if not os.path.isfile(full_path):
            # Check if this file is in the PR's changed files before penalizing.
            # Path mismatches (relative vs absolute) are common but the file is real.
            changed_files = context.get("changed_files", [])
            normalized = file_path.replace("\\", "/").lstrip("./")

            def _same_path(other: object) -> bool:
                candidate = str(other).replace("\\", "/").lstrip("./")
                return candidate == normalized or candidate.endswith("/" + normalized)

            is_changed = any(_same_path(cf) for cf in changed_files)
            if is_changed:
                return ValidationResult(
                    is_valid=True,
                    evidence=f"File {file_path} not found at exact path but is in the PR changed files",
                    score_modifier=-0.1,
                )
            return ValidationResult(
                is_valid=False,
                evidence=f"File {file_path} does not exist in repository.",
                score_modifier=-0.5,
            )

        if isinstance(line_number, int) and not isinstance(line_number, bool):
            try:
                # Check file size before reading to avoid OOM
                file_size = os.path.getsize(full_path)
                if file_size > MAX_FILE_READ_BYTES:
                    return ValidationResult(
                        is_valid=True,
                        evidence=f"File {file_path} exists, but is too large to verify line numbers (>{MAX_FILE_READ_BYTES} bytes)",
                        score_modifier=0.0,
                    )

                async with aiofiles.open(
                    full_path, "r", encoding="utf-8", errors="ignore"
                ) as f:
                    lines = await f.readlines()

                if 0 < line_number <= len(lines):
                    return ValidationResult(
                        is_valid=True,
                        evidence=f"Verified line {line_number} in {file_path}",
                        score_modifier=0.25,
                    )
                else:
                    return ValidationResult(
                        is_valid=False,
                        evidence=f"Line {line_number} is out of bounds for {file_path}",
                        score_modifier=-0.3,
                    )
            except Exception as e:
                return ValidationResult(
                    is_valid=False,
                    evidence=f"Could not read file {file_path}: {e!s}",
                    score_modifier=-0.2,
                )

        return ValidationResult(
            is_valid=True,
            evidence=f"Verified file {file_path} exists",
            score_modifier=0.0,
        )


class SecurityValidator(BaseValidator):
    """Runs lightweight security checks or delegates to external tools (Semgrep/Bandit)."""

    async def validate(
        self, finding: dict[str, Any], repo_path: str, context: dict[str, Any]
    ) -> ValidationResult:
        if finding.get("category") != "SECURITY":
            return ValidationResult(
                is_valid=True, evidence="Not a security finding", score_modifier=0.0
            )

        file_path = finding.get("file_path", "")
        line_number = finding.get("line_number")

        try:
            full_path = safe_join(repo_path, file_path)
        except ValueError:
            return ValidationResult(
                is_valid=False,
                evidence="Path traversal attempt detected",
                score_modifier=-0.5,
            )

        import asyncio
        import json

        req_exists = await asyncio.to_thread(os.path.exists, full_path)
        if not req_exists:
            return ValidationResult(
                is_valid=False,
                evidence="Target file missing for security scan",
                score_modifier=-0.5,
            )

        try:
            # Run Semgrep without telemetry/version checks and with a minimal
            # environment so untrusted PR code cannot read provider secrets
            # from validator subprocesses.
            safe_env = {
                key: os.environ[key]
                for key in (
                    "PATH",
                    "HOME",
                    "TMPDIR",
                    "TEMP",
                    "TMP",
                    "SYSTEMROOT",
                    "LANG",
                )
                if key in os.environ
            }
            process = await asyncio.create_subprocess_exec(
                "semgrep",
                "scan",
                "--json",
                "-q",
                "--metrics=off",
                "--disable-version-check",
                "--config",
                "p/security-audit",
                full_path,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=repo_path,
                env=safe_env,
            )

            try:
                stdout, stderr = await asyncio.wait_for(
                    process.communicate(), timeout=30.0
                )
            except TimeoutError:
                process.kill()
                return ValidationResult(
                    is_valid=True,
                    evidence="Semgrep scan timed out (assuming safe or unverifiable)",
                    score_modifier=0.0,
                )

            if stdout:
                result_json = json.loads(stdout.decode())
                results = result_json.get("results", [])

                # Check if semgrep flagged the same file/line
                matched_rule = None
                for res in results:
                    # Match line number loosely (e.g. +/- 5 lines of the LLM finding)
                    semgrep_line = res.get("start", {}).get("line")
                    if (
                        semgrep_line
                        and isinstance(line_number, int)
                        and abs(semgrep_line - line_number) <= 5
                    ):
                        matched_rule = res.get("check_id")
                        break

                if matched_rule:
                    return ValidationResult(
                        is_valid=True,
                        evidence=f"Security issue verified by Semgrep rule: {matched_rule}",
                        score_modifier=0.4,
                    )

            # If semgrep didn't find anything, we don't necessarily reject the LLM finding
            # (since Semgrep might not cover all cases), but we don't boost it either.
            return ValidationResult(
                is_valid=True,
                evidence="Security check inconclusive via static analysis",
                score_modifier=0.0,
            )

        except FileNotFoundError:
            # Semgrep not installed: never invent a positive security boost.
            return ValidationResult(
                is_valid=True,
                evidence="Semgrep unavailable; security finding remains unconfirmed by static analysis",
                score_modifier=0.0,
            )
        except Exception as e:
            return ValidationResult(
                is_valid=True,
                evidence=f"Security scan failed: {e!s}",
                score_modifier=0.0,
            )


class PerformanceValidator(BaseValidator):
    """Validates performance-related findings like N+1 queries or O(n^2) loops."""

    async def validate(
        self, finding: dict[str, Any], repo_path: str, context: dict[str, Any]
    ) -> ValidationResult:
        if finding.get("category") != "PERFORMANCE":
            return ValidationResult(
                is_valid=True, evidence="Not a performance finding", score_modifier=0.0
            )

        # No deterministic performance analyzer is available; readiness of the
        # cited source location is already checked by RepositoryValidator.
        return ValidationResult(
            is_valid=True,
            evidence="No deterministic performance analyzer; confidence based on source validation only",
            score_modifier=0.0,
        )


class ArchitectureValidator(BaseValidator):
    """Validates architecture findings."""

    async def validate(
        self, finding: dict[str, Any], repo_path: str, context: dict[str, Any]
    ) -> ValidationResult:
        if finding.get("category") != "ARCHITECTURE":
            return ValidationResult(
                is_valid=True,
                evidence="Not an architecture finding",
                score_modifier=0.0,
            )

        return ValidationResult(
            is_valid=True,
            evidence="No deterministic architecture analyzer; confidence based on source validation only",
            score_modifier=0.0,
        )


class RuleValidator(BaseValidator):
    """Validates against organizational rules and coding standards."""

    async def validate(
        self, finding: dict[str, Any], repo_path: str, context: dict[str, Any]
    ) -> ValidationResult:
        return ValidationResult(
            is_valid=True,
            evidence="No repository-rule match analyzer; confidence based on source validation only",
            score_modifier=0.0,
        )


# Purely generic review prose with no defect mechanism. These are preferences,
# not findings, unless the same text also names a concrete mechanism.
_GENERIC_RECOMMENDATION_RE = re.compile(
    r"\b("
    r"consider (adding|using|improving|refactoring)|"
    r"(improve|add|enhance|increase) (the )?(error handling|validation|readability|"
    r"maintainability|documentation|logging|naming)|"
    r"could be (cleaner|better|improved|simplified)|"
    r"more efficient implementation|"
    r"best practice|"
    r"might want to|"
    r"it would be (better|good) to"
    r")\b",
    re.IGNORECASE,
)

# Words that describe a concrete failure mode, a measurable consequence, or an
# explicit rule. A generic-sounding sentence carrying one of these is a real
# claim and is not penalised as boilerplate.
_MECHANISM_RE = re.compile(
    r"\b("
    r"null|none|undefined|nil|"
    r"race|deadlock|reentran|not thread.?safe|"
    r"overflow|underflow|out of bounds|off.by.one|"
    r"exception|traceback|panic|crash|"
    r"leak|unbounded|unclosed|"
    r"injection|xss|csrf|ssrf|traversal|deserializ|"
    r"n\+1|o\(n|quadratic|exponential|blocking (call|io)|await in loop|"
    r"dead code|circular|tight coupling|layer violation|"
    r"convention|policy|standard|must not|violates"
    r")\b",
    re.IGNORECASE,
)

# Category-specific vocabulary. When a finding claims a category but shows
# none of its signals (and no mechanism), it is treated as unsupported.
_CATEGORY_SIGNALS = {
    "PERFORMANCE": re.compile(
        r"\b(query|loop|iteration|allocat|memory|cpu|latency|throughput|"
        r"index|scan|copy|cache|await|concurren|n\+1|o\(n|complexity)\b",
        re.IGNORECASE,
    ),
    "ARCHITECTURE": re.compile(
        r"\b(layer|coupl|depend|circular|module|boundary|responsibilit|"
        r"abstraction|interface|import|component|service)\b",
        re.IGNORECASE,
    ),
    "SECURITY": re.compile(
        r"\b(secret|credential|token|password|auth|permission|sanitiz|escape|"
        r"validate|trust|untrusted|injection|xss|csrf|ssrf|traversal|encrypt|"
        r"hash|signature|verify)\b",
        re.IGNORECASE,
    ),
    "BUG": re.compile(
        r"\b(none|null|undefined|uninitialized|initialized|assigned|raise|error|fail|wrong|incorrect|missing|"
        r"off.by.one|condition|branch|state|race|deadlock|overflow|handler|"
        r"exception|return)\b",
        re.IGNORECASE,
    ),
    "RULE": re.compile(
        r"\b(rule|convention|policy|standard|lint|style|naming|must|forbidden)\b",
        re.IGNORECASE,
    ),
}


class SpecificityValidator(BaseValidator):
    """Category-aware check that a finding is a claim, not a preference.

    This validator never asserts that a finding is *true* - it only rejects
    text that expresses a generic preference with no failure mechanism, and
    category claims that carry none of that category's signals. A concrete
    mechanism or an explicit rule always keeps a finding alive, even when the
    wording is generic.
    """

    async def validate(
        self, finding: dict[str, Any], repo_path: str, context: dict[str, Any]
    ) -> ValidationResult:
        description = str(finding.get("description") or "").strip()
        category = str(finding.get("category") or "").upper()

        if len(description) < 20:
            return ValidationResult(
                is_valid=False,
                evidence="Finding is too vague to act on (description under 20 characters)",
                score_modifier=-0.35,
            )

        has_mechanism = bool(_MECHANISM_RE.search(description))
        generic = bool(_GENERIC_RECOMMENDATION_RE.search(description))
        signals = _CATEGORY_SIGNALS.get(category)
        has_category_signal = bool(signals.search(description)) if signals else True

        if generic and not has_mechanism:
            return ValidationResult(
                is_valid=False,
                evidence="Generic recommendation without a concrete failure mechanism",
                score_modifier=-0.45,
            )
        if not has_category_signal and not has_mechanism:
            return ValidationResult(
                is_valid=False,
                evidence=(
                    f"{category or 'Uncategorised'} finding lacks any "
                    "category-specific signal or failure mechanism"
                ),
                score_modifier=-0.3,
            )
        return ValidationResult(
            is_valid=True,
            evidence="Finding states a specific, category-consistent claim",
            score_modifier=0.0,
        )
