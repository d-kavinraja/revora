"""Cross-run finding reconciliation for PR review publication.

Within a single run, near-duplicate findings are collapsed by the
verification pipeline. This module handles the *across-runs* problem: the
same finding must not be re-posted as a new inline comment every time a PR
receives a commit or a review is re-run.

Finding identity is the persisted content fingerprint
(``app.services.analytics_shared.finding_fingerprint``): repository path +
category + normalised description. Line numbers are deliberately excluded
because code moves between commits.

Semantics, all scoped to one pull request:

* **unchanged** - fingerprint present in the most recent previous completed
  run: suppressed, never re-posted.
* **moved** - same fingerprint, different line: still suppressed (identity is
  content, not position).
* **fixed** - fingerprint present previously but absent now: reported as
  resolved.
* **reintroduced** - fingerprint absent from the latest previous run but
  present in older history: posted again (it is not "unchanged").
* **new** - fingerprint never seen before: posted normally.

Limitation, stated honestly: two genuinely different defects that share the
same file, category and normalised description are indistinguishable to this
identity. Suppressing them is the conservative choice (no duplicate spam);
a materially different defect normally differs in description.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.execution import ReviewExecution
from app.models.review import Review
from app.models.verification import VerificationResultModel

logger = logging.getLogger(__name__)


@dataclass
class Reconciliation:
    """Outcome of comparing this run with the PR's previous run."""

    suppressed: set[str] = field(default_factory=set)
    resolved: list[dict[str, Any]] = field(default_factory=list)
    reintroduced: set[str] = field(default_factory=set)
    has_previous: bool = False

    def suppress(self, fingerprint: str) -> bool:
        return fingerprint in self.suppressed


async def _latest_previous_execution(
    db: AsyncSession, pr_id: UUID, current_execution_id: UUID | None
) -> ReviewExecution | None:
    stmt = (
        select(ReviewExecution)
        .join(Review, ReviewExecution.review_id == Review.id)
        .where(
            Review.pr_id == pr_id,
            ReviewExecution.status == "completed",
        )
        .order_by(
            ReviewExecution.completed_at.desc().nulls_last(),
            ReviewExecution.execution_number.desc(),
        )
        .limit(20)
    )
    if current_execution_id is not None:
        stmt = stmt.where(ReviewExecution.id != current_execution_id)
    for execution in (await db.execute(stmt)).scalars().all():
        # A review whose GitHub publication failed was not successfully
        # reported; it must not suppress findings on the next run.
        if (execution.stats or {}).get("publish_ok") is False:
            continue
        return execution
    return None


async def reconcile_previous_findings(
    db: AsyncSession,
    review_id: UUID,
    current_fingerprints: list[str],
) -> Reconciliation:
    """Compare this run's findings with the PR's most recent previous run.

    Read-only: it never mutates finding state, so a failed GitHub publication
    cannot corrupt local history.
    """
    result = Reconciliation()

    review = await db.get(Review, review_id)
    if review is None or review.pr_id is None:
        return result

    from app.services.review_execution_service import get_latest_execution

    current_execution = await get_latest_execution(db, review_id)
    current_execution_id = current_execution.id if current_execution else None

    previous_execution = await _latest_previous_execution(
        db, review.pr_id, current_execution_id
    )
    if previous_execution is None:
        return result

    previous_rows = (
        (
            await db.execute(
                select(VerificationResultModel).where(
                    VerificationResultModel.execution_id == previous_execution.id,
                    VerificationResultModel.fingerprint.is_not(None),
                    # Only findings that were actually published/verified count
                    # as "already reported"; a rejected false positive must not
                    # suppress a later genuine detection or appear as resolved.
                    VerificationResultModel.is_verified.is_(True),
                )
            )
        )
        .scalars()
        .all()
    )
    previous_by_fp: dict[str, VerificationResultModel] = {}
    for row in previous_rows:
        if row.fingerprint and row.fingerprint not in previous_by_fp:
            previous_by_fp[row.fingerprint] = row

    # Every fingerprint ever seen for this PR (older history), so a finding
    # that was reported, then fixed, then reintroduced is not mistaken for an
    # unchanged one.
    ever_stmt = (
        select(VerificationResultModel.fingerprint)
        .join(Review, VerificationResultModel.review_id == Review.id)
        .where(
            Review.pr_id == review.pr_id,
            VerificationResultModel.fingerprint.is_not(None),
            VerificationResultModel.is_verified.is_(True),
        )
    )
    if current_execution_id is not None:
        ever_stmt = ever_stmt.where(
            VerificationResultModel.execution_id != current_execution_id
        )
    ever_seen = {row for row in (await db.execute(ever_stmt)).scalars().all() if row}

    current = set(current_fingerprints)
    result.has_previous = True
    result.suppressed = current & set(previous_by_fp)
    result.reintroduced = current & (ever_seen - set(previous_by_fp))
    for fingerprint, row in previous_by_fp.items():
        if fingerprint not in current:
            result.resolved.append(
                {
                    "fingerprint": fingerprint,
                    "file_path": row.file_path,
                    "severity": row.severity,
                    "title": row.title or "",
                    "description": row.description,
                }
            )
    logger.info(
        "Reconciled review %s: %s previously reported (suppressed), %s resolved, %s reintroduced",
        review_id,
        len(result.suppressed),
        len(result.resolved),
        len(result.reintroduced),
    )
    return result
