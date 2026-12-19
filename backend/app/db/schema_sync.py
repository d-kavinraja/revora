"""One authoritative schema contract for both storage backends.

Revora runs its relational models on two databases. They are kept in sync by
two *different* mechanisms, and that difference is the origin of the
"database is fine, the app is not" class of bug:

* **PostgreSQL** — Alembic owns the schema. ``alembic upgrade head`` creates
  and evolves it, and the revision stored in ``alembic_version`` is proof.
* **SQLite** — there is no migration step. ``Base.metadata.create_all()``
  creates *missing tables* and nothing else. A model that gains a column
  (``review_executions.diff_text`` is the one that broke a real installation)
  leaves every existing local database behind, permanently, because
  ``create_all`` is idempotent but never evolving.

A successful boot therefore proves nothing about the schema. This module is the
missing proof, and it is the only place that decides "is this database able to
serve the current application?".

The requirements are *derived from the application metadata* (``Base.metadata``
plus the Alembic heads), never hand-listed, so a future column is covered the
moment its model is registered.

Public API
----------
``inspect_database(engine)``
    Read-only drift report. Safe on every request (results are cached on the
    engine).
``sync_sqlite_schema(engine, backup=...)``
    Bring an embedded SQLite database up to the current model. Additive by
    default (``ALTER TABLE ... ADD COLUMN``); a change SQLite cannot express
    that way is applied with a verified transactional table rebuild.
``assert_compatible(engine)``
    Raise :class:`SchemaIncompatibleError` when the database cannot serve the
    current application. Used before a migration destination is activated.
``probe_essential_queries(engine)``
    Run the handful of representative reads the application depends on. This
    is what turns "86 rows were copied" into "the application can read them".
"""

from __future__ import annotations

import logging
import os
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import (
    JSON,
    Column,
    Index,
    MetaData,
    Table,
    Uuid,
    inspect,
    select,
    text,
)
from sqlalchemy.dialects.postgresql import ENUM as PG_ENUM
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import AsyncEngine

import app.models  # noqa: F401 - registers every table on Base.metadata
from app.db.base import Base

logger = logging.getLogger(__name__)

SQLITE = "sqlite"
POSTGRESQL = "postgresql"

#: Tables the application reads on its hot paths. A migration is not complete
#: until each of these can be queried *through the model*, which is why this
#: list is checked separately from the per-column drift report.
#: ``review_executions`` is first on purpose: it is the table whose stale
#: schema produced "Failed to load reviews".
ESSENTIAL_TABLES: tuple[str, ...] = (
    "review_executions",
    "reviews",
    "repositories",
    "users",
    "pull_requests",
    "review_jobs",
    "platform_settings",
    "api_keys",
    "local_review_snapshots",
)

#: Rows read per essential table. One row is enough to prove every column in
#: the model exists and decodes.
_PROBE_LIMIT = 1


class SchemaIncompatibleError(RuntimeError):
    """The database cannot serve the current application schema.

    The message is safe to show an operator: table and column names only,
    never row data, credentials or a connection string.
    """

    def __init__(self, message: str, *, report: SchemaReport | None = None) -> None:
        super().__init__(message)
        self.report = report


# ---------------------------------------------------------------------------
# Report
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class MissingColumn:
    table: str
    column: str
    type_name: str
    nullable: bool
    has_default: bool

    def describe(self) -> str:
        return f"{self.table}.{self.column} ({self.type_name})"


@dataclass(frozen=True)
class IncompatibleColumn:
    table: str
    column: str
    expected: str
    found: str

    def describe(self) -> str:
        return f"{self.table}.{self.column}: expected {self.expected}, found {self.found}"


@dataclass
class SchemaReport:
    """What the database has versus what the application needs."""

    backend: str = ""
    #: ``True`` only when nothing required is missing or incompatible.
    ok: bool = False
    missing_tables: list[str] = field(default_factory=list)
    missing_columns: list[MissingColumn] = field(default_factory=list)
    incompatible_columns: list[IncompatibleColumn] = field(default_factory=list)
    missing_indexes: list[str] = field(default_factory=list)
    missing_unique_constraints: list[str] = field(default_factory=list)
    #: Columns present in the database but not in the models. Harmless (the ORM
    #: ignores them); reported so an operator can see what a rollback would keep.
    extra_columns: list[str] = field(default_factory=list)
    #: Populated by ``sync_sqlite_schema``.
    added_columns: list[str] = field(default_factory=list)
    created_indexes: list[str] = field(default_factory=list)
    rebuilt_tables: list[str] = field(default_factory=list)
    #: Problems the automatic upgrade refuses to guess at.
    problems: list[str] = field(default_factory=list)
    #: Informational (backup locations, tolerated differences).
    notes: list[str] = field(default_factory=list)

    @property
    def drifted(self) -> bool:
        return bool(
            self.missing_tables
            or self.missing_columns
            or self.incompatible_columns
            or self.missing_indexes
            or self.missing_unique_constraints
        )

    @property
    def changed(self) -> bool:
        return bool(self.added_columns or self.created_indexes or self.rebuilt_tables)

    def to_payload(self) -> dict[str, Any]:
        return {
            "backend": self.backend,
            "ok": self.ok,
            "missing_tables": list(self.missing_tables),
            "missing_columns": [item.describe() for item in self.missing_columns],
            "incompatible_columns": [item.describe() for item in self.incompatible_columns],
            "missing_indexes": list(self.missing_indexes),
            "missing_unique_constraints": list(self.missing_unique_constraints),
            "extra_columns": list(self.extra_columns),
            "added_columns": list(self.added_columns),
            "created_indexes": list(self.created_indexes),
            "rebuilt_tables": list(self.rebuilt_tables),
            "problems": list(self.problems),
            "notes": list(self.notes),
        }

    def drift_detail(self, limit: int = 8) -> str:
        """The specific items that are wrong, truncated for a log line."""
        items: list[str] = []
        items.extend(f"missing table {name}" for name in self.missing_tables)
        items.extend(item.describe() for item in self.missing_columns)
        items.extend(item.describe() for item in self.incompatible_columns)
        items.extend(f"missing index {name}" for name in self.missing_indexes)
        items.extend(
            f"missing unique constraint {name}"
            for name in self.missing_unique_constraints
        )
        shown = items[:limit]
        if len(items) > limit:
            shown.append(f"…and {len(items) - limit} more")
        return ", ".join(shown)

    def summary(self) -> str:
        """One safe sentence for a log line, a probe response or the CLI."""
        if self.ok and not self.changed:
            return f"{self.backend or 'database'} schema matches the application."
        parts: list[str] = []
        if self.missing_tables:
            parts.append(f"{len(self.missing_tables)} missing table(s)")
        if self.missing_columns:
            parts.append(f"{len(self.missing_columns)} missing column(s)")
        if self.incompatible_columns:
            parts.append(f"{len(self.incompatible_columns)} incompatible column(s)")
        if self.missing_indexes:
            parts.append(f"{len(self.missing_indexes)} missing index(es)")
        if self.missing_unique_constraints:
            parts.append(
                f"{len(self.missing_unique_constraints)} missing unique constraint(s)"
            )
        if self.changed:
            parts.append(
                "upgraded: "
                + ", ".join(
                    filter(
                        None,
                        [
                            f"{len(self.added_columns)} column(s) added"
                            if self.added_columns
                            else "",
                            f"{len(self.created_indexes)} index(es) created"
                            if self.created_indexes
                            else "",
                            f"{len(self.rebuilt_tables)} table(s) rebuilt"
                            if self.rebuilt_tables
                            else "",
                        ],
                    )
                )
            )
        return "; ".join(parts) or "schema check complete."


# ---------------------------------------------------------------------------
# Portable DDL helpers (shared with app.storage.relational_migrate)
# ---------------------------------------------------------------------------
def portable_type(column_type: Any, dialect) -> Any:
    """A bind type the destination dialect can render.

    PostgreSQL-only column types (``JSONB``, native ``ENUM``) exist in the
    shared models, but the SQLite driver cannot bind them. The stored value is
    unchanged; only the bind processor differs (JSON text, declared enum
    labels).
    """
    if dialect.name == POSTGRESQL:
        return column_type
    if isinstance(column_type, JSONB):
        return JSON()
    if isinstance(column_type, PG_ENUM):
        from sqlalchemy import String

        return String(length=column_type.length or 64)
    if isinstance(column_type, PG_UUID):
        # Mapped explicitly instead of relying on the ``@compiles`` rule in
        # ``app.db.session``: schema comparison must not depend on which
        # module happened to be imported first.
        return Uuid(as_uuid=True)
    return column_type


def portable_table(model: Table, dialect) -> Table:
    """The model table with destination-safe column types.

    PostgreSQL-only types cannot even be *rendered* by the SQLite compiler
    (including inside a plain SELECT), so every destination-side statement
    reads through this view. Column names, primary keys and table name are
    identical.
    """
    if dialect.name == POSTGRESQL:
        return model
    return Table(
        model.name,
        MetaData(),
        *[
            Column(
                column.name,
                portable_type(column.type, dialect),
                primary_key=column.primary_key,
                nullable=column.nullable,
                default=column.default,
                server_default=column.server_default,
            )
            for column in model.columns
        ],
    )


# ---------------------------------------------------------------------------
# Type comparison
# ---------------------------------------------------------------------------
def _type_family(type_name: str) -> tuple[str, int | None]:
    """Reduce a rendered DDL type to ``(family, length)``.

    Families are what the two dialects actually differ on. Lengths matter for
    text columns on PostgreSQL (a ``VARCHAR(100)`` cannot hold a 200-char
    value) but are decorative on SQLite, which ignores them — the caller
    decides how strict to be.
    """
    rendered = " ".join(str(type_name).upper().split())
    base = rendered.split("(")[0].strip()
    length: int | None = None
    if "(" in rendered and ")" in rendered:
        raw = rendered.split("(", 1)[1].rsplit(")", 1)[0]
        digits = "".join(ch for ch in raw.split(",")[0] if ch.isdigit())
        if digits:
            length = int(digits)

    if base in {"UUID", "CHAR", "VARCHAR", "NCHAR", "NVARCHAR", "TEXT", "STRING", "CLOB"}:
        return ("text", length)
    if base in {"INTEGER", "INT", "BIGINT", "SMALLINT", "SERIAL", "BIGSERIAL"}:
        return ("integer", None)
    if base in {"BOOLEAN", "BOOL"}:
        return ("boolean", None)
    if base in {
        "DATETIME",
        "TIMESTAMP",
        "TIMESTAMP WITHOUT TIME ZONE",
        "TIMESTAMP WITH TIME ZONE",
        "DATE",
    }:
        return ("datetime", None)
    if base in {"JSON", "JSONB"}:
        return ("json", None)
    if base in {"NUMERIC", "DECIMAL", "REAL", "DOUBLE", "DOUBLE PRECISION", "FLOAT", "MONEY"}:
        return ("numeric", None)
    if base in {"BLOB", "BYTEA", "BINARY", "VARBINARY", "LARGEBINARY"}:
        return ("binary", None)
    return (base.lower(), length)


def _render_model_type(column: Column, dialect) -> str:
    """The DDL type this column should have on ``dialect``.

    ``portable_type`` is applied first so a PostgreSQL-only type (``JSONB``,
    native ``ENUM``) is compared against what the dialect is actually able to
    create. Relying on the ``@compiles`` registrations in ``app.db.session``
    would make this module's answer depend on import side effects.
    """
    try:
        return portable_type(column.type, dialect).compile(dialect=dialect)
    except Exception:  # pragma: no cover - a type the dialect cannot render
        return str(column.type)


def _render_reflected_type(column: dict[str, Any], dialect) -> str:
    found = column.get("type")
    try:
        return found.compile(dialect=dialect)
    except Exception:  # pragma: no cover - defensive
        return str(found)


def _column_is_compatible(
    model_column: Column, reflected: dict[str, Any], dialect
) -> tuple[bool, str, str]:
    """Return ``(compatible, expected, found)`` for one column."""
    expected_rendered = _render_model_type(model_column, dialect)
    found_rendered = _render_reflected_type(reflected, dialect)
    expected_family, expected_length = _type_family(expected_rendered)
    found_family, found_length = _type_family(found_rendered)

    if expected_family != found_family:
        # On SQLite a JSON column is stored as text; SQLAlchemy's JSON type
        # works over either declaration, so this pairing is not a mismatch.
        # PostgreSQL keeps them distinct: a JSON column declared TEXT there
        # would lose every JSON operator and comparator.
        sqlite_json_text = dialect.name == SQLITE and {expected_family, found_family} == {
            "json",
            "text",
        }
        if not sqlite_json_text:
            return (False, expected_rendered, found_rendered)

    # SQLite ignores declared lengths entirely; PostgreSQL enforces them, so a
    # destination narrower than the model would silently truncate-reject
    # application writes.
    if (
        dialect.name == POSTGRESQL
        and expected_family == "text"
        and expected_length is not None
        and found_length is not None
        and found_length < expected_length
    ):
        return (False, expected_rendered, found_rendered)
    return (True, expected_rendered, found_rendered)


# ---------------------------------------------------------------------------
# Inspection
# ---------------------------------------------------------------------------
def _tables_on(connection: Connection) -> set[str]:
    return set(inspect(connection).get_table_names())


def _columns_on(connection: Connection, table_name: str) -> list[dict[str, Any]]:
    return inspect(connection).get_columns(table_name)


def _indexes_on(connection: Connection, table_name: str) -> set[str]:
    try:
        return {index.get("name") for index in inspect(connection).get_indexes(table_name)}
    except Exception:  # pragma: no cover - a view or a dialect quirk
        return set()


def _unique_on(connection: Connection, table_name: str) -> set[tuple[str, ...]]:
    """Column groups the database already enforces as unique.

    SQLite reports a ``UNIQUE(...)`` table constraint and a ``CREATE UNIQUE
    INDEX`` differently, and both enforce the same rule, so the two reflectors
    are unioned. Otherwise a table rebuilt with unique indexes would be
    reported as missing every constraint it just recreated.
    """
    inspector = inspect(connection)
    found: set[tuple[str, ...]] = set()
    try:
        for item in inspector.get_unique_constraints(table_name):
            columns = tuple(item.get("column_names") or ())
            if columns:
                found.add(columns)
    except Exception:  # pragma: no cover - defensive
        pass
    try:
        for item in inspector.get_indexes(table_name):
            if not item.get("unique"):
                continue
            columns = tuple(item.get("column_names") or ())
            if columns:
                found.add(columns)
    except Exception:  # pragma: no cover - defensive
        pass
    return found


def _declared_indexes(table: Table) -> list[Index]:
    return list(table.indexes)


def _declared_unique_sets(table: Table) -> set[tuple[str, ...]]:
    from sqlalchemy import UniqueConstraint

    found: set[tuple[str, ...]] = set()
    for constraint in table.constraints:
        if isinstance(constraint, UniqueConstraint):
            found.add(tuple(column.name for column in constraint.columns))
    return found


def _inspect_sync(connection: Connection, report: SchemaReport) -> None:
    """Fill ``report`` from a live connection. Never writes."""
    dialect = connection.dialect
    report.backend = dialect.name
    existing = _tables_on(connection)

    for table in Base.metadata.sorted_tables:
        if table.name not in existing:
            report.missing_tables.append(table.name)
            continue

        reflected = {column["name"]: column for column in _columns_on(connection, table.name)}
        for model_column in table.columns:
            found = reflected.get(model_column.name)
            if found is None:
                report.missing_columns.append(
                    MissingColumn(
                        table=table.name,
                        column=model_column.name,
                        type_name=_render_model_type(model_column, dialect),
                        nullable=bool(model_column.nullable),
                        has_default=(
                            model_column.default is not None
                            or model_column.server_default is not None
                        ),
                    )
                )
                continue
            compatible, expected, actual = _column_is_compatible(model_column, found, dialect)
            if not compatible:
                report.incompatible_columns.append(
                    IncompatibleColumn(
                        table=table.name,
                        column=model_column.name,
                        expected=expected,
                        found=actual,
                    )
                )
        model_names = {column.name for column in table.columns}
        for name in sorted(set(reflected) - model_names):
            report.extra_columns.append(f"{table.name}.{name}")

        present_indexes = _indexes_on(connection, table.name)
        for index in _declared_indexes(table):
            if index.name and index.name not in present_indexes:
                report.missing_indexes.append(f"{table.name}.{index.name}")

        present_unique = _unique_on(connection, table.name)
        for columns in sorted(_declared_unique_sets(table)):
            if columns not in present_unique:
                report.missing_unique_constraints.append(
                    f"{table.name}({', '.join(columns)})"
                )

    report.ok = not (
        report.missing_tables
        or report.missing_columns
        or report.incompatible_columns
        or report.missing_indexes
        or report.missing_unique_constraints
    )


#: Cached report per engine, so a readiness probe is not a schema scan.
_REPORTS: dict[int, SchemaReport] = {}


def forget_report(engine: AsyncEngine | None = None) -> None:
    """Drop the cached report (after an upgrade, a migration or a dispose)."""
    if engine is None:
        _REPORTS.clear()
        return
    _REPORTS.pop(id(engine), None)
    _REPORTS.pop(id(getattr(engine, "sync_engine", engine)), None)


async def inspect_database(engine: AsyncEngine, *, refresh: bool = False) -> SchemaReport:
    """Read-only drift report for this engine (cached)."""
    key = id(getattr(engine, "sync_engine", engine))
    cached = _REPORTS.get(key)
    if cached is not None and not refresh:
        return cached
    report = SchemaReport()
    async with engine.connect() as connection:
        await connection.run_sync(_inspect_sync, report)
    _REPORTS[key] = report
    return report


# ---------------------------------------------------------------------------
# SQLite upgrade
# ---------------------------------------------------------------------------
def _quote(identifier: str) -> str:
    return '"' + identifier.replace('"', '""') + '"'


def _sqlite_add_column_sql(table: Table, missing: MissingColumn, dialect) -> str | None:
    """``ALTER TABLE ... ADD COLUMN`` for one missing column, or ``None``.

    SQLite can add a column in place when it is nullable, or when it is
    ``NOT NULL`` *and* carries a constant default the existing rows can take.
    Anything else needs a value that only an operator can choose, so the caller
    reports it instead of guessing.
    """
    column = table.c[missing.column]
    rendered = _render_model_type(column, dialect)
    statement = (
        f"ALTER TABLE {_quote(table.name)} "
        f"ADD COLUMN {_quote(column.name)} {rendered}"
    )
    if missing.nullable:
        return statement
    default_sql = _sqlite_default_sql(column, dialect)
    if default_sql is None:
        return None
    return f"{statement} NOT NULL DEFAULT {default_sql}"


#: Tokens that mean "an expression", not "this constant string".
_SQL_EXPRESSION_TOKENS = frozenset(
    {
        "CURRENT_TIMESTAMP",
        "CURRENT_DATE",
        "CURRENT_TIME",
        "LOCALTIME",
        "LOCALTIMESTAMP",
        "NOW",
        "TRUE",
        "FALSE",
        "NULL",
    }
)


def _default_literal(value: Any) -> str | None:
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, str):
        token = value.strip()
        if not token:
            return None
        # A function call or a keyword default is an expression; freezing it
        # into the schema would not mean what the model means.
        if "(" in token or ")" in token or token.upper() in _SQL_EXPRESSION_TOKENS:
            return None
        return "'" + token.replace("'", "''") + "'"
    return None


def _sqlite_default_sql(column: Column, dialect) -> str | None:
    """A constant SQL literal for ``column``'s default, or ``None``.

    Constants and the ``now()``/``CURRENT_TIMESTAMP`` family are accepted.
    Anything else is refused: SQLite would evaluate an expression once, at
    upgrade time, and bake that moment into the column definition.
    """
    server_default = getattr(column.server_default, "arg", None)
    literal = _default_literal(server_default)
    if literal is not None:
        return literal
    if _is_current_timestamp(server_default):
        return "CURRENT_TIMESTAMP"
    python_default = getattr(column.default, "arg", None)
    return _default_literal(python_default)


def _is_current_timestamp(expression: Any) -> bool:
    """Whether a server default is ``func.now()`` / ``CURRENT_TIMESTAMP``."""
    if expression is None:
        return False
    name = str(getattr(expression, "name", "") or "").lower()
    if name in {"now", "current_timestamp", "localtimestamp"}:
        return True
    rendered = str(expression).strip().upper()
    return rendered in {"NOW()", "CURRENT_TIMESTAMP"}


def sqlite_backup_of(engine: AsyncEngine, label: str, directory: str | None = None) -> str | None:
    """Consistent copy of the SQLite file before a structural change.

    Uses the sqlite3 online backup API so a live WAL is captured consistently.
    Returns the copy's path, or ``None`` when the database is in memory.
    """
    database = engine.url.database or ""
    if not database or database == ":memory:" or database.startswith("file::memory:"):
        return None
    import sqlite3
    from datetime import UTC, datetime

    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    prefix = os.path.join(directory, os.path.basename(database)) if directory else database
    target = f"{prefix}.{label}-{stamp}.bak"
    source = sqlite3.connect(f"file:{database}?mode=ro", uri=True, timeout=30)
    try:
        destination = sqlite3.connect(target)
        try:
            source.backup(destination)
        finally:
            destination.close()
    finally:
        source.close()
    try:
        os.chmod(target, 0o600)
    except OSError:  # pragma: no cover - Windows / network filesystems
        pass
    return target


def _rebuild_table_sync(connection: Connection, table: Table) -> None:
    """Recreate one table with the current model definition, preserving rows.

    SQLite cannot drop a constraint, widen a type or add a ``NOT NULL`` column
    in place. The documented, transactional procedure is used instead:

    ``CREATE TABLE <t>__revora_new`` → ``INSERT .. SELECT`` of the columns the
    two schemas share → ``DROP TABLE <t>`` → ``ALTER TABLE .. RENAME`` →
    recreate indexes.

    SQLite DDL is transactional, so a failure leaves the original table
    untouched. The caller has already taken a file backup.
    """
    dialect = connection.dialect
    temporary_name = f"{table.name}__revora_new"

    existing = {column["name"] for column in _columns_on(connection, table.name)}
    shared = [column.name for column in table.columns if column.name in existing]
    if not shared:
        raise SchemaIncompatibleError(
            f"{table.name} shares no columns with the current model; "
            "refusing to rebuild it automatically."
        )

    missing_required = [
        column.name
        for column in table.columns
        if column.name not in existing
        and not column.nullable
        and _sqlite_default_sql(column, dialect) is None
    ]
    if missing_required:
        raise SchemaIncompatibleError(
            f"{table.name} needs a rebuild, but it has no value for the new "
            f"required column(s) {', '.join(missing_required)}. Nothing was changed."
        )

    connection.exec_driver_sql(f"DROP TABLE IF EXISTS {_quote(temporary_name)}")
    fresh = portable_table(table, dialect)
    fresh.name = temporary_name
    fresh.create(connection)

    column_list = ", ".join(_quote(name) for name in shared)
    connection.exec_driver_sql(
        f"INSERT INTO {_quote(temporary_name)} ({column_list}) "
        f"SELECT {column_list} FROM {_quote(table.name)}"
    )
    connection.exec_driver_sql(f"DROP TABLE {_quote(table.name)}")
    connection.exec_driver_sql(
        f"ALTER TABLE {_quote(temporary_name)} RENAME TO {_quote(table.name)}"
    )

    # Recreate indexes and unique constraints under their real names: the
    # temporary table had none, and DROP TABLE removed the originals.
    for index in _declared_indexes(table):
        if not index.name:
            continue
        columns = ", ".join(_quote(column.name) for column in index.columns)
        unique = "UNIQUE " if index.unique else ""
        predicate_sql = index_predicate(index, dialect)
        predicate = f" WHERE {predicate_sql}" if predicate_sql else ""
        connection.exec_driver_sql(
            f"CREATE {unique}INDEX IF NOT EXISTS {_quote(index.name)} "
            f"ON {_quote(table.name)} ({columns}){predicate}"
        )
    for unique_columns in sorted(_declared_unique_sets(table)):
        name = f"uq_{table.name}_{'_'.join(unique_columns)}"
        columns = ", ".join(_quote(name_) for name_ in unique_columns)
        connection.exec_driver_sql(
            f"CREATE UNIQUE INDEX IF NOT EXISTS {_quote(name)} "
            f"ON {_quote(table.name)} ({columns})"
        )
    logger.info("Rebuilt %s with the current model definition", table.name)


def _create_index_sync(
    connection: Connection,
    table_name: str,
    name: str,
    columns: Sequence[str],
    *,
    unique: bool,
    created: list[str],
    problems: list[str],
    where: str | None = None,
) -> None:
    """``CREATE [UNIQUE] INDEX IF NOT EXISTS`` with safe failure reporting."""
    column_sql = ", ".join(_quote(column) for column in columns)
    keyword = "UNIQUE " if unique else ""
    predicate = f" WHERE {where}" if where else ""
    try:
        connection.exec_driver_sql(
            f"CREATE {keyword}INDEX IF NOT EXISTS {_quote(name)} "
            f"ON {_quote(table_name)} ({column_sql}){predicate}"
        )
    except Exception as exc:
        # A UNIQUE index cannot be created over rows that already violate it.
        # Report it; the operator decides, nothing is silently deleted.
        problems.append(f"Could not create index {name} on {table_name}: {exc}")
        return
    label = f"{table_name}.{name}"
    if label not in created:
        created.append(label)
    logger.info("Schema upgrade: created index %s on %s", name, table_name)


def index_predicate(index: Index, dialect) -> str | None:
    """The SQL ``WHERE`` clause of a partial index, for this dialect.

    A partial index is part of the model's contract (``uq_reviews_active_local_
    per_repository`` allows one *active* local review per repository and must not
    block history). Recreating an index without its predicate silently makes it
    stricter, so the predicate is carried through whenever an index is created
    or a table is rebuilt.
    """
    options = getattr(index, "dialect_options", {}) or {}
    for name in (dialect.name, "postgresql", "sqlite"):
        entry = options.get(name) or {}
        where = entry.get("where")
        if where is not None:
            try:
                return str(where.compile(dialect=dialect, compile_kwargs={"literal_binds": True}))
            except Exception:  # pragma: no cover - a non-compilable expression
                return str(where)
    return None


def _create_missing_constraints_sync(
    connection: Connection,
    wanted_indexes: Sequence[str],
    wanted_unique: Sequence[str],
    created: list[str],
    problems: list[str],
) -> None:
    """Create the indexes and unique constraints the models declare."""
    wanted_index_set = set(wanted_indexes)
    wanted_unique_set = set(wanted_unique)

    for table in Base.metadata.sorted_tables:
        present = _indexes_on(connection, table.name)
        for index in _declared_indexes(table):
            if not index.name or index.name in present:
                continue
            if f"{table.name}.{index.name}" not in wanted_index_set:
                continue
            _create_index_sync(
                connection,
                table.name,
                index.name,
                [column.name for column in index.columns],
                unique=bool(index.unique),
                created=created,
                problems=problems,
                where=index_predicate(index, connection.dialect),
            )

        for unique_columns in sorted(_declared_unique_sets(table)):
            label = f"{table.name}({', '.join(unique_columns)})"
            if label not in wanted_unique_set:
                continue
            name = f"uq_{table.name}_{'_'.join(unique_columns)}"
            _create_index_sync(
                connection,
                table.name,
                name,
                unique_columns,
                unique=True,
                created=created,
                problems=problems,
            )


async def _screen_sqlite(engine: AsyncEngine) -> SchemaReport:
    """Re-inspect after a schema write, keeping the upgrade bookkeeping."""
    return await inspect_database(engine, refresh=True)


async def sync_sqlite_schema(
    engine: AsyncEngine,
    *,
    backup: bool = True,
    backup_dir: str | None = None,
    allow_rebuild: bool = True,
) -> SchemaReport:
    """Bring an embedded SQLite database up to the current application schema.

    Each phase runs only when the freshly inspected report requires it, and the
    report is re-inspected between phases so a phase never works from stale
    information (a freshly created table also needs its indexes, for example):

    1. create missing tables, using the dialect-portable column types;
    2. add missing columns (``ALTER TABLE ... ADD COLUMN``);
    3. create missing indexes and unique constraints;
    4. rebuild a table whose declared types conflict with the model;
    5. re-inspect and fail closed if anything required is still missing.

    Nothing is dropped or rewritten, and no row value is ever changed: existing
    rows keep their primary keys, foreign keys, timestamps, JSON payloads,
    UUIDs and ciphertext. A column added here is ``NULL`` for pre-existing rows,
    which is the documented meaning of every nullable column this application
    has added (``review_executions.diff_text`` included).

    Steps 1-3 are additive and safe to run on every boot. Step 4 recreates a
    populated table, so it is refused unless ``allow_rebuild`` is set *and* a
    verified file backup could be taken first.
    """
    if engine.dialect.name != SQLITE:
        # PostgreSQL is owned by Alembic: inspect, never alter.
        return await inspect_database(engine, refresh=True)

    report = await inspect_database(engine, refresh=True)
    if report.ok:
        return report

    needs_rebuild = bool(report.incompatible_columns)
    if needs_rebuild:
        if not allow_rebuild:
            report.problems.append("A table rebuild is required but was not allowed.")
            return report
        if not backup:
            report.problems.append(
                "A table rebuild is required but backups are disabled; "
                "nothing was changed."
            )
            return report

    if backup:
        try:
            location = sqlite_backup_of(engine, "schema-upgrade", backup_dir)
            if location:
                report.notes.append(f"Backup written before the upgrade: {location}")
                logger.info("Schema upgrade backup: %s", location)
        except Exception as exc:  # pragma: no cover - defensive
            report.problems.append(f"Could not create a backup: {exc}")
            if needs_rebuild:
                return report

    added_columns: list[str] = []
    created_constraints: list[str] = []
    rebuilt_tables: list[str] = []
    problems: list[str] = list(report.problems)

    # 1. Missing tables.
    if report.missing_tables:
        missing_tables = list(report.missing_tables)

        def create_tables(sync_connection: Connection) -> None:
            dialect = sync_connection.dialect
            for name in missing_tables:
                table = Base.metadata.tables.get(name)
                if table is None:
                    continue
                try:
                    # Portable types first: a PostgreSQL-native column
                    # (UUID/JSONB/ENUM) would otherwise be created with an
                    # unrenderable or affinity-collapsed type, and the fresh
                    # table would immediately be reported as incompatible.
                    portable_table(table, dialect).create(
                        sync_connection, checkfirst=True
                    )
                except Exception:
                    table.create(sync_connection, checkfirst=True)
                logger.info("Schema upgrade: created missing table %s", name)

        async with engine.begin() as connection:
            await connection.run_sync(create_tables)
        report = await _screen_sqlite(engine)

    # 2. Missing columns.
    if report.missing_columns:
        missing_columns = list(report.missing_columns)
        deferred: list[str] = []

        def add_columns(sync_connection: Connection) -> None:
            dialect = sync_connection.dialect
            for missing in missing_columns:
                table = Base.metadata.tables.get(missing.table)
                if table is None:
                    continue
                statement = _sqlite_add_column_sql(table, missing, dialect)
                if statement is None:
                    deferred.append(missing.describe())
                    continue
                try:
                    sync_connection.exec_driver_sql(statement)
                except Exception as exc:
                    problems.append(f"Could not add {missing.describe()}: {exc}")
                    continue
                added_columns.append(missing.describe())
                logger.warning(
                    "Schema upgrade: added missing column %s (existing rows are NULL)",
                    missing.describe(),
                )

        async with engine.begin() as connection:
            await connection.run_sync(add_columns)
        if deferred:
            problems.append(
                "Columns that need a value cannot be added automatically: "
                + ", ".join(deferred)
            )
        report = await _screen_sqlite(engine)

    # 3. Missing indexes and unique constraints.
    if report.missing_indexes or report.missing_unique_constraints:
        wanted_indexes = list(report.missing_indexes)
        wanted_unique = list(report.missing_unique_constraints)

        def add_constraints(sync_connection: Connection) -> None:
            _create_missing_constraints_sync(
                sync_connection, wanted_indexes, wanted_unique, created_constraints, problems
            )

        async with engine.begin() as connection:
            await connection.run_sync(add_constraints)
        report = await _screen_sqlite(engine)

    # 4. Tables whose declared column types cannot express the model.
    if report.incompatible_columns:
        targets = sorted({item.table for item in report.incompatible_columns})

        def rebuild(sync_connection: Connection) -> None:
            for name in targets:
                table = Base.metadata.tables.get(name)
                if table is None:
                    continue
                try:
                    _rebuild_table_sync(sync_connection, table)
                except SchemaIncompatibleError as exc:
                    problems.append(str(exc))
                    continue
                except Exception as exc:
                    problems.append(f"Could not rebuild {name}: {exc}")
                    continue
                rebuilt_tables.append(name)

        async with engine.begin() as connection:
            await connection.run_sync(rebuild)
        report = await _screen_sqlite(engine)

    verified = report
    verified.added_columns = added_columns
    verified.created_indexes = created_constraints
    verified.rebuilt_tables = rebuilt_tables
    verified.problems.extend(problems)
    if not verified.ok and not verified.problems:
        verified.problems.append(
            "The schema still does not match the application after the upgrade: "
            + verified.summary()
        )
    return verified


# ---------------------------------------------------------------------------
# Contract enforcement
# ---------------------------------------------------------------------------
async def assert_compatible(
    engine: AsyncEngine,
    *,
    role: str = "database",
    allow_upgrade: bool = False,
) -> SchemaReport:
    """Fail closed when ``engine`` cannot serve the current application.

    ``allow_upgrade`` lets an embedded SQLite destination be brought up to date
    first (that is a legitimate, additive, backed-up upgrade); PostgreSQL is
    never altered here — a pending Alembic revision is reported, not applied.
    """
    report = await inspect_database(engine, refresh=True)
    if report.ok:
        return report

    if allow_upgrade and engine.dialect.name == SQLITE:
        report = await sync_sqlite_schema(engine)
        if report.ok:
            return report

    hint = (
        "Run 'alembic upgrade head'."
        if engine.dialect.name == POSTGRESQL
        else "Re-run the schema upgrade, or restore the backup taken before it."
    )
    raise SchemaIncompatibleError(
        f"The {role} schema does not match this Revora version. "
        f"Found: {report.drift_detail()}. {hint}",
        report=report,
    )


# ---------------------------------------------------------------------------
# Essential queries
# ---------------------------------------------------------------------------
@dataclass
class ProbeResult:
    ok: bool
    checked: list[str] = field(default_factory=list)
    failures: list[dict[str, str]] = field(default_factory=list)

    def to_payload(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "checked": list(self.checked),
            "failures": list(self.failures),
        }


async def probe_essential_queries(
    engine: AsyncEngine, tables: Sequence[str] = ESSENTIAL_TABLES
) -> ProbeResult:
    """Read one row from each essential table through the *model*.

    This is the assertion that a row count cannot make: every mapped column
    must exist and decode on the destination, which is exactly what
    ``no such column: review_executions.diff_text`` violated. Read-only and
    bounded (one row per table), so it is safe after a migration and in a
    readiness probe.
    """
    result = ProbeResult(ok=True)
    async with engine.connect() as connection:
        for name in tables:
            table = Base.metadata.tables.get(name)
            if table is None:
                continue
            try:
                portable = portable_table(table, connection.dialect)
                await connection.execute(select(*portable.c).limit(_PROBE_LIMIT))
            except Exception as exc:
                result.ok = False
                # Driver errors echo the whole statement back. Only the driver
                # message is kept, never SQL text or bound parameters.
                head = str(exc).split("[SQL:", 1)[0].strip()
                head = head.rsplit(")", 1)[-1].strip() if head.startswith("(") else head
                reason = (head or type(exc).__name__).replace("\n", " ")[:200]
                result.failures.append({"table": name, "error": reason})
                continue
            result.checked.append(name)
    return result


async def verify_application_readable(engine: AsyncEngine, role: str = "database") -> None:
    """Assert the schema *and* the representative reads both work."""
    await assert_compatible(engine, role=role)
    probe = await probe_essential_queries(engine)
    if probe.ok:
        return
    failing = ", ".join(item["table"] for item in probe.failures)
    detail = probe.failures[0]["error"] if probe.failures else ""
    raise SchemaIncompatibleError(
        f"The {role} has the expected tables but the application cannot read "
        f"{failing}. {detail}",
    )


# ---------------------------------------------------------------------------
# Alembic revision awareness (PostgreSQL)
# ---------------------------------------------------------------------------
def alembic_revision_info(connection: Connection) -> dict[str, Any]:
    """``current`` revision from ``alembic_version`` plus whether it is HEAD.

    Read-only and dialect-agnostic; PostgreSQL uses it to prove migrations are
    complete before the application serves traffic.
    """
    from alembic.script import ScriptDirectory

    info: dict[str, Any] = {"current": None, "head": None, "up_to_date": None}
    try:
        script = ScriptDirectory.from_config(_alembic_config())
        info["head"] = script.get_current_head()
    except Exception:  # pragma: no cover - a deployment without alembic files
        return info

    try:
        names = set(inspect(connection).get_table_names())
    except Exception:  # pragma: no cover - defensive
        names = set()
    if "alembic_version" not in names:
        info["up_to_date"] = False
        return info
    row = connection.execute(text("SELECT version_num FROM alembic_version")).first()
    info["current"] = row[0] if row else None
    info["up_to_date"] = bool(info["head"]) and info["current"] == info["head"]
    return info


def _alembic_config():
    from alembic.config import Config

    from app.core.config import BACKEND_ROOT

    config = Config(str(BACKEND_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_ROOT / "alembic"))
    return config


def apply_alembic_migrations(url: str | None = None) -> None:
    """Apply pending Alembic revisions (the explicit, CLI-driven path).

    Kept out of the request path on purpose: the deployment launchers already
    run ``alembic upgrade head`` behind an advisory lock, and two concurrent
    upgrade attempts are what that lock exists to prevent.

    Synchronous: Alembic's async runner calls ``asyncio.run`` itself. From an
    async caller use :func:`apply_alembic_migrations_async`.
    """
    from alembic import command
    from app.core.config import settings as app_settings

    target = (url or (getattr(app_settings, "DATABASE_URL", "") or "")).strip()
    if not target or target.startswith("sqlite"):
        # The historical revision chain is not batch-mode safe on SQLite, and
        # ``create_all`` + ``schema_sync`` own that schema. Running Alembic
        # here would half-migrate a working local installation.
        raise SchemaIncompatibleError(
            "alembic upgrade head targets PostgreSQL only; the embedded SQLite "
            "schema is upgraded by app.db.schema_sync instead."
        )

    config = _alembic_config()
    config.set_main_option("sqlalchemy.url", target)

    # ``alembic/env.py`` resolves the URL from the application settings so the
    # CLI and the running app can never disagree. Honour an explicitly supplied
    # URL by pinning it for the duration of the call.
    previous = getattr(app_settings, "DATABASE_URL", "")
    previous_env = os.environ.get("DATABASE_URL")
    app_settings.DATABASE_URL = target
    os.environ["DATABASE_URL"] = target
    try:
        command.upgrade(config, "head")
    finally:
        app_settings.DATABASE_URL = previous
        if previous_env is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = previous_env


async def apply_alembic_migrations_async(url: str | None = None) -> None:
    """Apply pending Alembic revisions from inside a running event loop."""
    import asyncio

    await asyncio.to_thread(apply_alembic_migrations, url)


async def postgres_revisions(engine: AsyncEngine) -> dict[str, Any]:
    async with engine.connect() as connection:
        return await connection.run_sync(alembic_revision_info)


__all__ = [
    "ESSENTIAL_TABLES",
    "IncompatibleColumn",
    "MissingColumn",
    "ProbeResult",
    "SchemaIncompatibleError",
    "SchemaReport",
    "apply_alembic_migrations",
    "apply_alembic_migrations_async",
    "assert_compatible",
    "forget_report",
    "inspect_database",
    "portable_table",
    "portable_type",
    "postgres_revisions",
    "probe_essential_queries",
    "sqlite_backup_of",
    "sync_sqlite_schema",
    "verify_application_readable",
]
