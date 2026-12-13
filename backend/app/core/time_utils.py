"""Datetime handling shared by both storage backends.

The two databases disagree about timezone information for the *same stored
moment*:

* PostgreSQL returns ``TIMESTAMP WITH TIME ZONE`` values as offset-aware
  ``datetime`` objects;
* SQLite has no timezone type, so the same column comes back **naive** (Revora
  always writes UTC, so a naive value *is* UTC).

Comparing the two in Python raises
``TypeError: can't compare offset-naive and offset-aware datetimes`` — which is
how a code path that is fine on PostgreSQL fails only on a local-first install.
Use :func:`as_utc` before every Python-side comparison against a value loaded
from the database.
"""

from __future__ import annotations

from datetime import UTC, datetime


def as_utc(value: datetime | None) -> datetime | None:
    """Return ``value`` as an offset-aware UTC datetime.

    ``None`` passes through. A naive value is interpreted as UTC, which is what
    Revora writes everywhere and what SQLite therefore stores.
    """
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def now_utc() -> datetime:
    """The current UTC time, offset-aware (the canonical "now" for this app)."""
    return datetime.now(UTC)


def is_past(value: datetime | None, now: datetime | None = None) -> bool:
    """Whether ``value`` is at or before ``now`` (default: this moment).

    A ``None`` value is not "past": it means the timestamp was never recorded.
    """
    moment = as_utc(value)
    if moment is None:
        return False
    return moment <= (as_utc(now) or now_utc())


def is_future(value: datetime | None, now: datetime | None = None) -> bool:
    """Whether ``value`` is strictly after ``now`` (default: this moment)."""
    moment = as_utc(value)
    if moment is None:
        return False
    return moment > (as_utc(now) or now_utc())
