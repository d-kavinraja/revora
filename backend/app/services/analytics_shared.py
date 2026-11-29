"""Shared pure primitives for the Usage and Analytics dashboards.

Single source of truth for the vocabulary and the normalisation rules that
the operational Usage dashboard and the findings Analytics dashboard both
depend on. Keeping them in one place is what stops the two surfaces from
disagreeing once they are built.

Design constraints:

* Pure. No database access, no settings lookup, no logging, no ORM models.
  Values go in and values come out, so the rules are cheap to test.
* Dialect-portable. ``day_bucket()`` compiles for PostgreSQL and SQLite,
  which is what lets a day-bucketed aggregation be covered by the SQLite
  test harness instead of only being exercised in production.
* Behaviour preserving. ``normalize_severity`` and ``normalize_category``
  reproduce the mapping already used by ``GET /dashboard/stats``, including
  the rule that a missing severity means medium, so the two dashboards
  cannot disagree.

Importing this module has no side effects.
"""

from __future__ import annotations

import hashlib
import re

from sqlalchemy import String
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.sql.functions import FunctionElement

# ------------------------------------------------------------------------- #
# Usage surfaces
# ------------------------------------------------------------------------- #

SURFACE_REVIEW = "review"
SURFACE_CHAT = "chat"
SURFACE_PERSISTENT_CHAT = "persistent_chat"
SURFACE_MODEL_LAB = "model_lab"
SURFACE_VERIFICATION = "verification"

#: Server-assigned surface label for a usage event. Deliberately distinct
#: from ``llm_request_log.feature``, which callers can influence; the
#: recorder is the only writer of this value.
SURFACES: tuple[str, ...] = (
    SURFACE_REVIEW,
    SURFACE_CHAT,
    SURFACE_PERSISTENT_CHAT,
    SURFACE_MODEL_LAB,
    SURFACE_VERIFICATION,
)

#: Rows written before surfaces existed, or carrying an unknown value.
UNCLASSIFIED_SURFACE = None

# ------------------------------------------------------------------------- #
# Usage provenance
# ------------------------------------------------------------------------- #

USAGE_SOURCE_PROVIDER = "provider"
USAGE_SOURCE_ESTIMATED = "estimated"
USAGE_SOURCE_MISSING = "missing"
USAGE_SOURCE_UNKNOWN = "unknown"

USAGE_SOURCES: tuple[str, ...] = (
    USAGE_SOURCE_PROVIDER,
    USAGE_SOURCE_ESTIMATED,
    USAGE_SOURCE_MISSING,
    USAGE_SOURCE_UNKNOWN,
)

#: Never claim more than is known: a row that predates instrumentation is
#: "unknown", not "provider".
DEFAULT_USAGE_SOURCE = USAGE_SOURCE_UNKNOWN

# ------------------------------------------------------------------------- #
# Severity and category vocabulary
# ------------------------------------------------------------------------- #

SEVERITY_CRITICAL = "critical"
SEVERITY_HIGH = "high"
SEVERITY_MEDIUM = "medium"
SEVERITY_LOW = "low"

#: Canonical lower-case severities, most serious first.
SEVERITIES: tuple[str, ...] = (
    SEVERITY_CRITICAL,
    SEVERITY_HIGH,
    SEVERITY_MEDIUM,
    SEVERITY_LOW,
)

#: Mirrors ``_SEVERITY_RANK`` in the shipped dashboard endpoint.
SEVERITY_RANK: dict[str, int] = {
    SEVERITY_CRITICAL: 4,
    SEVERITY_HIGH: 3,
    SEVERITY_MEDIUM: 2,
    SEVERITY_LOW: 1,
}

#: Established dashboard rule: an absent severity is treated as medium
#: rather than discarded.
DEFAULT_SEVERITY = SEVERITY_MEDIUM

CATEGORY_SECURITY = "SECURITY"
CATEGORY_BUG = "BUG"
CATEGORY_PERFORMANCE = "PERFORMANCE"
CATEGORY_IMPROVEMENT = "IMPROVEMENT"

#: The controlled vocabulary the review prompt asks the model to use.
CATEGORIES: tuple[str, ...] = (
    CATEGORY_SECURITY,
    CATEGORY_BUG,
    CATEGORY_PERFORMANCE,
    CATEGORY_IMPROVEMENT,
)

#: Bucket for any value outside the controlled vocabulary.
OTHER_BUCKET = "other"

# ------------------------------------------------------------------------- #
# Normalisation
# ------------------------------------------------------------------------- #


def normalize_surface(value: str | None) -> str | None:
    """Return a known surface, or ``None`` when it cannot be classified."""
    if value is None:
        return None
    candidate = value.strip().lower()
    return candidate if candidate in SURFACES else None


def normalize_usage_source(value: str | None) -> str:
    """Return a known provenance label, falling back to ``unknown``."""
    if value is None:
        return DEFAULT_USAGE_SOURCE
    candidate = value.strip().lower()
    return candidate if candidate in USAGE_SOURCES else DEFAULT_USAGE_SOURCE


def normalize_severity(value: str | None) -> str:
    """Lower-case a severity; a missing value means ``medium``."""
    return (value or DEFAULT_SEVERITY).strip().lower()


def normalize_category(value: str | None) -> str:
    """Upper-case a finding category; a missing value means empty string."""
    return (value or "").strip().upper()


def severity_rank(value: str | None) -> int:
    """Numeric seriousness; keeps the strongest of duplicate findings."""
    return SEVERITY_RANK.get(normalize_severity(value), 0)


def severity_bucket(value: str | None) -> str:
    """Return one of :data:`SEVERITIES`, or ``other`` if unrecognised."""
    normalized = normalize_severity(value)
    return normalized if normalized in SEVERITY_RANK else OTHER_BUCKET


def category_bucket(value: str | None) -> str:
    """Return one of :data:`CATEGORIES`, or ``other`` if unrecognised."""
    normalized = normalize_category(value)
    return normalized if normalized in CATEGORIES else OTHER_BUCKET


def is_improvement(value: str | None) -> bool:
    """Whether the finding is a suggestion rather than a defect."""
    return normalize_category(value) == CATEGORY_IMPROVEMENT


def counts_as_finding(value: str | None) -> bool:
    """Whether a finding counts towards "issues caught".

    Mirrors ``GET /dashboard/stats``: only ``IMPROVEMENT`` is excluded, and
    it is reported as a suggestion instead. A missing or unrecognised
    category still counts as a finding, so the two dashboards cannot diverge.
    """
    return not is_improvement(value)

# ------------------------------------------------------------------------- #
# Portable day bucketing
# ------------------------------------------------------------------------- #


class DayBucket(FunctionElement):
    """UTC calendar-day bucket for a datetime column."""

    type = String()
    name = "analytics_day_bucket"
    inherit_cache = True


def day_bucket(column):
    """Group a datetime column into UTC days as ``YYYY-MM-DD`` strings."""
    return DayBucket(column)


def _bucket_operand(element, compiler, **kw) -> str:
    return compiler.process(list(element.clauses)[0], **kw)


@compiles(DayBucket, "postgresql")
def _compile_day_bucket_postgresql(element, compiler, **kw) -> str:
    operand = _bucket_operand(element, compiler, **kw)
    # ``timezone`` converts a timestamptz to its UTC wall clock *before*
    # truncation, so the session or server time zone can never move a row
    # into the neighbouring day. The column must be timezone-aware, which
    # holds for the DateTime(timezone=True) columns in this schema.
    truncated = "date_trunc('day', timezone('UTC', " + operand + "))"
    return "to_char(" + truncated + ", 'YYYY-MM-DD')"


@compiles(DayBucket, "sqlite")
def _compile_day_bucket_sqlite(element, compiler, **kw) -> str:
    operand = _bucket_operand(element, compiler, **kw)
    return "strftime('%Y-%m-%d', " + operand + ")"


@compiles(DayBucket)
def _compile_day_bucket_default(element, compiler, **kw) -> str:
    """Fallback for dialects Revora does not target.

    Exactness is only guaranteed on PostgreSQL and SQLite; this keeps an
    unsupported dialect from failing at import or compile time.
    """
    operand = _bucket_operand(element, compiler, **kw)
    return "CAST(" + operand + " AS DATE)"


# ------------------------------------------------------------------------- #
# Finding identity
# ------------------------------------------------------------------------- #

#: Bumped only when the payload layout below changes. Stored fingerprints
#: carry no version prefix, so a bump implies a deliberate re-backfill.
FINGERPRINT_VERSION = "v1"

#: Descriptions are truncated before hashing so a verbose rewrite of the
#: tail cannot change the identity of an otherwise identical finding.
_FINGERPRINT_TEXT_LIMIT = 500

#: ASCII unit separator: it cannot occur in a path, a category or prose, so
#: two different tuples cannot collide through concatenation.
_FINGERPRINT_SEPARATOR = "\x1f"

_WHITESPACE_RE = re.compile(r"\s+")

#: Repeated separators carry no meaning in a repository path, and some
#: reporters emit them ("src//app.py"). Collapsing them keeps one file in
#: one bucket instead of splitting its findings across near-duplicate
#: spellings.
_REPEATED_SLASH_RE = re.compile(r"/{2,}")


def normalize_repo_path(path: str | None) -> str:
    """Canonical repository-relative path.

    Windows separators become ``/``, any leading ``./`` or ``/`` is
    dropped, and repeated separators collapse to one, so the same file
    reported from different hosts lands in one bucket. Case is preserved:
    ``Foo.py`` and ``foo.py`` are genuinely different files on a
    case-sensitive filesystem, and a stored path stays readable. The
    fingerprint lowercases separately.
    """
    raw = (path or "").strip().replace("\\", "/")
    while raw.startswith("./"):
        raw = raw[2:]
    return _REPEATED_SLASH_RE.sub("/", raw.lstrip("/"))


def _fingerprint_text(description: str | None) -> str:
    collapse = _WHITESPACE_RE.sub(" ", (description or "").strip()).lower()
    return collapse[:_FINGERPRINT_TEXT_LIMIT]


def finding_fingerprint(
    file_path: str | None,
    category: str | None,
    description: str | None,
) -> str:
    """Content identity of a finding, stable across reviews.

    Returns a 64-character SHA-256 hex digest, the shape the
    ``verification_results.fingerprint`` column stores.

    Excluded on purpose:

    * **review** -- the point is to recognise the same problem when a later
      review trips over it again; including the review would make every
      detection unique.
    * **line number** -- code moves between reviews, and a finding that
      merely shifted must not become a new problem.
    * **severity** -- the same issue is routinely graded differently on
      different runs; the grade is not what makes it the same issue.

    The consequence is deliberately in the safe direction: prose paraphrased
    by the model hashes differently, so repetition is under-counted rather
    than invented. The path is normalised here rather than read from the
    stored column, so a row written before backfill hashes identically to
    the same row after backfill.
    """
    payload = _FINGERPRINT_SEPARATOR.join(
        (
            FINGERPRINT_VERSION,
            normalize_repo_path(file_path),
            (category or "").strip().upper(),
            _fingerprint_text(description),
        )
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()
