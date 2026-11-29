"""Backfill the analytics columns added in Phase 1.

Phase 1 only adds the columns; it deliberately does not fill them, because a
migration that rewrites history is impossible to review and expensive to run
inside a deploy. This script does the filling, separately, on demand.

What it fills and what it refuses to invent:

* ``verification_results.normalized_path`` and ``.fingerprint`` -- derived
  from stored ``file_path`` / ``category`` / ``description`` with the same
  pure helpers the review writer will use, so a backfilled row and a
  freshly written row hash identically.
* ``llm_request_log.usage_source`` -- ``missing`` where the row recorded no
  usage at all (input tokens, output tokens and cost all zero). Every other
  historical row stays ``unknown``. Nonzero figures are not evidence of
  provider provenance: the call paths substitute ``len(text) // 4``
  estimates when a provider omits usage, and ``cost_usd`` is always derived
  from those same tokens, so neither can attribute a number to a provider.
* ``llm_request_log.surface`` -- **left NULL** (unclassified) by default.
  Surface is meant to be server-assigned and ``feature`` is caller-supplied,
  so deriving one from the other would launder a guess into a trusted field.
  ``--infer-surface-from-feature`` opts in explicitly and is documented as
  an approximation.

Safety properties:

* Dry run by default. Nothing is written without ``--apply``.
* Idempotent. Each pass only touches rows that are still NULL/unknown, so a
  second run is a no-op and an interrupted run can simply be repeated.
* Never overwrites a value that is already set.
* Batched and keyset-paginated, so it does not hold one huge transaction or
  rewrite a whole table at once.
* Fail-closed on the database target: it builds its own engine from
  ``DATABASE_URL`` and refuses to run if that variable is unset. It does not
  use ``app.db.session``, which silently falls back to a local SQLite file
  when the configured database is unreachable -- a data rewrite must never
  land in a different database than the operator named.

Usage, from the backend directory::

    venv\\Scripts\\python scripts\\backfill_analytics_schema.py          # dry run
    venv\\Scripts\\python scripts\\backfill_analytics_schema.py --apply

Use ``--database-url`` to target a specific database without exporting the
variable (the password is redacted in all output).
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sys
from dataclasses import dataclass, field

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sqlalchemy import bindparam, func, select, text, update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models  # noqa: F401  (register every table before querying)
from app.models.observability import LLMRequestLog
from app.models.verification import VerificationResultModel
from app.services.analytics_shared import (
    SURFACE_CHAT,
    SURFACE_MODEL_LAB,
    SURFACE_PERSISTENT_CHAT,
    SURFACE_REVIEW,
    SURFACE_VERIFICATION,
    USAGE_SOURCE_MISSING,
    USAGE_SOURCE_UNKNOWN,
    finding_fingerprint,
    normalize_repo_path,
)

logger = logging.getLogger("backfill")

#: Explicit, exact-match mapping used only by --infer-surface-from-feature.
#: Anything not listed stays unclassified rather than being forced into a
#: bucket.
FEATURE_SURFACE_HINTS: dict[str, str] = {
    "code_review": SURFACE_REVIEW,
    "review": SURFACE_REVIEW,
    "chat": SURFACE_CHAT,
    "persistent_chat": SURFACE_PERSISTENT_CHAT,
    "model_lab": SURFACE_MODEL_LAB,
    "verification": SURFACE_VERIFICATION,
}


@dataclass
class Counters:
    scanned: int = 0
    updated: int = 0
    skipped: int = 0
    #: Rows deliberately left alone, so the report names them instead of
    #: only counting them.
    skipped_ids: list[str] = field(default_factory=list)

    def merge(self, other: "Counters") -> None:
        self.scanned += other.scanned
        self.updated += other.updated
        self.skipped += other.skipped
        self.skipped_ids.extend(other.skipped_ids)


@dataclass
class Report:
    findings: Counters = field(default_factory=Counters)
    usage_source: Counters = field(default_factory=Counters)
    surface: Counters = field(default_factory=Counters)
    remaining: dict[str, int] = field(default_factory=dict)


def redact(url: str) -> str:
    """Hide the password in a database URL before printing it."""
    if "://" not in url or "@" not in url:
        return url
    scheme, rest = url.split("://", 1)
    credentials, host = rest.rsplit("@", 1)
    user = credentials.split(":", 1)[0]
    return f"{scheme}://{user}:***@{host}"


async def backfill_findings(
    session,
    *,
    apply: bool,
    batch_size: int,
    limit: int,
) -> Counters:
    """Fill normalized_path and fingerprint for rows that have no fingerprint."""
    counters = Counters()
    last_id = None

    while True:
        query = select(
            VerificationResultModel.id,
            VerificationResultModel.file_path,
            VerificationResultModel.category,
            VerificationResultModel.description,
            VerificationResultModel.normalized_path,
        ).where(VerificationResultModel.fingerprint.is_(None))
        if last_id is not None:
            query = query.where(VerificationResultModel.id > last_id)
        query = query.order_by(VerificationResultModel.id).limit(batch_size)

        rows = (await session.execute(query)).all()
        if not rows:
            break

        payload = []
        for row in rows:
            counters.scanned += 1
            if not (row.file_path or "").strip():
                # No location to identify the finding by. Hashing an empty
                # path would merge every pathless finding with the same
                # text, so leave it NULL for a human instead.
                counters.skipped += 1
                counters.skipped_ids.append(str(row.id))
                continue
            if not (row.description or "").strip():
                # Nothing to identify the finding by; leave it for a human.
                counters.skipped += 1
                counters.skipped_ids.append(str(row.id))
                continue
            payload.append(
                {
                    "b_id": row.id,
                    "b_norm": row.normalized_path
                    or normalize_repo_path(row.file_path),
                    "b_fp": finding_fingerprint(
                        row.file_path, row.category, row.description
                    ),
                }
            )

        last_id = rows[-1].id

        if payload and apply:
            await session.execute(
                update(VerificationResultModel.__table__)
                .where(VerificationResultModel.id == bindparam("b_id"))
                .values(
                    normalized_path=bindparam("b_norm"),
                    fingerprint=bindparam("b_fp"),
                ),
                payload,
            )
            await session.commit()

        counters.updated += len(payload)

        if limit and counters.scanned >= limit:
            break

    return counters


async def backfill_usage_source(
    session,
    *,
    apply: bool,
    batch_size: int,
    limit: int,
) -> Counters:
    """Mark rows that recorded no usage at all as ``missing``."""
    counters = Counters()
    last_id = None

    while True:
        query = (
            select(
                LLMRequestLog.id,
                LLMRequestLog.input_tokens,
                LLMRequestLog.output_tokens,
                LLMRequestLog.cost_usd,
            )
            .where(LLMRequestLog.usage_source == USAGE_SOURCE_UNKNOWN)
            .order_by(LLMRequestLog.id)
            .limit(batch_size)
        )
        if last_id is not None:
            query = query.where(LLMRequestLog.id > last_id)

        rows = (await session.execute(query)).all()
        if not rows:
            break

        payload = []
        for row in rows:
            counters.scanned += 1
            empty = (
                (row.input_tokens or 0) == 0
                and (row.output_tokens or 0) == 0
                and (row.cost_usd or 0) == 0
            )
            if not empty:
                # Nonzero figures cannot be attributed to the provider:
                # the call paths substitute len(text)//4 estimates when
                # usage is absent, and cost_usd is derived from those
                # tokens. "unknown" is the only defensible label, so the
                # row is left untouched rather than reclassified.
                counters.skipped += 1
                counters.skipped_ids.append(str(row.id))
                continue
            payload.append({"b_id": row.id, "b_source": USAGE_SOURCE_MISSING})

        last_id = rows[-1].id

        if payload and apply:
            await session.execute(
                update(LLMRequestLog.__table__)
                .where(LLMRequestLog.id == bindparam("b_id"))
                .values(usage_source=bindparam("b_source")),
                payload,
            )
            await session.commit()

        counters.updated += len(payload)

        if limit and counters.scanned >= limit:
            break

    return counters


async def infer_surfaces(
    session,
    *,
    apply: bool,
    batch_size: int,
    limit: int,
) -> Counters:
    """Approximate historical surfaces from the recorded feature label."""
    counters = Counters()
    last_id = None

    while True:
        query = (
            select(LLMRequestLog.id, LLMRequestLog.feature)
            .where(LLMRequestLog.surface.is_(None))
            .order_by(LLMRequestLog.id)
            .limit(batch_size)
        )
        if last_id is not None:
            query = query.where(LLMRequestLog.id > last_id)

        rows = (await session.execute(query)).all()
        if not rows:
            break

        payload = []
        for row in rows:
            counters.scanned += 1
            surface = FEATURE_SURFACE_HINTS.get((row.feature or "").strip().lower())
            if surface is None:
                # Unknown feature: stays unclassified, never guessed.
                counters.skipped += 1
                continue
            payload.append({"b_id": row.id, "b_surface": surface})

        last_id = rows[-1].id

        if payload and apply:
            await session.execute(
                update(LLMRequestLog.__table__)
                .where(LLMRequestLog.id == bindparam("b_id"))
                .values(surface=bindparam("b_surface")),
                payload,
            )
            await session.commit()

        counters.updated += len(payload)

        if limit and counters.scanned >= limit:
            break

    return counters


async def remaining_counts(session) -> dict[str, int]:
    """Rows still awaiting backfill, so idempotency is observable."""
    findings = await session.scalar(
        select(func.count(VerificationResultModel.id)).where(
            VerificationResultModel.fingerprint.is_(None)
        )
    )
    unknown_source = await session.scalar(
        select(func.count(LLMRequestLog.id)).where(
            LLMRequestLog.usage_source == USAGE_SOURCE_UNKNOWN
        )
    )
    unknown_surface = await session.scalar(
        select(func.count(LLMRequestLog.id)).where(LLMRequestLog.surface.is_(None))
    )
    return {
        "verification_results without fingerprint": int(findings or 0),
        "llm_request_log with usage_source=unknown": int(unknown_source or 0),
        "llm_request_log without surface": int(unknown_surface or 0),
    }


async def run(args) -> int:
    url = args.database_url or os.getenv("DATABASE_URL")
    if not url:
        logger.error(
            "DATABASE_URL is not set and --database-url was not given. "
            "Refusing to guess a target database."
        )
        return 2

    logger.info("Target: %s", redact(url))

    engine = create_async_engine(url, future=True, pool_pre_ping=True)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    report = Report()

    try:
        async with session_factory() as session:
            current_db = await session.scalar(text("select current_database()"))
            logger.info("Connected to database: %s", current_db)
            if not args.apply:
                logger.info("DRY RUN -- no rows will be written")

            report.findings = await backfill_findings(
                session,
                apply=args.apply,
                batch_size=args.batch_size,
                limit=args.limit,
            )
            report.usage_source = await backfill_usage_source(
                session,
                apply=args.apply,
                batch_size=args.batch_size,
                limit=args.limit,
            )
            if args.infer_surface_from_feature:
                logger.warning(
                    "Inferring surfaces from caller-supplied feature labels; "
                    "these values are an approximation, not recorded facts."
                )
                report.surface = await infer_surfaces(
                    session,
                    apply=args.apply,
                    batch_size=args.batch_size,
                    limit=args.limit,
                )
            else:
                logger.info(
                    "Skipping surface inference (default). Historical rows "
                    "stay unclassified."
                )

            report.remaining = await remaining_counts(session)
    finally:
        await engine.dispose()

    _print_report(report, applied=args.apply)
    return 0


def _section(name: str, counters: Counters) -> None:
    logger.info(
        "%-22s scanned=%-8d updated=%-8d skipped=%d",
        name,
        counters.scanned,
        counters.updated,
        counters.skipped,
    )
    if counters.skipped_ids:
        shown = counters.skipped_ids[:50]
        more = len(counters.skipped_ids) - len(shown)
        suffix = f" (+{more} more)" if more > 0 else ""
        logger.info("    skipped ids: %s%s", ", ".join(shown), suffix)


def _print_report(report: Report, *, applied: bool) -> None:
    logger.info("---- summary ----")
    _section("verification_results", report.findings)
    _section("llm_request_log.src", report.usage_source)
    _section("llm_request_log.sfc", report.surface)
    logger.info(
        "usage_source: updated = -> missing (no usage recorded); "
        "skipped = kept unknown (nonempty usage, no provenance evidence)"
    )
    logger.info("---- still unbackfilled ----")
    for name, count in report.remaining.items():
        logger.info("%-40s %d", name, count)
    if not applied:
        logger.info("Dry run only: re-run with --apply to write these changes.")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Backfill Phase 1 analytics columns (dry run by default).",
    )
    parser.add_argument("--apply", action="store_true", help="write changes")
    parser.add_argument("--database-url", default=None, help="override DATABASE_URL")
    parser.add_argument("--batch-size", type=int, default=500)
    parser.add_argument("--limit", type=int, default=0, help="0 = no limit")
    parser.add_argument(
        "--infer-surface-from-feature",
        action="store_true",
        help="approximate historical surfaces from feature labels",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)-5.5s %(message)s")
    return asyncio.run(run(parse_args(argv)))


if __name__ == "__main__":
    raise SystemExit(main())
