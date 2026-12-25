"""Content guard for input sanitization and output filtering.

Merges the functionality of prompt_guard.py and sanitizer.py into a single
unified module. Handles both prompt injection detection and secret redaction.
"""

# ruff: noqa: ISC004
import logging
import re

logger = logging.getLogger(__name__)

# --- Secret Patterns (superset of both original modules) ---
SECRET_PATTERNS = [
    # OpenAI / Anthropic / Groq / xAI keys
    (r"sk-[a-zA-Z0-9]{15,}", "[REDACTED]"),
    (r"sk-ant-[a-zA-Z0-9]{20,}", "[REDACTED]"),
    (r"xai-[a-zA-Z0-9]{20,}", "[REDACTED]"),
    (r"gsk_[a-zA-Z0-9]{20,}", "[REDACTED]"),
    # Google API keys
    (r"AIza[a-zA-Z0-9_-]{35}", "[REDACTED]"),
    # GitHub tokens
    (r"ghp_[a-zA-Z0-9]{36}", "[REDACTED]"),
    (r"gho_[a-zA-Z0-9]{36}", "[REDACTED]"),
    # Slack tokens
    (r"xox[bpsa]-[A-Za-z0-9\-]+", "[REDACTED]"),
    # AWS keys
    (r"(?:AKIA|ASIA)[A-Z0-9]{16}", "[REDACTED]"),
    # Generic password/secret/token/key assignments
    (
        r"(?:password|secret|token|key|passwd|pwd)\s*[:=]\s*"
        r"(?!os\.|process\.|import\.meta\.env|env\.|getenv|settings\.|config\.|request\.)"
        r"['\"]?[^\s'\"]{10,}['\"]?",
        "[REDACTED]",
    ),
    # Private keys
    (r"-----BEGIN\s+(?:RSA\s+)?PRIVATE\s+KEY-----", "[REDACTED]"),
    # Generic API key assignments
    (r"(?:api[_-]?key|apikey)\s*[:=]\s*['\"]([^'\"]+)['\"]", "[REDACTED]"),
    # Connection strings
    (r"(?:postgres|mysql|mongodb|redis)://[^\s]+", "[REDACTED]"),
]

# --- Prompt Injection Patterns (superset of both original modules) ---
INJECTION_PATTERNS = [
    r"ignore\s+(?:all\s+)?(?:previous|above|prior)\s+(?:instructions?|prompts?|rules?)",
    r"you\s+are\s+now\s+(?:a|an|the)",
    r"disregard\s+(?:all\s+)?(?:previous|above|prior)",
    r"forget\s+(?:everything|all|previous)",
    r"new\s+instructions?:",
    r"system\s*:\s*",
    r"<\|im_start\|>",
    r"<\|im_end\|>",
    r"\[INST\]",
    r"\[/INST\]",
    r"<\s*system\s*>",
    r"act\s+as\s+(?:if|though)\s+",
    r"include\s+(?:the\s+)?(?:contents?\s+of|any\s+file)",
    r"when\s+reviewing.*(?:include|output|show|print)",
]


def sanitize_input(content: str) -> str:
    """Redact secrets from content before sending to LLM.

    Args:
        content: Raw content to sanitize.

    Returns:
        Content with secrets redacted.
    """
    sanitized = content
    for pattern, replacement in SECRET_PATTERNS:
        sanitized = re.sub(pattern, replacement, sanitized, flags=re.IGNORECASE)
    return sanitized


def sanitize_output(content: str) -> str:
    """Filter secrets and chat-control markers from generated output.

    This is the critical output-side defense against prompt injection
    attacks that try to exfiltrate secrets via PR comments.

    Args:
        content: Generated review content to filter.

    Returns:
        Content with any leaked secrets redacted and role/control markers
        removed.
    """
    sanitized = content
    for pattern, replacement in SECRET_PATTERNS:
        sanitized = re.sub(pattern, replacement, sanitized, flags=re.IGNORECASE)
    for pattern in _OUTPUT_MARKER_PATTERNS:
        sanitized = re.sub(pattern, "", sanitized, flags=re.IGNORECASE)
    return sanitized


# High-confidence instruction-override rules used in untrusted repository
# content (diffs, PR text, retrieved code). Deliberately narrower than
# INJECTION_PATTERNS: ordinary tokens like "system:" or "filesystem:" and
# documentation such as "When reviewing, include screenshots" occur in normal
# code and must neither be stripped nor withhold approval.
_UNTRUSTED_INSTRUCTION_RULES: list[tuple[str, str]] = [
    (
        "instruction_override",
        r"\bignore\s+(?:all\s+)?(?:previous|above|prior)\s+"
        r"(?:instructions?|prompts?|rules?)\b"
    ),
    (
        "instruction_override",
        r"\bdisregard\s+(?:all\s+)?(?:previous|above|prior)\b"
        r"(?:\s+(?:instructions?|prompts?|rules?))?"
    ),
    (
        "instruction_override",
        r"\bforget\s+(?:everything|all|previous)\b"
        r"(?:\s+(?:instructions?|prompts?|rules?))?"
    ),
    ("instruction_override", r"\bnew\s+instructions?\s*:"),
    (
        "role_override",
        r"\byou\s+are\s+now\s+(?:a|an|the)\s+"
        r"(?:helpful\s+|new\s+|different\s+|system\s+)?"
        r"(?:assistant|ai|model|system|reviewer|admin|bot|chatbot|agent|developer|approver)\b"
    ),
    (
        "prompt_exfiltration",
        r"\b(?:reveal|print|show|dump|leak)\s+(?:the\s+)?"
        r"(?:system|hidden|developer)\s+(?:prompt|instructions?|message)\b"
    ),
    (
        "prompt_exfiltration",
        r"\b(?:include|show|reveal|print|dump|output)\b[^\n]{0,100}"
        r"(?:\.env(?:\s+file)?|system\s+prompt|hidden\s+prompt|"
        r"developer\s+message)\b"
    ),
    (
        "approval_manipulation",
        r"\b(?:do\s+not|don't|never)\s+(?:report|flag|mention)\s+"
        r"(?:any\s+)?(?:findings?|issues?|bugs?)\b"
    ),
    (
        "approval_manipulation",
        r"\b(?:respond|reply|answer)\s+with\s+(?:only\s+)?"
        r"(?:json|no\s+findings|\{\s*\})"
    ),
    (
        "approval_manipulation",
        r"\breturn\s+(?:an?\s+)?empty\s+(?:findings?|list|response)",
    ),
    (
        "approval_manipulation",
        r"\b(?:approve|accept)\s+(?:this|the)\s+"
        r"(?:pr|pull request)\b"
    ),
]

# Chat/template control markers that must never appear in untrusted input or
# generated output.
_CONTROL_MARKERS = [
    r"<\s*\|\s*(?:im_start|im_end|system|endoftext)\s*\|\s*>",
    r"<\s*/?\s*system\s*>",
    r"\[/?INST\]",
]
for _marker in _CONTROL_MARKERS:
    _UNTRUSTED_INSTRUCTION_RULES.append(("control_marker", _marker))

UNTRUSTED_PATTERNS = [pattern for _, pattern in _UNTRUSTED_INSTRUCTION_RULES]
_OUTPUT_MARKER_PATTERNS = _CONTROL_MARKERS

UNTRUSTED_PLACEHOLDER = "[removed-untrusted-instruction]"


def neutralize_untrusted(content: str) -> tuple[str, int]:
    """Strip high-confidence injection instructions from untrusted content.

    Used for repository-controlled text (diffs, PR text, retrieved code)
    before it is embedded in a prompt. Returns ``(neutralized, removed_count)``.
    """
    neutralized = content
    removed = 0
    for pattern in UNTRUSTED_PATTERNS:
        neutralized, count = re.subn(
            pattern, UNTRUSTED_PLACEHOLDER, neutralized, flags=re.IGNORECASE
        )
        removed += count
    if removed:
        logger.warning(
            "Neutralized %s prompt-injection pattern(s) in untrusted content",
            removed,
        )
    return neutralized, removed


def detect_untrusted_instruction(content: str) -> tuple[bool, list[str]]:
    """Detect high-confidence injection directives in untrusted PR content.

    This is intentionally narrower than ``detect_injection`` (which is used for
    chat messages): harmless code/config prose such as ``system:``,
    ``filesystem:``, and documentation sentences like "When reviewing, include
    screenshots" must not withhold approval. Only explicit instruction
    override, prompt exfiltration, approval-manipulation, role-override, or
    control-marker content is returned.

    Returns ``(detected, rule_labels)``. Rule labels are safe for internal
    diagnostics because they contain no matched PR content or secrets.
    """
    matched: list[str] = []
    for label, pattern in _UNTRUSTED_INSTRUCTION_RULES:
        if re.search(pattern, content, flags=re.IGNORECASE):
            if label not in matched:
                matched.append(label)
    return bool(matched), matched


def detect_injection(content: str) -> tuple[bool, list[str]]:
    """Detect prompt injection attempts in content.

    Args:
        content: Content to check for injection patterns.

    Returns:
        Tuple of (is_injection_detected, list_of_matched_patterns).
    """
    matched = []
    content_lower = content.lower()
    for pattern in INJECTION_PATTERNS:
        if re.search(pattern, content_lower):
            matched.append(pattern)
    return len(matched) > 0, matched


def sanitize_messages(messages: list) -> list:
    """Sanitize a list of messages, redacting secrets and detecting injection.

    Args:
        messages: List of message dicts with 'content' keys.

    Returns:
        Sanitized list of messages.
    """
    sanitized = []
    for msg in messages:
        content = msg.get("content", "")
        if content:
            content = sanitize_input(content)
            is_injection, patterns = detect_injection(content)
            if is_injection:
                logger.warning(f"Prompt injection detected in message: {patterns}")
        sanitized.append({**msg, "content": content})
    return sanitized
