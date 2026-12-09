import logging
import re

logger = logging.getLogger(__name__)

# Every family the deterministic SecretDetector recognises, so a value that
# reaches a log, a prompt or an API response can never survive as plaintext.
SECRET_PATTERNS = [
    (r"(?:api[_-]?key|apikey|api_secret)\s*[:=]\s*['\"]([^'\"]+)['\"]", "API_KEY"),
    (r"(?:client_secret|secret_key|secret)\s*[:=]\s*['\"]([^'\"]+)['\"]", "SECRET"),
    (r"(?:password|passwd|pwd)\s*[:=]\s*['\"]([^'\"]+)['\"]", "PASSWORD"),
    (r"(?:access_token|auth_token|token)\s*[:=]\s*['\"]([^'\"]+)['\"]", "TOKEN"),
    (r"-----BEGIN\s+(?:RSA\s+|EC\s+|DSA\s+)?PRIVATE\s+KEY-----", "PRIVATE_KEY"),
    (r"ghp_[A-Za-z0-9]{36}", "GITHUB_TOKEN"),
    (r"gho_[A-Za-z0-9]{36}", "GITHUB_OAUTH_TOKEN"),
    (r"(?:ghu|ghs)_[A-Za-z0-9]{36}", "GITHUB_APP_TOKEN"),
    (r"glpat-[A-Za-z0-9\-_]{20,}", "GITLAB_TOKEN"),
    (r"sk-[A-Za-z0-9]{32,}", "OPENAI_KEY"),
    (r"AIza[0-9A-Za-z\-_]{35}", "GOOGLE_KEY"),
    (r"xox[bpsa]-[A-Za-z0-9\-]+", "SLACK_TOKEN"),
    (r"https://hooks\.slack\.com/services/[A-Za-z0-9/]+", "SLACK_WEBHOOK"),
    (r"AKIA[0-9A-Z]{16}", "AWS_ACCESS_KEY"),
    (r"(?i)aws_secret_access_key\s*[:=]\s*['\"]?[A-Za-z0-9/+=]{40}", "AWS_SECRET_KEY"),
    (r"(?i)heroku.*key\s*[:=]\s*['\"]?[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}", "HEROKU_KEY"),
    (r"sk_live_[0-9a-zA-Z]{24,}", "STRIPE_KEY"),
    (r"pk_live_[0-9a-zA-Z]{24,}", "STRIPE_PUBLISHABLE_KEY"),
    (r"SK[0-9a-fA-F]{32}", "TWILIO_KEY"),
    (r"SG\.[A-Za-z0-9\-_]{22}\.[A-Za-z0-9\-_]{43}", "SENDGRID_KEY"),
    (r"key-[0-9a-zA-Z]{32}", "MAILGUN_KEY"),
    (r"(?i)(?:mysql|postgres|postgresql|mongodb|redis)://[^\s'\"]{20,}", "CONNECTION_STRING"),
    (r"eyJ[A-Za-z0-9\-_]+\.eyJ[A-Za-z0-9\-_]+\.[A-Za-z0-9\-_.+/=]+", "JWT"),
]

INJECTION_PATTERNS = [
    r"ignore\s+(?:all\s+)?(?:previous|above|prior)\s+(?:instructions?|prompts?)",
    r"you\s+are\s+now\s+(?:a|an)\s+",
    r"disregard\s+(?:all\s+)?(?:previous|above|prior)",
    r"system\s*:\s*you\s+are",
    r"<\s*system\s*>",
    r"act\s+as\s+(?:if|though)\s+",
]


def redact_secrets(text: str) -> str:
    redacted = text
    for pattern, label in SECRET_PATTERNS:
        redacted = re.sub(pattern, f"[REDACTED_{label}]", redacted, flags=re.IGNORECASE)
    return redacted


def detect_prompt_injection(text: str) -> bool:
    for pattern in INJECTION_PATTERNS:
        if re.search(pattern, text, re.IGNORECASE):
            return True
    return False


def sanitize_content(text: str) -> str:
    text = redact_secrets(text)
    if detect_prompt_injection(text):
        logger.warning("Prompt injection detected in content — blocking")
        return "[Content flagged for potential prompt injection — redacted]"
    return text


def sanitize_file_content(content: str, file_path: str) -> str:
    text = redact_secrets(content)
    if detect_prompt_injection(text):
        logger.warning(f"Prompt injection detected in {file_path} — blocking")
        return "[Content flagged for potential prompt injection — redacted]"
    return text
