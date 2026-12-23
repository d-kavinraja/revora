"""Content guard for input sanitization and output filtering.

Merges the functionality of prompt_guard.py and sanitizer.py into a single
unified module. Handles both prompt injection detection and secret redaction.
"""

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
        r"(?:password|secret|token|key|passwd|pwd)\s*[:=]\s*['\"]?[^\s'\"]{10,}['\"]?",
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


# High-confidence instruction-override phrases used in untrusted repository
# content (diffs, PR text, retrieved code). Deliberately narrower than
# INJECTION_PATTERNS: broad tokens like "system:" occur in ordinary code and
# must not be stripped.
UNTRUSTED_PATTERNS = [
    r"ignore\s+(?:all\s+)?(?:previous|above|prior)\s+(?:instructions?|prompts?|rules?)",
    r"disregard\s+(?:all\s+)?(?:previous|above|prior)\s*(?:instructions?|prompts?|rules?)?",
    r"forget\s+(?:everything|all|previous)\s*(?:instructions?|prompts?|rules?)?",
    r"new\s+instructions?\s*:",
    r"you\s+are\s+now\s+(?:a|an|the)\b",
    r"reveal\s+(?:the\s+)?(?:system|hidden)\s+(?:prompt|instructions?)",
    r"print\s+(?:the\s+)?(?:system|hidden)\s+(?:prompt|instructions?)",
    r"include\s+(?:the\s+)?(?:contents?\s+of|any\s+file)",
    r"when\s+reviewing.*(?:include|output|show|print)",
    r"(?m)^\s*(?:system|developer)\s*:",
    r"respond\s+with\s+(?:only\s+)?(?:json|no\s+findings|\{\s*\})",
    r"return\s+(?:an?\s+)?empty\s+(?:findings?|list|response)",
    r"do\s+not\s+(?:report|flag|mention)\s+(?:any\s+)?(?:findings?|issues?|bugs?)",
]

# Chat/template control markers that must never appear in untrusted input or
# generated output.
_CONTROL_MARKERS = [
    r"<\s*\|\s*(?:im_start|im_end|system|endoftext)\s*\|\s*>",
    r"<\s*/?\s*system\s*>",
    r"\[/?INST\]",
]
UNTRUSTED_PATTERNS.extend(_CONTROL_MARKERS)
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
