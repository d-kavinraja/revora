"""Regression tests for custom-period date validation (issue #109).

A swapped custom window (``start_date`` after ``end_date``) used to return
an empty 200 from every usage reader; ``_parse_period`` must reject it
with a 400 instead.
"""

from datetime import UTC, datetime

import pytest
from fastapi import HTTPException

from app.api.v1.endpoints.usage import _parse_period

EARLY = datetime(2026, 12, 1, tzinfo=UTC)
LATE = datetime(2026, 12, 10, tzinfo=UTC)


def test_custom_period_rejects_start_after_end():
    with pytest.raises(HTTPException) as exc_info:
        _parse_period("custom", LATE, EARLY)
    assert exc_info.value.status_code == 400
    assert exc_info.value.detail == "start_date must be before end_date"


def test_custom_period_accepts_start_before_end():
    assert _parse_period("custom", EARLY, LATE) == (EARLY, LATE)


def test_custom_period_accepts_equal_dates():
    assert _parse_period("custom", EARLY, EARLY) == (EARLY, EARLY)


def test_custom_period_mixed_naive_and_aware_dates():
    # Deliberately naive: this is the mixed naive/aware case under test.
    naive_late = datetime(2026, 12, 10)  # noqa: DTZ001
    with pytest.raises(HTTPException) as exc_info:
        _parse_period("custom", naive_late, EARLY)
    assert exc_info.value.status_code == 400
