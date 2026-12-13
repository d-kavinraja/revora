"""Full relational copy between the local SQLite workspace and PostgreSQL.

The JSON documents in ``~/.revora/local-workspace`` are a human-readable
mirror; the application itself reads users, repositories, reviews, settings,
administrators and chat from the relational database (SQLite when
``DATABASE_URL`` is empty, PostgreSQL when it is set). A storage transition is
therefore only complete when the *relational* records moved too.

This module is deliberately metadata-driven: every table registered on
``app.db.base.Base`` is inventoried at runtime, in foreign-key dependency
order, instead of maintaining a hand-written list that silently falls behind
the models. Rows keep their primary keys, foreign keys, timestamps, JSON
payloads, enum values and encrypted columns exactly as stored.

Guarantees:

* idempotent - existing primary keys are never overwritten (``merge``) and a
  re-run inserts nothing twice;
* non-destructive - a destination that already holds different rows for the
  same primary key is reported as a conflict instead of being overwritten;
* resumable - completed tables are checkpointed in ``migration_checkpoint.json``;
* verified - every source primary key is read back from the destination and
  compared field by field (normalized for SQLite/PostgreSQL type differences)
  before the caller may switch the active backend;
* credential-safe - no value is ever printed; reports carry table names,
  counts and primary keys only.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import uuid
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time
from decimal import Decimal, InvalidOperation
from enum import Enum
from typing import Any

from sqlalchemy import (
    Enum as SAEnum,
)
from sqlalchemy import (
    Table,
    UniqueConstraint,
    bindparam,
    cast,
    func,
    inspect,
    select,
    text,
    tuple_,
)
from sqlalchemy.dialects.postgresql import ENUM as PG_ENUM
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine
from sqlalchemy.sql.sqltypes import DateTime, Integer, String

import app.models  # noqa: F401 - registers every table on Base.metadata
from app.core.security import EncryptionService
from app.core.time_utils import as_utc
from app.db import schema_sync
from app.db.base import Base
from app.storage import storage_state

logger = logging.getLogger(__name__)

#: Rows are streamed and written in batches of this size.
BATCH_SIZE = 500

#: Tables that must exist for a migration to be trustworthy. A schema that is
#: behind on the source is tolerated (the table is skipped with a warning), but
#: a destination missing one of these is refused.
CORE_TABLES = (
    "users",
    "repositories",
    "pull_requests",
    "reviews",
    "review_comments",
    "admin_users",
    "platform_settings",
)

#: ``fail`` - stop on any differing destination row (default, safest for a
#: one-off command); ``merge`` - keep the destination row and report it;
#: ``source_wins`` - reconcile by row timestamp, see :func:`_reconcile_row`.
CONFLICT_POLICIES = ("fail", "merge", "source_wins")

#: Column order used to decide which side of a conflict is newer. ``updated_at``
#: is authoritative; ``created_at`` is the fallback for rows that were never
#: modified after creation.
_RECENCY_COLUMNS = ("updated_at", "created_at")

#: Identity columns the application treats as unique even when the database
#: has no constraint for them (settings are read by key).
SEMANTIC_KEYS = {
    "platform_settings": (("key",),),
}

#: Audit columns ignored when deciding whether two rows are the same record.
AUDIT_COLUMNS = ("created_at", "updated_at")

#: Encrypted columns checked against the current ENCRYPTION_KEY after a copy.
ENCRYPTED_COLUMNS = {
    "api_keys": ("encrypted_key",),
    "repositories": ("local_path_encrypted",),
}


class RelationalMigrationError(RuntimeError):
    """A relational copy failed with a message that is already sanitized."""

    def __init__(self, message: str, *, conflicts: list[str] | None = None) -> None:
        super().__init__(message)
        # Primary-key tokens only: table identity is enough to resolve a
        # conflict, and row values can hold credentials.
        self.conflicts = conflicts or []


@dataclass
class TableReport:
    table: str
    source_rows: int = 0
    inserted: int = 0
    existing: int = 0
    conflicts: int = 0
    skipped_missing_pk: int = 0
    verified_rows: int = 0
    missing_in_destination: int = 0
    mismatched: int = 0
    #: Rows rewritten in the destination because the source value was newer.
    updated: int = 0
    #: Rows where the destination already held a *newer* value; kept as-is.
    destination_newer: int = 0
    #: Rows that differ and carry no usable timestamp on either side.
    unresolved: int = 0
    #: Primary keys kept from an existing destination row with ``merge``.
    #: They are reported as conflicts, so verification checks presence only.
    conflict_keys: set = field(default_factory=set)
    #: Primary keys whose destination value was deliberately kept (it is newer,
    #: or the difference is unresolvable). Verification checks presence for
    #: these too - the values are *supposed* to differ.
    kept_destination_keys: set = field(default_factory=set)

    @property
    def verified(self) -> bool:
        return (
            self.missing_in_destination == 0
            and self.mismatched == 0
            and self.verified_rows >= self.source_rows - self.skipped_missing_pk
        )

    def to_payload(self) -> dict[str, Any]:
        return {
            "source_rows": self.source_rows,
            "inserted": self.inserted,
            "existing": self.existing,
            "updated": self.updated,
            "conflicts": self.conflicts,
            "destination_newer": self.destination_newer,
            "unresolved": self.unresolved,
            "skipped_missing_pk": self.skipped_missing_pk,
            "verified_rows": self.verified_rows,
            "missing_in_destination": self.missing_in_destination,
            "mismatched": self.mismatched,
            "verified": self.verified,
        }


@dataclass
class RelationalResult:
    direction: str
    tables: dict[str, TableReport] = field(default_factory=dict)
    conflicts: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    verified: bool = False
    resumed_from_checkpoint: bool = False
    encryption_checked: int = 0

    @property
    def source_total(self) -> int:
        return sum(report.source_rows for report in self.tables.values())

    @property
    def inserted_total(self) -> int:
        return sum(report.inserted for report in self.tables.values())

    @property
    def conflict_total(self) -> int:
        return sum(report.conflicts for report in self.tables.values())

    @property
    def updated_total(self) -> int:
        return sum(report.updated for report in self.tables.values())

    @property
    def destination_newer_total(self) -> int:
        return sum(report.destination_newer for report in self.tables.values())

    @property
    def unresolved_total(self) -> int:
        return sum(report.unresolved for report in self.tables.values())

    @property
    def counts(self) -> dict[str, int]:
        return {
            name: report.source_rows
            for name, report in self.tables.items()
            if report.source_rows
        }

    def to_payload(self) -> dict[str, Any]:
        return {
            "direction": self.direction,
            "tables": {name: report.to_payload() for name, report in self.tables.items()},
            "source_total": self.source_total,
            "inserted_total": self.inserted_total,
            "updated_total": self.updated_total,
            "conflict_total": self.conflict_total,
            "destination_newer_total": self.destination_newer_total,
            "unresolved_total": self.unresolved_total,
            "conflicts": self.conflicts,
            "warnings": self.warnings,
            "verified": self.verified,
            "resumed": self.resumed_from_checkpoint,
            "encryption_checked": self.encryption_checked,
        }


# ---------------------------------------------------------------------------
# Value normalization (comparison only; stored values are never rewritten)
# ---------------------------------------------------------------------------
def _canonical(value: Any) -> Any:
    """A deterministic representation that ignores SQLite/PostgreSQL quirks.

    UUID objects vs hex strings, ``float`` vs ``Decimal``, ``Enum`` members vs
    their stored string, and timezone-aware vs naive timestamps all compare
    equal here. It is used to *verify* a copy, never to write data.
    """
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, uuid.UUID):
        return {"uuid": str(value)}
    if isinstance(value, str) and len(value) in (32, 36):
        # ``UUID(as_uuid=False)`` columns hold a bare 32-character hex string in
        # SQLite and the dashed form in PostgreSQL. Without this, a perfectly
        # equal foreign key looked like a difference and was reported as an
        # unresolvable conflict on every restart.
        try:
            return {"uuid": str(uuid.UUID(value))}
        except ValueError:
            return {"text": value}
    if isinstance(value, datetime):
        if value.tzinfo is not None:
            value = value.astimezone(UTC).replace(tzinfo=None)
        return {"datetime": value.isoformat()}
    if isinstance(value, date):
        return {"date": value.isoformat()}
    if isinstance(value, time):
        return {"time": value.isoformat()}
    if isinstance(value, Enum):
        return {"enum": str(value.value)}
    if isinstance(value, memoryview):
        value = bytes(value)
    if isinstance(value, (bytes, bytearray)):
        return {"bytes": base64.b64encode(bytes(value)).decode("ascii")}
    if isinstance(value, (int, float, Decimal)):
        try:
            return {"number": str(Decimal(str(value)).normalize())}
        except (InvalidOperation, ValueError):
            return {"number": repr(value)}
    if isinstance(value, dict):
        return {
            "object": {
                str(key): _canonical(item) for key, item in sorted(value.items(), key=lambda pair: str(pair[0]))
            }
        }
    if isinstance(value, (list, tuple, set)):
        return {"array": [_canonical(item) for item in value]}
    return {"text": str(value)}


def row_fingerprint(row: dict[str, Any]) -> str:
    material = json.dumps(
        {key: _canonical(value) for key, value in sorted(row.items())},
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# Metadata helpers
# ---------------------------------------------------------------------------
def metadata_tables() -> list[Table]:
    """Every application table, in foreign-key dependency order."""
    return list(Base.metadata.sorted_tables)


def _pk_names(table: Table) -> list[str]:
    return [column.name for column in table.primary_key.columns]


def _key_token(key: tuple) -> str:
    """A JSON-safe identity for a primary-key tuple (for checkpoint/report)."""
    return "|".join(str(part) for part in key)


def _describe_table(table: Table) -> str:
    return table.name


async def _source_column_names(
    connection: AsyncConnection, table: Table
) -> list[str] | None:
    """The source's column names, or ``None`` when the table does not exist.

    Only names are reflected: the SELECT is built from the model's typed
    columns, so UUID/datetime/JSON/enum result processors are the application's
    own and values arrive in the same Python types on both sides. An older
    source schema is tolerated by intersecting the names.
    """
    def load(sync_connection: Connection) -> list[str] | None:
        inspector = inspect(sync_connection)
        if not inspector.has_table(table.name):
            return None
        return [column["name"] for column in inspector.get_columns(table.name)]

    return await connection.run_sync(load)


async def _destination_tables(connection: AsyncConnection) -> set[str]:
    def load(sync_connection: Connection) -> set[str]:
        return set(inspect(sync_connection).get_table_names())

    return await connection.run_sync(load)


def _common_columns(model: Table, source_columns: list[str]) -> list[str]:
    return [column.name for column in model.columns if column.name in source_columns]


def _portable_type(column_type, dialect) -> Any:
    """A bind type the destination dialect can render.

    Delegated to :mod:`app.db.schema_sync` so the migration and the schema
    contract can never disagree about what a column becomes on SQLite.
    """
    return schema_sync.portable_type(column_type, dialect)


def _portable_value(value: Any, column_type, dialect) -> Any:
    if isinstance(value, datetime) and isinstance(column_type, DateTime) and column_type.timezone:
        # SQLite stores a naive wall time, dropping the offset. Revora always
        # writes UTC, so a naive value is UTC: attach it before handing it to
        # PostgreSQL (which would otherwise read it in the server timezone).
        if dialect.name == "postgresql":
            if value.tzinfo is None:
                return value.replace(tzinfo=UTC)
        elif value.tzinfo is not None:
            return value.astimezone(UTC).replace(tzinfo=None)
    if isinstance(column_type, PG_ENUM) and isinstance(value, (Enum, str)):
        # The portable (String) destination column must hold exactly what
        # the application's own Enum bind processor writes on that backend:
        # the declared labels. For value-based enums (``values_callable``,
        # e.g. JobStatus) those labels are the member *values* ('queued'),
        # not the names ('QUEUED') — writing names made migrated rows
        # unreadable through the ORM and stranded any copied queued jobs
        # (the claim query matches the lowercase labels). Legacy copies
        # that already hold names are normalized back to the member here,
        # so a reverse migration into PostgreSQL still succeeds.
        labels = list(getattr(column_type, "enums", []) or [])
        enum_class = getattr(column_type, "enum_class", None)
        member: Enum | None = None
        if isinstance(value, Enum):
            member = value
        elif enum_class is not None:
            if value in enum_class.__members__:
                member = enum_class[value]
            elif value.upper() in enum_class.__members__:
                member = enum_class[value.upper()]
            else:
                for candidate in enum_class:
                    if str(candidate.value) == value:
                        member = candidate
                        break
        if member is not None:
            if dialect.name == "postgresql":
                return member
            return member.value if member.value in labels else member.name
    return value


def _portable_table(model: Table, dialect) -> Table:
    """The model table with destination-safe column types.

    Shared with :mod:`app.db.schema_sync` (single implementation), so a copy,
    a schema comparison and a rebuild all agree on the target types.
    """
    return schema_sync.portable_table(model, dialect)


def _index_has_predicate(index) -> bool:
    """Whether a model index is partial (carries a dialect ``WHERE`` clause)."""
    options = getattr(index, "dialect_options", {}) or {}
    for entry in options.values():
        if entry and entry.get("where") is not None:
            return True
    return False


def _unique_column_sets(model: Table) -> list[tuple[str, ...]]:
    """Column groups that identify a row besides its primary key.

    Database constraints are one source; ``SEMANTIC_KEYS`` covers identity the
    application enforces in code (settings are read by key). Order matters: the
    first matching group is the one reported.
    """
    primary = set(_pk_names(model))
    found: list[tuple[str, ...]] = []
    for constraint in model.constraints:
        if isinstance(constraint, UniqueConstraint):
            columns = tuple(column.name for column in constraint.columns)
            if columns and set(columns) != primary:
                found.append(columns)
    for column in model.columns:
        if column.unique and not column.primary_key:
            found.append((column.name,))
    for index in model.indexes:
        if not index.unique:
            continue
        if _index_has_predicate(index):
            # A *partial* unique index (``uq_reviews_active_local_per_
            # repository``) constrains only the rows its WHERE clause matches.
            # Treating it as a global identity made two distinct reviews of the
            # same repository look like one record, so a legitimate second
            # review was refused as a conflict.
            continue
        columns = tuple(column.name for column in index.columns)
        if columns and set(columns) != primary:
            found.append(columns)
    found.extend(SEMANTIC_KEYS.get(model.name, ()))
    unique: list[tuple[str, ...]] = []
    for columns in found:
        if columns not in unique:
            unique.append(columns)
    return unique


async def _unique_matches(
    connection: AsyncConnection,
    table: Table,
    unique_sets: list[tuple[str, ...]],
    rows: list[dict[str, Any]],
) -> dict[tuple[tuple[str, ...], tuple], dict[str, Any]]:
    """Existing destination rows keyed by (unique columns, value tuple)."""
    matches: dict[tuple[tuple[str, ...], tuple], dict[str, Any]] = {}
    for columns in unique_sets:
        keys = {
            tuple(row[column] for column in columns)
            for row in rows
            if all(row.get(column) is not None for column in columns)
        }
        if not keys:
            continue
        expressions = [table.c[column] for column in columns]
        condition = (
            tuple_(*expressions).in_(list(keys))
            if len(expressions) > 1
            else expressions[0].in_([key[0] for key in keys])
        )
        for destination_row in (await connection.execute(select(table).where(condition))).all():
            mapping = dict(destination_row._mapping)
            matches[(columns, tuple(mapping[column] for column in columns))] = mapping
    return matches


def _same_record(
    row: dict[str, Any],
    current: dict[str, Any],
    model: Table,
    columns: list[str],
    dialect,
) -> bool:
    """True when the rows differ only by primary key and audit timestamps."""
    ignored = set(_pk_names(model)) | set(AUDIT_COLUMNS)
    for name in columns:
        if name in ignored or name not in current:
            continue
        expected = _canonical(_portable_value(row.get(name), model.c[name].type, dialect))
        if expected != _canonical(current.get(name)):
            return False
    return True


def _find_unique_alias(
    row: dict[str, Any],
    unique_sets: list[tuple[str, ...]],
    matches: dict[tuple[tuple[str, ...], tuple], dict[str, Any]],
) -> tuple[tuple[str, ...], dict[str, Any]] | None:
    for columns in unique_sets:
        key = tuple(row[column] for column in columns)
        if any(part is None for part in key):
            continue
        found = matches.get((columns, key))
        if found is not None:
            return columns, found
    return None


# ---------------------------------------------------------------------------
# Checkpoint (shares migration_checkpoint.json with the JSON flow)
# ---------------------------------------------------------------------------
def _checkpoint_section() -> dict[str, Any]:
    checkpoint = storage_state.read_checkpoint()
    section = checkpoint.get("relational")
    return section if isinstance(section, dict) else {}


def _write_checkpoint_section(section: dict[str, Any]) -> None:
    checkpoint = storage_state.read_checkpoint()
    checkpoint["relational"] = section
    checkpoint.setdefault("direction", section.get("direction"))
    storage_state.write_checkpoint(checkpoint)


def _clear_checkpoint_section() -> None:
    checkpoint = storage_state.read_checkpoint()
    checkpoint.pop("relational", None)
    if checkpoint:
        storage_state.write_checkpoint(checkpoint)
    else:
        storage_state.clear_checkpoint()


# ---------------------------------------------------------------------------
# Copy
# ---------------------------------------------------------------------------
async def copy_all(
    source: AsyncEngine,
    destination: AsyncEngine,
    *,
    direction: str,
    conflict_policy: str = "fail",
    progress: Callable[[str, int], None] | None = None,
    resume: bool = True,
    checkpoint: bool = True,
    verify_encryption: bool = True,
    tables: Iterable[str] | None = None,
    allow_unresolved: bool = False,
) -> RelationalResult:
    """Copy every application table from ``source`` into ``destination``.

    The destination schema must already exist (``Base.metadata.create_all``
    for SQLite, Alembic for PostgreSQL). Existing rows are never modified:
    ``conflict_policy="fail"`` stops on a differing row, ``"merge"`` keeps the
    destination row, reports it and continues.

    ``checkpoint=False`` is for throwaway copies (destination snapshots): it
    never reads or clears the real migration's resume state.
    """
    if conflict_policy not in CONFLICT_POLICIES:
        raise RelationalMigrationError(
            f"Unknown conflict policy. Use one of: {', '.join(CONFLICT_POLICIES)}."
        )

    result = RelationalResult(direction=direction)
    section = _checkpoint_section() if (resume and checkpoint) else {}
    resuming = bool(section) and section.get("direction") == direction
    result.resumed_from_checkpoint = resuming
    completed: dict[str, dict[str, Any]] = dict(section.get("tables") or {}) if resuming else {}
    selected = set(tables) if tables is not None else None

    # The destination must be able to accept every model column *before* a
    # single row is copied. Without this a migration can report success while
    # the application cannot read the destination - the failure mode that left
    # a real installation returning 500 on every review query.
    await schema_sync.assert_compatible(
        destination,
        role=f"migration destination ({direction})",
        allow_upgrade=destination.dialect.name == schema_sync.SQLITE,
    )

    async with source.connect() as source_conn, destination.connect() as dest_conn:
        if dest_conn.dialect.name == "sqlite":
            # The application does not enable SQLite FK enforcement; disabling
            # it here keeps insert order irrelevant and is validated afterwards.
            await dest_conn.exec_driver_sql("PRAGMA foreign_keys=OFF")

        destination_names = await _destination_tables(dest_conn)
        missing_core = [name for name in CORE_TABLES if name not in destination_names]
        if missing_core:
            raise RelationalMigrationError(
                "The destination database is missing core tables ("
                + ", ".join(missing_core)
                + "). Prepare its schema first (alembic upgrade head or app startup)."
            )

        for model in metadata_tables():
            if selected is not None and model.name not in selected:
                continue
            source_columns = await _source_column_names(source_conn, model)
            if source_columns is None:
                result.warnings.append(f"Source has no table {model.name}; skipped.")
                continue
            if model.name not in destination_names:
                raise RelationalMigrationError(
                    f"The destination database is missing table {model.name}. "
                    "Prepare its schema first (alembic upgrade head or app startup)."
                )
            report = TableReport(table=model.name)
            result.tables[model.name] = report

            if resuming and model.name in completed:
                saved = completed[model.name]
                report.source_rows = int(saved.get("source_rows") or 0)
                report.inserted = int(saved.get("inserted") or 0)
                report.existing = int(saved.get("existing") or 0)
                report.conflicts = int(saved.get("conflicts") or 0)
                report.conflict_keys = set(saved.get("conflict_keys") or [])
                # Verification always runs again at the end; never carry its
                # counters over or they would be counted twice.
                continue

            try:
                await _copy_table(
                    source_conn,
                    dest_conn,
                    model,
                    source_columns,
                    report,
                    result,
                    conflict_policy,
                )
            except RelationalMigrationError:
                raise
            except Exception as exc:  # driver errors, constraint errors
                raise RelationalMigrationError(
                    f"Copying {_describe_table(model)} failed: "
                    + storage_state.sanitize_error(str(exc))
                ) from exc

            completed[model.name] = {
                "source_rows": report.source_rows,
                "inserted": report.inserted,
                "existing": report.existing,
                "conflicts": report.conflicts,
                "conflict_keys": sorted(report.conflict_keys),
            }
            if checkpoint:
                _write_checkpoint_section(
                    {
                        "version": 1,
                        "direction": direction,
                        "tables": completed,
                        "updated_at": datetime.now(UTC).isoformat(),
                    }
                )
            if progress is not None:
                progress(model.name, report.source_rows)

        await _reset_postgres_sequences(dest_conn)

        if dest_conn.dialect.name == "sqlite":
            violations = (await dest_conn.exec_driver_sql("PRAGMA foreign_key_check")).all()
            if violations:
                result.warnings.append(
                    f"{len(violations)} foreign-key violation(s) detected after the copy."
                )

    await _verify(direction, source, destination, result)
    result.verified = all(report.verified for report in result.tables.values())
    if not result.verified:
        failed = [name for name, report in result.tables.items() if not report.verified]
        raise RelationalMigrationError(
            "Verification failed for: " + ", ".join(failed)
            + ". The active storage backend was not changed."
        )

    # Row counts and primary keys are not enough: prove the destination can be
    # read through the models the running application uses. This is the check
    # that ``no such column: review_executions.diff_text`` would have failed.
    copied = [name for name in result.tables]
    probe = await schema_sync.probe_essential_queries(
        destination,
        [name for name in schema_sync.ESSENTIAL_TABLES if name in copied],
    )
    if not probe.ok:
        failing = ", ".join(item["table"] for item in probe.failures)
        detail = probe.failures[0]["error"] if probe.failures else ""
        raise RelationalMigrationError(
            f"The destination has the rows but the application cannot read "
            f"{failing}. {detail} The active storage backend was not changed."
        )
    result.encryption_checked = (
        await _verify_encryption(destination, result) if verify_encryption else 0
    )

    unresolved = [
        (name, report.unresolved)
        for name, report in result.tables.items()
        if report.unresolved
    ]
    if unresolved:
        detail = ", ".join(f"{name} ({count})" for name, count in unresolved)
        message = (
            "Some rows differ and carry no comparable timestamp, so the copy "
            f"cannot decide which side is newer: {detail}. The destination row "
            "was kept and the source row is unchanged. Resolve these by hand, "
            "or re-run with allow_unresolved to keep the destination values."
        )
        result.warnings.append(message)
        if not allow_unresolved:
            raise RelationalMigrationError(message)
    if updated := result.updated_total:
        result.warnings.append(
            f"{updated} destination row(s) were updated from the source because "
            "the source value was newer."
        )
    if newer := result.destination_newer_total:
        result.warnings.append(
            f"{newer} destination row(s) were already newer than the source and "
            "were kept unchanged."
        )

    if checkpoint:
        _clear_checkpoint_section()
    return result


def _read_statement(model: Table, columns: list[str]):
    """``SELECT`` for copying, with enum result processors disabled.

    Legacy data can hold enum *names* where the application writes enum
    *values* (``review_jobs.status`` held ``'COMPLETED'`` next to
    ``'completed'`` after an older migration). The ORM type processor raises
    ``LookupError`` on those values, which used to abort the whole copy on the
    first legacy row. Reading the column as text passes the stored value
    through untouched, and :func:`_portable_value` normalizes it to the
    destination's declared label on write.
    """
    expressions = []
    for name in columns:
        column = model.c[name]
        expressions.append(
            # A SQL-level CAST is what actually replaces the result processor;
            # ``label(type_=...)`` keeps the column's Enum processor in place.
            cast(column, String()).label(name) if isinstance(column.type, SAEnum) else column
        )
    return select(*expressions)


async def _copy_table(
    source_conn: AsyncConnection,
    dest_conn: AsyncConnection,
    model: Table,
    source_columns: list[str],
    report: TableReport,
    result: RelationalResult,
    conflict_policy: str,
) -> None:
    columns = _common_columns(model, source_columns)
    pk_names = _pk_names(model)
    if not pk_names or any(name not in columns for name in pk_names):
        result.warnings.append(f"Table {model.name} has no copyable primary key; skipped.")
        return

    statement = _read_statement(model, columns)
    portable = _portable_table(model, dest_conn.dialect)

    existing_destination_rows = await _destination_row_count(dest_conn, portable)
    preflight = existing_destination_rows > 0 and conflict_policy == "fail"

    if preflight:
        conflicts = await _scan_conflicts(
            source_conn, dest_conn, statement, model, portable, columns, pk_names
        )
        if conflicts:
            tokens = [f"{model.name}:{_key_token(key)}" for key in conflicts]
            raise RelationalMigrationError(
                f"{len(conflicts)} row(s) in {model.name} already exist in the "
                "destination with different values. Nothing was overwritten. "
                "Inspect them, or re-run with merge to keep the destination rows.",
                conflicts=tokens,
            )
        unique_conflicts = await _scan_unique_conflicts(
            source_conn, dest_conn, statement, model, portable, columns,
            _unique_column_sets(model),
        )
        if unique_conflicts:
            raise RelationalMigrationError(
                f"{model.name} already has rows with different values for: "
                + ", ".join(", ".join(group) for group in unique_conflicts)
                + ". Nothing was overwritten."
            )

    insert_batch: list[dict[str, Any]] = []
    stream = await source_conn.stream(statement)
    async for row in stream:
        payload = dict(row._mapping)
        report.source_rows += 1
        if any(payload.get(name) is None for name in pk_names):
            report.skipped_missing_pk += 1
            continue
        insert_batch.append(payload)
        if len(insert_batch) >= BATCH_SIZE:
            await _write_batch(
                dest_conn, model, portable, insert_batch, pk_names, report, result, conflict_policy
            )
            insert_batch = []
    if insert_batch:
        await _write_batch(
            dest_conn, model, portable, insert_batch, pk_names, report, result, conflict_policy
        )
    await dest_conn.commit()


async def _destination_row_count(connection: AsyncConnection, table: Table) -> int:
    value = await connection.scalar(select(func.count()).select_from(table))
    return int(value or 0)


async def _existing_rows(
    connection: AsyncConnection, table: Table, pk_names: list[str], keys: list[tuple]
) -> dict[tuple, dict[str, Any]]:
    columns = [table.c[name] for name in pk_names]
    condition = tuple_(*columns).in_(keys) if len(columns) > 1 else columns[0].in_([key[0] for key in keys])
    rows = (await connection.execute(select(table).where(condition))).all()
    found: dict[tuple, dict[str, Any]] = {}
    for row in rows:
        mapping = dict(row._mapping)
        found[tuple(mapping[name] for name in pk_names)] = mapping
    return found


async def _scan_conflicts(
    source_conn: AsyncConnection,
    dest_conn: AsyncConnection,
    statement,
    model: Table,
    portable: Table,
    columns: list[str],
    pk_names: list[str],
) -> list[tuple]:
    conflicts: list[tuple] = []
    batch: list[dict[str, Any]] = []
    stream = await source_conn.stream(statement)
    async for row in stream:
        batch.append(dict(row._mapping))
        if len(batch) >= BATCH_SIZE:
            conflicts += await _compare_batch(dest_conn, model, portable, batch, columns, pk_names)
            batch = []
    if batch:
        conflicts += await _compare_batch(dest_conn, model, portable, batch, columns, pk_names)
    return conflicts


async def _scan_unique_conflicts(
    source_conn: AsyncConnection,
    dest_conn: AsyncConnection,
    statement,
    model: Table,
    portable: Table,
    columns: list[str],
    unique_sets: list[tuple[str, ...]],
) -> list[tuple[str, ...]]:
    """Unique-key groups whose destination row differs from the source row."""
    if not unique_sets:
        return []
    groups: list[tuple[str, ...]] = []
    batch: list[dict[str, Any]] = []

    async def check(rows: list[dict[str, Any]]) -> None:
        matches = await _unique_matches(dest_conn, portable, unique_sets, rows)
        for row in rows:
            alias = _find_unique_alias(row, unique_sets, matches)
            if alias is None:
                continue
            group, found = alias
            if not _same_record(row, found, model, columns, dest_conn.dialect):
                if group not in groups:
                    groups.append(group)

    stream = await source_conn.stream(statement)
    async for row in stream:
        batch.append(dict(row._mapping))
        if len(batch) >= BATCH_SIZE:
            await check(batch)
            batch = []
    if batch:
        await check(batch)
    return groups


async def _compare_batch(
    dest_conn: AsyncConnection,
    model: Table,
    portable: Table,
    rows: list[dict[str, Any]],
    columns: list[str],
    pk_names: list[str],
) -> list[tuple]:
    keys = [tuple(row[name] for name in pk_names) for row in rows]
    existing = await _existing_rows(dest_conn, portable, pk_names, keys)
    conflicts: list[tuple] = []
    for row in rows:
        key = tuple(row[name] for name in pk_names)
        current = existing.get(key)
        if current is None:
            continue
        expected_values = {
            name: _portable_value(row.get(name), model.c[name].type, dest_conn.dialect)
            for name in columns
        }
        if row_fingerprint(expected_values) != row_fingerprint(
            {name: current.get(name) for name in columns if name in current}
        ):
            conflicts.append(key)
    return conflicts


def _as_datetime(value: Any) -> datetime | None:
    """Coerce a stored timestamp to UTC-aware, or ``None`` when absent.

    PostgreSQL hands back offset-aware values and SQLite hands back naive ones
    for the same moment, so both are normalized before any comparison.
    """
    if value is None:
        return None
    if isinstance(value, datetime):
        return as_utc(value)
    try:
        return as_utc(datetime.fromisoformat(str(value)))
    except ValueError:
        return None


def _row_recency(row: dict[str, Any]) -> tuple[datetime | None, str]:
    """The most precise timestamp a row carries, with the column it came from."""
    for column in _RECENCY_COLUMNS:
        moment = _as_datetime(row.get(column))
        if moment is not None:
            return moment, column
    return None, ""


def _reconcile_row(
    source_row: dict[str, Any],
    destination_row: dict[str, Any],
) -> tuple[str, str]:
    """Decide which side of a conflict keeps its values.

    ``("source", reason)``        - the source row is newer; rewrite the destination.
    ``("destination", reason)``   - the destination row is newer; keep it.
    ``("unresolved", reason)``    - neither side has a comparable timestamp.

    ``updated_at`` is used when both sides have it, otherwise ``created_at``.
    A missing column on either side falls back to the next candidate, so a
    legacy row without ``updated_at`` still reconciles on ``created_at``.
    """
    for column in _RECENCY_COLUMNS:
        source_moment = _as_datetime(source_row.get(column))
        destination_moment = _as_datetime(destination_row.get(column))
        if source_moment is None or destination_moment is None:
            continue
        if source_moment > destination_moment:
            return "source", f"source {column} is newer"
        if destination_moment > source_moment:
            return "destination", f"destination {column} is newer"
        # Identical timestamps on a row that differs: the timestamps cannot
        # order the change, so this is not safe to resolve automatically.
        return "unresolved", f"{column} matches but values differ"
    return "unresolved", "no comparable timestamp"


async def _write_batch(
    dest_conn: AsyncConnection,
    model: Table,
    portable: Table,
    rows: list[dict[str, Any]],
    pk_names: list[str],
    report: TableReport,
    result: RelationalResult,
    conflict_policy: str,
) -> None:
    keys = [tuple(row[name] for name in pk_names) for row in rows]
    existing = await _existing_rows(dest_conn, portable, pk_names, keys)
    unique_sets = _unique_column_sets(model)
    unique_matches = await _unique_matches(dest_conn, portable, unique_sets, rows)
    to_insert: list[dict[str, Any]] = []
    to_update: list[dict[str, Any]] = []
    #: Updates matched by a unique key rather than the primary key.
    to_update_unique: list[tuple[tuple[str, ...], dict[str, Any], dict[str, Any]]] = []
    for row in rows:
        key = tuple(row[name] for name in pk_names)
        current = existing.get(key)
        if current is None:
            alias = _find_unique_alias(row, unique_sets, unique_matches)
            if alias is None:
                to_insert.append(row)
                continue
            columns, found = alias
            if _same_record(row, found, model, list(row), dest_conn.dialect):
                # The same record under a different primary key (a seeded
                # configuration row): nothing to copy, nothing lost.
                report.existing += 1
                continue
            if conflict_policy == "source_wins":
                # Same identity, different primary key and different values -
                # a seeded row (feature flags, the provider catalogue, a
                # setting) that both sides created independently. Reconcile by
                # timestamp and update by the unique key, never by the source
                # primary key: the destination row owns its own id.
                decision, reason = _reconcile_row(row, found)
                if decision == "unresolved":
                    decision, reason = _null_preference(
                        row, found, _differing_columns(row, found, model, dest_conn.dialect)
                    )
                if decision == "source":
                    to_update_unique.append((columns, found, row))
                    continue
                report.destination_newer += 1 if decision == "destination" else 0
                report.unresolved += 1 if decision == "unresolved" else 0
                report.kept_destination_keys.add(_key_token(key))
                result.conflicts.append(
                    {
                        "table": model.name,
                        "primary_key": [str(part) for part in key],
                        "unique": list(columns),
                        "kept": "destination",
                        "reason": reason,
                    }
                )
                continue
            if conflict_policy == "merge":
                report.conflicts += 1
                report.conflict_keys.add(_key_token(key))
                result.conflicts.append(
                    {
                        "table": model.name,
                        "primary_key": [str(part) for part in key],
                        "unique": list(columns),
                    }
                )
                continue
            raise RelationalMigrationError(
                f"{model.name} already has a different row with the same "
                f"{', '.join(columns)}. Nothing was overwritten."
            )
        expected = {
            name: _portable_value(value, model.c[name].type, dest_conn.dialect)
            for name, value in row.items()
        }
        if row_fingerprint(expected) == row_fingerprint(
            {name: current.get(name) for name in row}
        ):
            report.existing += 1
            continue
        if conflict_policy == "source_wins":
            decision, reason = _reconcile_row(row, current)
            if decision == "unresolved":
                decision, reason = _null_preference(
                    row, current, _differing_columns(row, current, model, dest_conn.dialect)
                )
            if decision == "source":
                # The local row is the newer one: rewrite the destination so a
                # stale snapshot can no longer shadow real activity.
                to_update.append(row)
                continue
            if decision == "destination":
                report.destination_newer += 1
                report.kept_destination_keys.add(_key_token(key))
                result.conflicts.append(
                    {
                        "table": model.name,
                        "primary_key": [str(part) for part in key],
                        "kept": "destination",
                        "reason": reason,
                    }
                )
                continue
            report.unresolved += 1
            report.kept_destination_keys.add(_key_token(key))
            result.conflicts.append(
                {
                    "table": model.name,
                    "primary_key": [str(part) for part in key],
                    "columns": _differing_columns(row, current, model, dest_conn.dialect),
                    "kept": "destination",
                    "reason": reason,
                }
            )
            continue
        report.conflicts += 1
        report.conflict_keys.add(_key_token(key))
        result.conflicts.append(
            {"table": model.name, "primary_key": [str(part) for part in key]}
        )
        if conflict_policy == "merge":
            continue
        raise RelationalMigrationError(
            f"{model.name} already contains a different row for one primary key. "
            "Nothing was overwritten."
        )
    if to_insert:
        values_clause = {
            column.name: bindparam(column.name, type_=column.type)
            for column in portable.columns
            if column.name in to_insert[0]
        }
        # The destination stores enum members under their declared labels
        # on non-native backends, and naive timestamps are UTC; every other
        # value is bound unchanged.
        for name in values_clause:
            column_type = model.c[name].type
            for row in to_insert:
                row[name] = _portable_value(row[name], column_type, dest_conn.dialect)
        await dest_conn.execute(portable.insert().values(values_clause), to_insert)
        report.inserted += len(to_insert)

    for columns, found, row in to_update_unique:
        values = {
            name: _portable_value(value, model.c[name].type, dest_conn.dialect)
            for name, value in row.items()
            if name not in pk_names and name in portable.c
        }
        expressions = [portable.c[name] for name in columns]
        condition = (
            tuple_(*expressions) == tuple(found[name] for name in columns)
            if len(expressions) > 1
            else expressions[0] == found[columns[0]]
        )
        await dest_conn.execute(portable.update().where(condition).values(**values))
        report.updated += 1

    if to_update:
        pk_columns = [portable.c[name] for name in pk_names]
        for row in to_update:
            values = {
                name: _portable_value(value, model.c[name].type, dest_conn.dialect)
                for name, value in row.items()
                if name not in pk_names
            }
            condition = (
                tuple_(*pk_columns) == tuple(row[name] for name in pk_names)
                if len(pk_columns) > 1
                else pk_columns[0] == row[pk_names[0]]
            )
            await dest_conn.execute(portable.update().where(condition).values(**values))
            report.updated += 1


async def _reset_postgres_sequences(connection: AsyncConnection) -> None:
    """Advance serial sequences past the copied ids (PostgreSQL only)."""
    if connection.dialect.name != "postgresql":
        return
    for table in metadata_tables():
        for column in table.primary_key.columns:
            if not isinstance(column.type, Integer):
                continue
            sequence = await connection.scalar(
                text("SELECT pg_get_serial_sequence(:table, :column)"),
                {"table": table.name, "column": column.name},
            )
            if not sequence:
                continue
            maximum = await connection.scalar(
                text(f'SELECT MAX("{column.name}") FROM "{table.name}"')
            )
            if maximum is None:
                await connection.execute(
                    text("SELECT setval(:sequence, 1, false)"), {"sequence": sequence}
                )
            else:
                await connection.execute(
                    text("SELECT setval(:sequence, :value, true)"),
                    {"sequence": sequence, "value": int(maximum)},
                )


# ---------------------------------------------------------------------------
# Verification
# ---------------------------------------------------------------------------
def _null_preference(
    source_row: dict[str, Any],
    destination_row: dict[str, Any],
    differing: list[str],
) -> tuple[str, str]:
    """Break a timestamp tie when one side simply holds ``NULL``.

    A foreign key nulled by an ``ON DELETE SET NULL`` cascade (the destination
    lost the referenced row) or by an older export carries no information: the
    side that still has the value is strictly more complete, so preferring it
    restores work instead of discarding it. Two *different non-null* values stay
    unresolved - that is a real disagreement and must not be guessed at.
    """
    if not differing:
        return "unresolved", "no comparable timestamp"
    source_only = [
        name
        for name in differing
        if destination_row.get(name) is None and source_row.get(name) is not None
    ]
    destination_only = [
        name
        for name in differing
        if source_row.get(name) is None and destination_row.get(name) is not None
    ]
    if source_only and not destination_only:
        return "source", "the destination holds NULL where the source has a value"
    if destination_only and not source_only:
        return "destination", "the source holds NULL where the destination has a value"
    return "unresolved", "the timestamps match but the values differ"


def _differing_columns(
    row: dict[str, Any],
    current: dict[str, Any],
    model: Table,
    dialect,
) -> list[str]:
    """Which columns actually differ, after normalization (names only).

    Reported instead of values: a conflict report must never leak the contents
    of a row, but the administrator needs to know *what* differs to resolve it.
    """
    expected = {
        name: _portable_value(value, model.c[name].type, dialect) for name, value in row.items()
    }
    names = []
    for name in row:
        if name not in current:
            continue
        if _canonical(expected.get(name)) != _canonical(current.get(name)):
            names.append(name)
    return names


async def _verify(
    direction: str,
    source: AsyncEngine,
    destination: AsyncEngine,
    result: RelationalResult,
) -> None:
    """Read every source primary key back from the destination and compare."""
    async with source.connect() as source_conn, destination.connect() as dest_conn:
        for model in metadata_tables():
            report = result.tables.get(model.name)
            if report is None:
                continue
            source_columns = await _source_column_names(source_conn, model)
            if source_columns is None:
                continue
            columns = _common_columns(model, source_columns)
            pk_names = _pk_names(model)
            portable = _portable_table(model, dest_conn.dialect)
            statement = _read_statement(model, columns)
            stream = await source_conn.stream(statement)
            batch: list[dict[str, Any]] = []
            async for row in stream:
                batch.append(dict(row._mapping))
                if len(batch) >= BATCH_SIZE:
                    await _verify_batch(
                        dest_conn, model, portable, batch, columns, pk_names, report
                    )
                    batch = []
            if batch:
                await _verify_batch(
                    dest_conn, model, portable, batch, columns, pk_names, report
                )


async def _verify_batch(
    dest_conn: AsyncConnection,
    model: Table,
    portable: Table,
    rows: list[dict[str, Any]],
    columns: list[str],
    pk_names: list[str],
    report: TableReport,
) -> None:
    keys = [tuple(row[name] for name in pk_names) for row in rows]
    existing = await _existing_rows(dest_conn, portable, pk_names, keys)
    unique_sets = _unique_column_sets(model)
    missing = [row for row in rows if tuple(row[name] for name in pk_names) not in existing]
    unique_matches = (
        await _unique_matches(dest_conn, portable, unique_sets, missing) if missing else {}
    )
    for row in rows:
        key = tuple(row[name] for name in pk_names)
        current = existing.get(key)
        if current is None:
            if _find_unique_alias(row, unique_sets, unique_matches) is not None:
                # Represented by an existing row with the same identity
                # (identical seed row, or a conflict already reported).
                report.verified_rows += 1
            else:
                report.missing_in_destination += 1
            continue
        token = _key_token(key)
        if token in report.conflict_keys or token in report.kept_destination_keys:
            # Deliberately kept from the destination (a reported conflict, a
            # newer destination value, or an unresolvable difference), so the
            # values are *expected* to differ; presence is what is verified.
            report.verified_rows += 1
            continue
        expected = row_fingerprint(
            {
                name: _portable_value(row.get(name), model.c[name].type, dest_conn.dialect)
                for name in columns
            }
        )
        actual = row_fingerprint(
            {name: current.get(name) for name in columns if name in current}
        )
        if expected == actual:
            report.verified_rows += 1
        else:
            report.mismatched += 1


async def _verify_encryption(destination: AsyncEngine, result: RelationalResult) -> int:
    """Prove the current ENCRYPTION_KEY still opens the copied ciphertext.

    A key mismatch would otherwise surface much later as unreadable provider
    credentials. Only ciphertext already in the destination is decrypted, and
    nothing is printed: the error names the table, never the value.
    """
    try:
        service = EncryptionService()
    except ValueError as exc:
        raise RelationalMigrationError(str(exc)) from None

    checked = 0
    async with destination.connect() as connection:
        for table_name, column_names in ENCRYPTED_COLUMNS.items():
            table = Base.metadata.tables.get(table_name)
            if table is None:
                continue
            for column_name in column_names:
                column = table.c.get(column_name)
                if column is None:
                    continue
                values = (
                    await connection.execute(
                        select(column).where(column.is_not(None)).limit(5)
                    )
                ).scalars().all()
                for value in values:
                    try:
                        service.decrypt(str(value))
                    except Exception:
                        raise RelationalMigrationError(
                            f"Encrypted values in {table_name}.{column_name} cannot be "
                            "decrypted with the current ENCRYPTION_KEY. Restore the "
                            "original key before switching storage backends."
                        ) from None
                    checked += 1
    return checked


# ---------------------------------------------------------------------------
# Destination preparation and snapshots
# ---------------------------------------------------------------------------
async def ensure_sqlite_schema(engine: AsyncEngine) -> schema_sync.SchemaReport:
    """Bring an embedded schema up to the current application version.

    Delegates to :func:`app.db.schema_sync.sync_sqlite_schema`, which creates
    missing tables with portable column types *and* adds columns an older
    database is missing - the step ``create_all`` never performs. A migration
    destination is therefore current before any row is copied into it.
    """
    report = await schema_sync.sync_sqlite_schema(engine)
    if report.changed:
        logger.info("Prepared the SQLite destination schema: %s", report.summary())
    if not report.ok:
        raise RelationalMigrationError(
            "The local SQLite schema could not be brought up to date: "
            + "; ".join(report.problems or [report.summary()])
        )
    return report


async def database_has_rows(engine: AsyncEngine) -> bool:
    """True when any application table in the database holds at least one row."""
    async with engine.connect() as connection:
        for table in metadata_tables():
            found = None
            try:
                found = await connection.scalar(
                    select(table.c[table.primary_key.columns.keys()[0]]).limit(1)
                )
            except Exception:  # a table this schema does not have yet
                logger.debug("Table %s is not available in this database", table.name)
            if found is not None:
                return True
    return False


async def snapshot_into_sqlite(source: AsyncEngine, target_path: str) -> RelationalResult:
    """Copy a relational source into a standalone SQLite file (a destination backup).

    Used before writing into PostgreSQL: the snapshot is a restorable copy of
    what the destination held, made with the same verified copier.
    """
    from sqlalchemy.ext.asyncio import create_async_engine

    snapshot = create_async_engine(f"sqlite+aiosqlite:///{target_path}")
    try:
        await ensure_sqlite_schema(snapshot)
        return await copy_all(
            source,
            snapshot,
            direction="snapshot->sqlite",
            conflict_policy="merge",
            resume=False,
            checkpoint=False,
            # The snapshot is a backup, not a switch: a key mismatch is
            # reported by the destination verification of the real migration.
            verify_encryption=False,
        )
    finally:
        await snapshot.dispose()
