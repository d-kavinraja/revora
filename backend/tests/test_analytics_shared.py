"""Unit tests for the shared analytics primitives (Phase 0).

These helpers are the contract the Usage and Analytics dashboards will
share, so they are pinned against the behaviour of the endpoint that already
ships (``GET /dashboard/stats``) rather than against a fresh opinion.
"""

import pytest
from sqlalchemy import literal_column, select
from sqlalchemy.dialects import postgresql, sqlite

from app.api.v1.endpoints.dashboard import _SEVERITY_RANK, _normalize_severity
from app.services.analytics_shared import (
    CATEGORIES,
    OTHER_BUCKET,
    SEVERITIES,
    SURFACES,
    UNCLASSIFIED_SURFACE,
    USAGE_SOURCES,
    category_bucket,
    counts_as_finding,
    day_bucket,
    is_improvement,
    normalize_category,
    normalize_severity,
    normalize_surface,
    normalize_usage_source,
    severity_bucket,
    severity_rank,
)

SEVERITY_SAMPLES = [
    "CRITICAL",
    "High",
    " low ",
    "medium",
    "bogus",
    "UNKNOWN",
    "",
    "   ",
    None,
]

CATEGORY_SAMPLES = [
    "SECURITY",
    "bug",
    " Performance ",
    "IMPROVEMENT",
    "improvement",
    "weird",
    "",
    None,
]


def test_vocabulary_is_canonical_and_unique():
    assert len(set(SURFACES)) == len(SURFACES)
    assert all(name and name == name.strip().lower() for name in SURFACES)

    assert len(set(USAGE_SOURCES)) == len(USAGE_SOURCES)
    assert all(name and name == name.strip().lower() for name in USAGE_SOURCES)

    assert len(set(CATEGORIES)) == len(CATEGORIES)
    assert all(name and name == name.strip().upper() for name in CATEGORIES)

    assert len(set(SEVERITIES)) == len(SEVERITIES)
    assert all(name and name == name.strip().lower() for name in SEVERITIES)


@pytest.mark.parametrize("surface", SURFACES)
def test_known_surfaces_round_trip(surface):
    assert normalize_surface(surface) == surface
    assert normalize_surface(f"  {surface.upper()}  ") == surface


def test_unknown_surface_is_reported_as_unclassified():
    assert normalize_surface("nonsense") is None
    assert normalize_surface("") is None
    assert normalize_surface(None) is UNCLASSIFIED_SURFACE


@pytest.mark.parametrize("source", USAGE_SOURCES)
def test_known_usage_sources_round_trip(source):
    assert normalize_usage_source(source) == source


def test_unknown_usage_source_never_claims_provenance():
    assert normalize_usage_source("provider-ish") == "unknown"
    assert normalize_usage_source("") == "unknown"
    assert normalize_usage_source(None) == "unknown"


@pytest.mark.parametrize("value", SEVERITY_SAMPLES)
def test_normalize_severity_matches_shipped_dashboard(value):
    assert normalize_severity(value) == _normalize_severity(value)


@pytest.mark.parametrize("value", SEVERITY_SAMPLES)
def test_severity_rank_matches_shipped_dashboard(value):
    expected = _SEVERITY_RANK.get(_normalize_severity(value), 0)
    assert severity_rank(value) == expected


@pytest.mark.parametrize("value", SEVERITY_SAMPLES)
def test_severity_bucket_matches_shipped_dashboard(value):
    severity = _normalize_severity(value)
    expected = severity if severity in _SEVERITY_RANK else OTHER_BUCKET
    assert severity_bucket(value) == expected


def test_missing_severity_defaults_to_medium():
    assert normalize_severity(None) == "medium"
    assert normalize_severity("") == "medium"
    assert severity_bucket(None) == "medium"


@pytest.mark.parametrize("value", CATEGORY_SAMPLES)
def test_normalize_category_matches_shipped_dashboard(value):
    assert normalize_category(value) == (value or "").strip().upper()


@pytest.mark.parametrize("value", CATEGORY_SAMPLES)
def test_counts_as_finding_matches_shipped_dashboard(value):
    category = (value or "").strip().upper()
    assert counts_as_finding(value) == (category != "IMPROVEMENT")


@pytest.mark.parametrize("value", CATEGORY_SAMPLES)
def test_category_bucket_reports_other_when_unrecognised(value):
    category = (value or "").strip().upper()
    expected = category if category in CATEGORIES else OTHER_BUCKET
    assert category_bucket(value) == expected


def test_only_improvement_is_a_suggestion():
    assert is_improvement("IMPROVEMENT") is True
    assert is_improvement(" improvement ") is True
    assert is_improvement("BUG") is False
    assert is_improvement(None) is False

    assert counts_as_finding("IMPROVEMENT") is False
    assert counts_as_finding("BUG") is True
    # A missing category still counts, matching the shipped dashboard.
    assert counts_as_finding(None) is True


def test_day_bucket_compiles_for_postgresql():
    sql = str(day_bucket(literal_column("started_at")).compile(
        dialect=postgresql.dialect()
    ))
    assert "date_trunc('day', timezone('UTC', started_at))" in sql
    assert "to_char(" in sql
    assert "'YYYY-MM-DD'" in sql


def test_day_bucket_compiles_for_sqlite():
    sql = str(day_bucket(literal_column("started_at")).compile(
        dialect=sqlite.dialect()
    ))
    assert sql == "strftime('%Y-%m-%d', started_at)"


def test_day_bucket_has_portable_default():
    sql = str(day_bucket(literal_column("started_at")))
    assert sql == "CAST(started_at AS DATE)"


async def test_day_bucket_executes_on_sqlite(test_db):
    expression = day_bucket(literal_column("'2026-03-04 23:59:59'")).label("day")
    result = await test_db.execute(select(expression))
    assert result.scalar_one() == "2026-03-04"
