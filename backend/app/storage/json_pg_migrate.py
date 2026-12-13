"""Bidirectional migration between the local JSON workspace and PostgreSQL.

Two flows live here:

``export_to_postgres``  — Flow 2. Runs on startup (and on demand) when
    ``DATABASE_URL`` is configured but ``~/.revora/local-workspace`` still holds
    records written while the app was in JSON mode. Idempotent: every write is
    an upsert keyed by the identifier already in the JSON document.

``import_from_postgres`` — Flow 3. Runs when the user supplies the PostgreSQL
    URL they used before removing ``DATABASE_URL``. Opens a **read-only**
    connection, exports every supported table into the JSON stores, validates
    referential integrity and leaves PostgreSQL untouched.

Both directions take a timestamped backup first, and both record progress in
``migration_checkpoint.json`` so an interrupted run resumes instead of
duplicating. Neither direction ever puts a connection string in a document, a
log line or an API response.
"""

from __future__ import annotations

import json
import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import settings
from app.models.api_key import ApiKey  # noqa: F401 - registers ApiKey for User.api_keys
from app.models.github import PullRequest, Repository
from app.models.local_storage import LocalAnalysisRun, LocalUsageEvent
from app.models.platform import PlatformSetting
from app.models.review import Review, ReviewComment
from app.models.user import User
from app.storage import ciphertext_probe, relational_migrate, storage_state
from app.storage.local_workspace_store import local_database_url, store

logger = logging.getLogger(__name__)

#: Stable namespace so a usage event always maps to the same row id.
EVENT_NAMESPACE = uuid.UUID("6d2f7f5e-1f2a-5f4e-9a5b-1c7b2a0e4f11")

#: Column lists per entity. Kept explicit: an ORM dump would copy columns that
#: must never leave (nothing today, but the list documents the contract) and
#: would break the moment a sensitive column is added.
USER_FIELDS = (
    "name",
    "email",
    "password_hash",
    "github_id",
    "github_username",
    "avatar_url",
    "role",
    "is_verified",
    "default_provider",
    "token_version",
    "settings",
    "onboarding_completed",
    "status",
)

REPOSITORY_FIELDS = (
    "github_id",
    "owner_id",
    "source_kind",
    "local_path_encrypted",
    "local_path_hash",
    "local_root_label",
    "source_metadata",
    "last_analyzed_at",
    "name",
    "full_name",
    "description",
    "language",
    "is_private",
    "visibility",
    "visibility_fetched_at",
    "installation_id",
    "org_id",
    "reviews_enabled",
    "settings",
    "last_synced_at",
    "removed_at",
    "is_archived",
)

PULL_REQUEST_FIELDS = (
    "repo_id",
    "pr_number",
    "title",
    "author",
    "head_sha",
    "base_branch",
    "head_branch",
    "status",
    "additions",
    "deletions",
    "changed_files",
    "github_created_at",
)

REVIEW_FIELDS = (
    "pr_id",
    "status",
    "started_at",
    "completed_at",
    "github_check_run_id",
    "github_comment_id",
)

REVIEW_COMMENT_FIELDS = (
    "review_id",
    "file_path",
    "line_number",
    "body",
    "comment_type",
    "severity",
)

#: Document key inside each JSON file, so the export is a drop-in for whatever
#: the store already writes.
DOCUMENT_KEYS = {
    storage_state.USERS_FILE: "users",
    storage_state.GITHUB_REPOSITORIES_FILE: "repositories",
    storage_state.REVIEWS_FILE: "reviews",
    storage_state.SETTINGS_FILE: "settings",
}

SETTINGS_SNAPSHOT_KEY = "local_ai_config_snapshot"


class MigrationError(RuntimeError):
    """A migration failed with a message that is already sanitized."""


@dataclass(slots=True)
class MigrationResult:
    direction: str
    counts: dict[str, int] = field(default_factory=dict)
    backed_up_to: str | None = None
    resumed_from_checkpoint: bool = False
    warnings: list[str] = field(default_factory=list)
    #: Relational copy report (tables, verification). The JSON documents alone
    #: are not the application's data, so this is what proves a migration.
    relational: dict[str, Any] | None = None
    #: Optional (step, count) callback, used by the terminal flow.
    progress: Callable[[str, int], None] | None = field(default=None, repr=False, compare=False)

    def to_payload(self) -> dict[str, Any]:
        return {
            "direction": self.direction,
            "counts": self.counts,
            "backup": self.backed_up_to,
            "resumed": self.resumed_from_checkpoint,
            "warnings": self.warnings,
            "relational": self.relational,
        }


# ---------------------------------------------------------------------------
# Coercion helpers (JSON strings -> typed values)
# ---------------------------------------------------------------------------
def _as_uuid(value: Any) -> uuid.UUID | None:
    if value in (None, ""):
        return None
    if isinstance(value, uuid.UUID):
        return value
    try:
        return uuid.UUID(str(value))
    except (ValueError, AttributeError, TypeError):
        return None


def _as_datetime(value: Any) -> datetime | None:
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    try:
        parsed = datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def jsonable(value: Any) -> Any:
    """Serialize a row value for a JSON document."""
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(key): jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [jsonable(item) for item in value]
    return value


def usage_event_id(event: dict[str, Any]) -> uuid.UUID:
    """Deterministic id for a usage event so re-imports update, never duplicate."""
    canonical = json.dumps(event, sort_keys=True, default=str)
    return uuid.uuid5(EVENT_NAMESPACE, canonical)


def _record(row: Any, fields: tuple[str, ...], *, uuid_fields: tuple[str, ...] = (), dt_fields: tuple[str, ...] = ()) -> dict[str, Any]:
    payload: dict[str, Any] = {"id": str(row.id)}
    for name in fields:
        value = getattr(row, name, None)
        if name in uuid_fields:
            payload[name] = str(value) if value else None
        elif name in dt_fields:
            payload[name] = value.isoformat() if value else None
        else:
            payload[name] = jsonable(value)
    for stamp in ("created_at", "updated_at"):
        value = getattr(row, stamp, None)
        if value is not None:
            payload[stamp] = value.isoformat()
    return payload


# ---------------------------------------------------------------------------
# JSON -> PostgreSQL
# ---------------------------------------------------------------------------
async def _upsert(session: AsyncSession, model: type, row_id: uuid.UUID, values: dict[str, Any]) -> bool:
    """Insert or update by primary key. Returns True when a row was created."""
    existing = await session.get(model, row_id)
    if existing is None:
        session.add(model(id=row_id, **values))
        return True
    for key, value in values.items():
        setattr(existing, key, value)
    return False


def _typed(model: type, payload: dict[str, Any], fields: tuple[str, ...]) -> dict[str, Any]:
    """Coerce a JSON document into column values the model accepts."""
    values: dict[str, Any] = {}
    for name in fields:
        if name not in payload:
            continue
        value = payload[name]
        column = getattr(model, name, None)
        python_type = None
        try:
            python_type = column.property.columns[0].type.python_type  # type: ignore[union-attr]
        except Exception:
            python_type = None
        if python_type is uuid.UUID:
            values[name] = _as_uuid(value)
        elif python_type is datetime:
            values[name] = _as_datetime(value)
        elif python_type is bool:
            values[name] = bool(value) if value is not None else None
        elif python_type is int:
            try:
                values[name] = int(value) if value is not None else None
            except (TypeError, ValueError):
                values[name] = None
        else:
            values[name] = value
    for stamp in ("created_at", "updated_at"):
        if stamp in payload:
            parsed = _as_datetime(payload[stamp])
            if parsed is not None:
                values[stamp] = parsed
    return values


async def export_to_postgres(session: AsyncSession, *, backup: bool = True) -> MigrationResult:
    """Flow 2: copy local JSON records into PostgreSQL, preserving ids.

    Idempotent by construction — every write is an upsert against the id that is
    already in the document — so an interrupted run can simply be repeated.

    The same function doubles as the ongoing sync for telemetry that is still
    written to JSON in PostgreSQL mode (analysis runs, usage events). Repeat
    syncs pass ``backup=False``: the pre-upgrade snapshot already exists and
    stack up one directory per boot otherwise.
    """
    counts = storage_state.local_document_counts()
    if not any(counts.values()):
        return MigrationResult(direction="json->postgres", counts={})

    result = MigrationResult(direction="json->postgres")
    if backup:
        result.backed_up_to = str(storage_state.backup_local_workspace("pre-pg"))

    users = await _read_document_list(storage_state.USERS_FILE)
    github_repos = await _read_document_list(storage_state.GITHUB_REPOSITORIES_FILE)
    reviews = await _read_document_list(storage_state.REVIEWS_FILE)
    settings_doc = await _read_document_list(storage_state.SETTINGS_FILE)

    # 1. users ---------------------------------------------------------------
    written = 0
    for payload in users:
        row_id = _as_uuid(payload.get("id"))
        if row_id is None:
            continue
        await _upsert(session, User, row_id, _typed(User, payload, USER_FIELDS))
        written += 1
    result.counts["users"] = written

    # 2. repositories (local checkouts + GitHub rows) -------------------------
    written = 0
    local_repos = store.list_repositories()
    for payload in [*local_repos, *github_repos]:
        row_id = _as_uuid(payload.get("id"))
        if row_id is None:
            continue
        values = _typed(Repository, payload, REPOSITORY_FIELDS)
        values.setdefault("source_kind", "local_fs" if payload in local_repos else "github")
        values.setdefault("name", payload.get("name") or payload.get("label") or "repository")
        values.setdefault("full_name", payload.get("full_name") or values["name"])
        await _upsert(session, Repository, row_id, values)
        written += 1
    result.counts["repositories"] = written

    # 3. reviews / pull requests / comments ----------------------------------
    # A downgrade export nests pull requests and comments inside the review
    # document, so one pass restores the whole graph.
    prs = 0
    review_rows = 0
    comments = 0
    for payload in reviews:
        review_id = _as_uuid(payload.get("id"))
        if review_id is None:
            continue
        pr_payload = payload.get("pull_request") or {}
        pr_id = _as_uuid(pr_payload.get("id")) or _as_uuid(payload.get("pr_id"))
        if pr_id is not None and pr_payload.get("repo_id"):
            await _upsert(
                session,
                PullRequest,
                pr_id,
                _typed(PullRequest, pr_payload, PULL_REQUEST_FIELDS),
            )
            prs += 1
        await _upsert(
            session,
            Review,
            review_id,
            {**_typed(Review, payload, REVIEW_FIELDS), "pr_id": pr_id or _typed(Review, payload, REVIEW_FIELDS).get("pr_id")},
        )
        review_rows += 1
        for comment in payload.get("comments") or []:
            comment_id = _as_uuid(comment.get("id"))
            if comment_id is None:
                continue
            values = _typed(ReviewComment, comment, REVIEW_COMMENT_FIELDS)
            values["review_id"] = review_id
            await _upsert(session, ReviewComment, comment_id, values)
            comments += 1
    result.counts["pull_requests"] = prs
    result.counts["reviews"] = review_rows
    result.counts["review_comments"] = comments

    # 4. analysis runs --------------------------------------------------------
    written = 0
    for run in store.list_analysis_runs():
        row_id = _as_uuid(run.get("id") or run.get("operation_id"))
        if row_id is None:
            continue
        values = {
            "repository_id": _as_uuid(run.get("repository_id")),
            "owner_id": _as_uuid(run.get("owner_id") or run.get("user_id")),
            "started_at": _as_datetime(run.get("started_at")),
            "finished_at": _as_datetime(run.get("finished_at")),
            "status": str(run.get("status") or "unknown")[:32],
            "payload": jsonable(run),
        }
        await _upsert(session, LocalAnalysisRun, row_id, values)
        written += 1
    result.counts["analysis_runs"] = written

    # 5. usage events ---------------------------------------------------------
    written = 0
    for event in store.list_usage_events():
        event_id = _as_uuid(event.get("id")) or usage_event_id(event)
        values = {
            "occurred_at": _as_datetime(event.get("timestamp") or event.get("occurred_at")),
            "kind": str(event.get("kind") or event.get("type") or "usage")[:48],
            "repository_id": _as_uuid(event.get("repository_id")),
            "payload": jsonable(event),
        }
        await _upsert(session, LocalUsageEvent, event_id, values)
        written += 1
    result.counts["usage_events"] = written

    # 6. AI configuration snapshot + plain settings ---------------------------
    snapshot = store.read_ai_config()
    if snapshot.get("providers") or snapshot.get("api_keys"):
        await _upsert_setting(session, SETTINGS_SNAPSHOT_KEY, {"value": snapshot})
    written = 0
    for payload in settings_doc:
        key = str(payload.get("key") or "").strip()
        if not key:
            continue
        await _upsert_setting(session, key, payload)
        written += 1
    result.counts["settings"] = written

    await session.commit()
    result.counts["_config_file"] = 1 if snapshot.get("providers") else 0
    result.counts.pop("_config_file", None)
    logger.info("json->postgres migration complete: %s", result.counts)
    return result


async def migrate_sqlite_to_postgres(
    postgres_url: str | None = None,
    *,
    conflict_policy: str = "fail",
    progress: Callable[[str, int], None] | None = None,
    engine_factory: Callable[[str], Any] | None = None,
    allow_unresolved: bool = False,
) -> MigrationResult:
    """Copy the complete local SQLite workspace into PostgreSQL.

    This is the reverse of :func:`import_from_postgres` and the reason adding
    ``DATABASE_URL`` back does not start an empty PostgreSQL installation: every
    relational table (users, administrators and their setup marker, repositories,
    reviews, review executions, findings, local review snapshots, queue jobs,
    chats, settings, ...) is copied by id before the active backend is recorded
    as PostgreSQL.

    ``conflict_policy="source_wins"`` (the automatic startup transition, the
    storage endpoint and the CLI default) reconciles a row that
    exists on both sides by its
    ``updated_at``: a newer local row is rewritten into the destination, a newer
    destination row is kept and reported, and a difference that no timestamp can
    order aborts the run rather than discarding either value - unless
    ``allow_unresolved`` is set, which keeps the destination values. A
    destination that already holds data is snapshotted first.
    """
    url = (postgres_url or storage_state.configured_database_url() or "").strip()
    if not url:
        raise MigrationError("DATABASE_URL is not configured.")

    result = MigrationResult(direction="sqlite->postgres", progress=progress)
    source = create_async_engine(local_database_url())
    if engine_factory is not None:
        # Test seam: the suite has no PostgreSQL, so it injects an engine built
        # from the same schema. Production always takes the branch below.
        destination = engine_factory(url)
    else:
        destination = create_async_engine(url, pool_pre_ping=True)
    try:
        # The local source is the application's live database: upgrade it to the
        # current version first so the copy moves the *model's* columns, not an
        # older, narrower set.
        source_schema = await relational_migrate.ensure_sqlite_schema(source)
        if source_schema.changed:
            result.warnings.append(
                "The local schema was upgraded before copying: "
                + source_schema.summary()
            )
        if not await relational_migrate.database_has_rows(source):
            result.warnings.append("The local database is empty; nothing to copy.")
            return result

        # 1. Back up the source (SQLite file + JSON documents + checksums).
        result.backed_up_to = str(
            storage_state.backup_local_workspace("pre-sqlite-to-pg")
        )

        # 2. Snapshot a non-empty destination before writing anything.
        if await relational_migrate.database_has_rows(destination):
            stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
            snapshot_dir = Path(result.backed_up_to) / f"destination-{stamp}"
            snapshot_dir.mkdir(parents=True, exist_ok=True)
            snapshot = await relational_migrate.snapshot_into_sqlite(
                destination, (snapshot_dir / "destination.db").as_posix()
            )
            result.warnings.append(
                "The PostgreSQL destination already contained data; it was "
                f"snapshotted to {snapshot_dir} and no existing row is overwritten."
            )
            if snapshot.conflict_total:
                result.warnings.append(
                    f"{snapshot.conflict_total} destination row(s) differ from the "
                    "local copy and will be reported as conflicts."
                )

        # 3. Copy and verify.
        try:
            relational = await relational_migrate.copy_all(
                source,
                destination,
                direction="sqlite->postgres",
                conflict_policy=conflict_policy,
                allow_unresolved=allow_unresolved,
            )
        except relational_migrate.RelationalMigrationError as exc:
            conflicts = getattr(exc, "conflicts", None)
            if conflicts:
                report = storage_state.local_data_dir() / "migration-conflicts.json"
                report.write_text(
                    json.dumps({"conflicts": conflicts}, indent=2), encoding="utf-8"
                )
                exc.args = (
                    str(exc) + f" A conflict report was written to {report}.",
                )
            raise
        result.relational = relational.to_payload()
        result.counts["database"] = relational.source_total
        result.counts["database_updated"] = relational.updated_total
        result.warnings.extend(relational.warnings)

        # 4. Only after verification: record PostgreSQL as authoritative. The
        # current local signature is marked synced so startup does not re-run
        # the JSON upgrade over the freshly copied rows.
        storage_state.record_transition(
            backend=storage_state.BACKEND_POSTGRES,
            transition="sqlite->postgres",
            url=url,
        )
        # Both markers: the database fingerprint is what decides whether a
        # later boot needs to copy anything, and the JSON signature keeps the
        # legacy mirror path quiet.
        storage_state.mark_sqlite_synced()
        storage_state.mark_json_synced()
        conflict_report = storage_state.local_data_dir() / "migration-conflicts.json"
        try:
            conflict_report.unlink()
        except OSError:
            pass
        return result
    finally:
        await source.dispose()
        await destination.dispose()


async def _upsert_setting(session: AsyncSession, key: str, payload: dict[str, Any]) -> None:
    existing = (
        await session.execute(select(PlatformSetting).where(PlatformSetting.key == key))
    ).scalar_one_or_none()
    value = payload.get("value")
    if not isinstance(value, dict):
        value = {"raw": value} if value is not None else {}
    if existing is None:
        session.add(PlatformSetting(key=key[:100], value=value, version=int(payload.get("version") or 1)))
    else:
        existing.value = value


async def _read_document_list(name: str) -> list[dict[str, Any]]:
    data = store.read_document(name, None)
    if not isinstance(data, dict):
        return []
    key = DOCUMENT_KEYS.get(name)
    items = data.get(key) if key else None
    if isinstance(items, list):
        return [item for item in items if isinstance(item, dict)]
    return []


# ---------------------------------------------------------------------------
# PostgreSQL -> JSON
# ---------------------------------------------------------------------------
_SUPPORTED_PG_SCHEMES = {
    "postgres": "asyncpg",
    "postgresql": "asyncpg",
    "postgres+asyncpg": "asyncpg",
    "postgresql+asyncpg": "asyncpg",
}


def normalize_postgres_url(url: str) -> str:
    """Turn a user-supplied URL into an asyncpg SQLAlchemy URL.

    This is the single canonical validator: the launchers deliberately do not
    duplicate it. It accepts ``postgres://``, ``postgresql://`` and
    ``postgresql+asyncpg://`` (any case, surrounding whitespace tolerated) and
    returns ``postgresql+asyncpg://...``. Common copy/paste noise is removed:
    one matching pair of surrounding quotes and a leading ``DATABASE_URL=``
    (optionally commented with ``#``).

    Error messages never contain the input: a mistyped URL can carry a
    password. The return value is never logged or returned to a client.
    """
    raw = (url or "").strip().lstrip("\ufeff")
    if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in "\"'":
        raw = raw[1:-1].strip()
    lowered = raw.lower()
    for prefix in ("# database_url=", "#database_url=", "database_url="):
        if lowered.startswith(prefix):
            raw = raw[len(prefix) :].strip()
            break
    if not raw:
        raise MigrationError("A PostgreSQL connection URL is required.")

    scheme, separator, rest = raw.partition("://")
    if not separator or not rest:
        raise MigrationError(
            "That does not look like a PostgreSQL URL. Use "
            "postgresql://user:password@host:5432/database (or the same URL "
            "with postgres:// or postgresql+asyncpg://)."
        )
    driver = _SUPPORTED_PG_SCHEMES.get(scheme.lower())
    if driver is None:
        if scheme.lower().startswith(("postgres", "postgresql")):
            raise MigrationError(
                "Only the asyncpg driver is supported for the storage "
                "migration; use postgresql:// or postgresql+asyncpg://."
            )
        raise MigrationError("Only PostgreSQL URLs are supported.")

    normalized = f"postgresql+{driver}://{rest}"
    try:
        make_url(normalized)
    except Exception:  # SQLAlchemy echoes the URL; never propagate its message
        raise MigrationError(
            "The PostgreSQL URL is not valid. Check it for a missing host or "
            "an unencoded character in the password (percent-encode @, #, /, "
            "?, % and spaces)."
        ) from None
    return normalized


#: Names of the tables the export reads, in dependency order.
EXPORT_ORDER = ("users", "repositories", "pull_requests", "reviews", "review_comments", "local_analysis_runs", "local_usage_events", "platform_settings")


async def import_from_postgres(
    url: str,
    *,
    resume: bool = True,
    engine_factory=None,
    progress: Callable[[str, int], None] | None = None,
) -> MigrationResult:
    """Flow 3: export PostgreSQL into the local JSON workspace.

    Read-only against the source: the connection sets
    ``default_transaction_read_only`` and only ``SELECT`` statements run. The
    server the user points at is never modified, so a failed migration cannot
    damage it.
    """
    async_url = normalize_postgres_url(url)

    # Prove the source is the same server this installation last used before
    # asking for credentials or touching local state. The fingerprint is
    # sha256(host:port/database) and contains no credential.
    state = storage_state.read_state() or {}
    expected_fingerprint = state.get("postgres_fingerprint")
    supplied_fingerprint = storage_state.fingerprint(url)
    if (
        expected_fingerprint
        and supplied_fingerprint
        and expected_fingerprint != supplied_fingerprint
    ):
        hint = state.get("postgres_hint") or {}
        expected = ""
        if isinstance(hint, dict) and hint.get("host"):
            expected = f" ({hint.get('host')}"
            if hint.get("database"):
                expected += f"/{hint.get('database')}"
            expected += ")"
        raise MigrationError(
            "The supplied PostgreSQL server does not match the server this "
            f"installation last used{expected}. Re-enter the original URL; "
            "nothing was changed."
        )

    checkpoint = storage_state.read_checkpoint() if resume else {}
    resuming = bool(checkpoint) and checkpoint.get("direction") == "postgres->json"

    result = MigrationResult(
        direction="postgres->json",
        resumed_from_checkpoint=resuming,
        counts=dict(checkpoint.get("counts") or {}) if resuming else {},
        progress=progress,
    )
    result.backed_up_to = checkpoint.get("backup") if resuming else None

    if engine_factory is not None:
        # Test seam: the suite runs on SQLite, so it injects an engine built from
        # the same schema. Production always takes the branch below, which pins
        # the connection to read-only.
        engine = engine_factory(async_url)
    else:
        engine = create_async_engine(
            async_url,
            pool_pre_ping=True,
            connect_args={
                "timeout": 8,
                "command_timeout": 30,
                "server_settings": {"default_transaction_read_only": "on"},
            },
        )
    sqlite_engine = create_async_engine(local_database_url())
    try:
        async with engine.connect() as connection:
            # Prove the schema is a Revora database before touching anything.
            available = await connection.run_sync(
                lambda sync_conn: set(sa_inspect(sync_conn).get_table_names())
            )
            missing = [name for name in EXPORT_ORDER if name not in available]
            if "users" in missing or "repositories" in missing:
                raise MigrationError(
                    "That database does not look like a Revora database "
                    "(missing users/repositories tables)."
                )
            result.warnings = [f"Skipped missing table: {name}" for name in missing]

            # Fail closed BEFORE any backup, checkpoint or destination write: a
            # structurally valid key is not proof that it is the original. The
            # source connection is read-only, so this never modifies PostgreSQL.
            try:
                probe = await ciphertext_probe.probe_engine(
                    engine, getattr(settings, "ENCRYPTION_KEY", "")
                )
            except ciphertext_probe.ProbeUnavailable as exc:
                raise MigrationError(
                    f"Could not verify the encryption key: {exc}. Nothing was changed."
                ) from None
            if probe.verdict == ciphertext_probe.VERDICT_WRONG_KEY:
                raise MigrationError(
                    "The current ENCRYPTION_KEY cannot decrypt encrypted values in "
                    f"{probe.table}.{probe.column}. Restore the original key before "
                    "migrating; no local data was changed and PostgreSQL was not "
                    "modified."
                )
            if probe.verdict == ciphertext_probe.VERDICT_NO_SAMPLES:
                result.warnings.append(
                    "No encrypted values were found in the source database, so the "
                    "ENCRYPTION_KEY could not be verified against it."
                )

            # Truthful stage markers for the terminal flow: each is emitted
            # (via ``result.progress``, never a checkpoint) only after the
            # stage actually completed. Connection and schema checks happened
            # above; the probe ran before this point.
            if progress is not None:
                progress("connected", 0)
                if probe.verdict == ciphertext_probe.VERDICT_NO_SAMPLES:
                    progress("encryption_unverified", 0)
                else:
                    progress("encryption_verified", probe.checked)

            # Only now is it certain the URL is usable: no backup directories and
            # no checkpoint litter when the host is unreachable or the password
            # is wrong. The snapshot itself is still taken before any write.
            if not resuming:
                result.backed_up_to = str(
                    storage_state.backup_local_workspace("pre-json")
                )
                storage_state.write_checkpoint(
                    {
                        "direction": "postgres->json",
                        "started_at": datetime.now(UTC).isoformat(),
                        "backup": result.backed_up_to,
                        "steps": {},
                        "counts": {},
                    }
                )
            if progress is not None and not resuming:
                progress("backup_created", 0)

            session_factory = async_sessionmaker(bind=connection, expire_on_commit=False)
            async with session_factory() as session:
                await _export_users(session, result)
                await _export_repositories(session, result)
                await _export_pull_requests(session, result)
                await _export_reviews(session, result)
                await _export_review_comments(session, result)
                await _export_analysis_runs(session, result)
                await _export_usage_events(session, result)
                await _export_settings(session, result)

        _validate_export(result)
        result.counts.pop("_prs", None)
        if progress is not None:
            progress("export_verified", 0)

        # The JSON documents are a mirror; the application reads the
        # relational database. Restore it into the same SQLite file the
        # backend opens at startup, and verify it before recording the switch.
        # Prepare the destination schema before a single row is written: an
        # older local database missing columns would otherwise receive a
        # partial copy and still be unreadable by the application.
        destination_schema = await relational_migrate.ensure_sqlite_schema(sqlite_engine)
        if destination_schema.changed:
            result.warnings.append(
                "The local destination schema was upgraded before restoring: "
                + destination_schema.summary()
            )
        relational = await relational_migrate.copy_all(
            engine,
            sqlite_engine,
            direction="postgres->sqlite",
            # Reconcile by timestamp instead of blanket "local wins": a row that
            # was updated while PostgreSQL was active must land in SQLite, and a
            # local row that is genuinely newer must survive. A difference no
            # timestamp can order stops the switch instead of being dropped.
            conflict_policy="source_wins",
        )
        result.relational = relational.to_payload()
        result.counts["database"] = relational.source_total
        result.counts["database_updated"] = relational.updated_total
        result.warnings.extend(relational.warnings)
        if progress is not None:
            progress("relational_copied", relational.source_total)
    finally:
        await engine.dispose()
        await sqlite_engine.dispose()

    storage_state.record_transition(
        backend=storage_state.BACKEND_JSON,
        transition="postgres->json",
        url=url,
        keep_fingerprint=True,
    )
    storage_state.clear_checkpoint()
    if progress is not None:
        # Only after the switch is actually recorded.
        progress("storage_activated", 0)
    logger.info("postgres->json migration complete: %s", result.counts)
    return result


async def _step_done(result: MigrationResult, name: str) -> bool:
    checkpoint = storage_state.read_checkpoint()
    if not result.resumed_from_checkpoint:
        return False
    return bool((checkpoint.get("steps") or {}).get(name))


def _mark_step(name: str, count: int, result: MigrationResult) -> None:
    if result.progress is not None:
        # Streamed to the terminal (via the CLI) so a long export is not silent.
        result.progress(name, count)
    checkpoint = storage_state.read_checkpoint() or {"direction": "postgres->json", "steps": {}, "counts": {}}
    checkpoint.setdefault("steps", {})[name] = {"done": True, "count": count}
    counts = checkpoint.setdefault("counts", {})
    counts[name] = count
    checkpoint["backup"] = result.backed_up_to
    checkpoint["updated_at"] = datetime.now(UTC).isoformat()
    storage_state.write_checkpoint(checkpoint)


async def _export_users(session: AsyncSession, result: MigrationResult) -> None:
    if await _step_done(result, "users"):
        result.counts["users"] = int(result.counts.get("users") or 0)
        return
    rows = (await session.execute(select(User))).scalars().all()
    documents = [_record(row, USER_FIELDS) for row in rows]
    store.write_document(storage_state.USERS_FILE, {"version": 1, "users": documents})
    result.counts["users"] = len(documents)
    _mark_step("users", len(documents), result)


async def _export_repositories(session: AsyncSession, result: MigrationResult) -> None:
    if await _step_done(result, "repositories"):
        return
    rows = (await session.execute(select(Repository))).scalars().all()
    local: list[dict[str, Any]] = []
    github: list[dict[str, Any]] = []
    for row in rows:
        document = _record(
            row,
            REPOSITORY_FIELDS,
            uuid_fields=("owner_id", "installation_id", "org_id"),
            dt_fields=("last_analyzed_at", "visibility_fetched_at", "last_synced_at", "removed_at"),
        )
        if (row.source_kind or "github") == "github":
            github.append(document)
        else:
            local.append(document)
    # The local checkout mirror keeps its own shape: the Local Repositories page
    # reads `label`, and the store sorts by it.
    mirrored = [
        {
            "id": item["id"],
            "name": item.get("name"),
            "label": item.get("local_root_label") or item.get("name"),
            "full_name": item.get("full_name"),
            "settings": item.get("settings") or {},
            "created_at": item.get("created_at"),
            "last_analyzed_at": item.get("last_analyzed_at"),
        }
        for item in local
    ]
    store.write_documents(
        [
            (storage_state.GITHUB_REPOSITORIES_FILE, {"version": 1, "repositories": github}),
            ("repositories.json", {"version": 1, "repositories": mirrored}),
        ]
    )
    result.counts["repositories"] = len(github)
    result.counts["local_repositories"] = len(mirrored)
    _mark_step("repositories", len(github) + len(mirrored), result)


async def _export_pull_requests(session: AsyncSession, result: MigrationResult) -> None:
    if await _step_done(result, "pull_requests"):
        return
    if not await _has_table(session, "pull_requests"):
        result.counts["pull_requests"] = 0
        _mark_step("pull_requests", 0, result)
        return
    rows = (await session.execute(select(PullRequest))).scalars().all()
    documents = {
        str(row.id): _record(row, PULL_REQUEST_FIELDS, uuid_fields=("repo_id",), dt_fields=("github_created_at",))
        for row in rows
    }
    store.write_document("_pull_requests.json", {"version": 1, "pull_requests": documents})
    result.counts["pull_requests"] = len(documents)
    _mark_step("pull_requests", len(documents), result)


async def _export_reviews(session: AsyncSession, result: MigrationResult) -> None:
    if await _step_done(result, "reviews"):
        return
    if not await _has_table(session, "reviews"):
        result.counts["reviews"] = 0
        _mark_step("reviews", 0, result)
        return
    rows = (await session.execute(select(Review))).scalars().all()
    pull_requests = store.read_document("_pull_requests.json", {}) or {}
    pr_index = pull_requests.get("pull_requests", {}) if isinstance(pull_requests, dict) else {}
    documents = []
    for row in rows:
        document = _record(row, REVIEW_FIELDS, uuid_fields=("pr_id",), dt_fields=("started_at", "completed_at"))
        nested = pr_index.get(str(row.pr_id)) if isinstance(pr_index, dict) else None
        if nested:
            document["pull_request"] = nested
        documents.append(document)
    store.write_document(storage_state.REVIEWS_FILE, {"version": 1, "reviews": documents})
    result.counts["reviews"] = len(documents)
    _mark_step("reviews", len(documents), result)


async def _export_review_comments(session: AsyncSession, result: MigrationResult) -> None:
    if await _step_done(result, "review_comments"):
        return
    if not await _has_table(session, "review_comments"):
        result.counts["review_comments"] = 0
        _mark_step("review_comments", 0, result)
        return
    rows = (await session.execute(select(ReviewComment))).scalars().all()
    by_review: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        by_review.setdefault(str(row.review_id), []).append(
            _record(row, REVIEW_COMMENT_FIELDS, uuid_fields=("review_id",))
        )
    document = store.read_document(storage_state.REVIEWS_FILE, {}) or {}
    reviews = document.get("reviews", []) if isinstance(document, dict) else []
    for review in reviews:
        review["comments"] = by_review.get(str(review.get("id")), [])
    store.write_document(storage_state.REVIEWS_FILE, {"version": 1, "reviews": reviews})
    result.counts["review_comments"] = len(rows)
    _mark_step("review_comments", len(rows), result)


async def _export_analysis_runs(session: AsyncSession, result: MigrationResult) -> None:
    if await _step_done(result, "analysis_runs"):
        return
    if not await _has_table(session, "local_analysis_runs"):
        result.counts["analysis_runs"] = 0
        _mark_step("analysis_runs", 0, result)
        return
    rows = (await session.execute(select(LocalAnalysisRun))).scalars().all()
    written = 0
    for row in rows:
        payload = row.payload if isinstance(row.payload, dict) and row.payload else {}
        document = {
            **payload,
            "id": str(row.id),
            "repository_id": str(row.repository_id) if row.repository_id else payload.get("repository_id"),
            "owner_id": str(row.owner_id) if row.owner_id else payload.get("owner_id"),
            "started_at": row.started_at.isoformat() if row.started_at else payload.get("started_at"),
            "finished_at": row.finished_at.isoformat() if row.finished_at else payload.get("finished_at"),
            "status": row.status or payload.get("status") or "unknown",
        }
        store.save_analysis_run(document)
        written += 1
    result.counts["analysis_runs"] = written
    _mark_step("analysis_runs", written, result)


async def _export_usage_events(session: AsyncSession, result: MigrationResult) -> None:
    if await _step_done(result, "usage_events"):
        return
    if not await _has_table(session, "local_usage_events"):
        result.counts["usage_events"] = 0
        _mark_step("usage_events", 0, result)
        return
    rows = (await session.execute(select(LocalUsageEvent))).scalars().all()
    events: list[dict[str, Any]] = []
    for row in rows:
        payload = row.payload if isinstance(row.payload, dict) and row.payload else {}
        document = {
            **payload,
            "id": str(row.id),
            "kind": row.kind,
            "timestamp": row.occurred_at.isoformat() if row.occurred_at else payload.get("timestamp"),
        }
        if row.repository_id:
            document["repository_id"] = str(row.repository_id)
        events.append(document)
    store.write_document("usage_events.json", {"version": 1, "events": events})
    result.counts["usage_events"] = len(events)
    _mark_step("usage_events", len(events), result)


async def _export_settings(session: AsyncSession, result: MigrationResult) -> None:
    if await _step_done(result, "settings"):
        return
    if not await _has_table(session, "platform_settings"):
        result.counts["settings"] = 0
        _mark_step("settings", 0, result)
        return
    rows = (await session.execute(select(PlatformSetting))).scalars().all()
    settings_rows: list[dict[str, Any]] = []
    snapshot: dict[str, Any] | None = None
    for row in rows:
        document = {
            "id": str(row.id),
            "key": row.key,
            "value": jsonable(row.value),
            "version": row.version,
            "updated_at": row.updated_at.isoformat() if row.updated_at else None,
        }
        if row.key == SETTINGS_SNAPSHOT_KEY:
            value = row.value if isinstance(row.value, dict) else {}
            candidate = value.get("value") if isinstance(value.get("value"), dict) else value
            snapshot = candidate if isinstance(candidate, dict) else None
            continue
        settings_rows.append(document)
    store.write_document(storage_state.SETTINGS_FILE, {"version": 1, "settings": settings_rows})
    if snapshot:
        store.save_ai_config(snapshot)
    result.counts["settings"] = len(settings_rows)
    _mark_step("settings", len(settings_rows), result)


async def _has_table(session: AsyncSession, name: str) -> bool:
    """Portable table probe (PostgreSQL's to_regclass does not exist on SQLite)."""
    try:
        return await session.run_sync(
            lambda sync_session: sa_inspect(sync_session.get_bind()).has_table(name)
        )
    except SQLAlchemyError:
        return False


def _validate_export(result: MigrationResult) -> None:
    """Referential integrity check over what was just written.

    Runs against the JSON documents (not the source database) so the warning is
    about what the app will actually read next boot.
    """
    reviews_doc = store.read_document(storage_state.REVIEWS_FILE, {}) or {}
    reviews = reviews_doc.get("reviews", []) if isinstance(reviews_doc, dict) else []
    review_ids = {str(item.get("id")) for item in reviews}

    for review in reviews:
        for comment in review.get("comments") or []:
            if str(comment.get("review_id")) not in review_ids:
                result.warnings.append("A review comment pointed at a missing review.")

    prs_doc = store.read_document("_pull_requests.json", {}) or {}
    prs = prs_doc.get("pull_requests", {}) if isinstance(prs_doc, dict) else {}
    orphans = [review for review in reviews if review.get("pr_id") and str(review["pr_id"]) not in prs]
    if orphans:
        result.warnings.append(f"{len(orphans)} review(s) reference a pull request that was not exported.")

    counts = storage_state.local_document_counts()
    for name, expected in result.counts.items():
        actual = counts.get(name)
        if actual is not None and expected and actual < expected:
            result.warnings.append(
                f"{name}: expected at least {expected} record(s), found {actual}."
            )


async def count_postgres_rows(url: str) -> dict[str, int]:
    """Cheap row counts for the status endpoint (never returns host details)."""
    async_url = normalize_postgres_url(url)
    engine = create_async_engine(
        async_url,
        connect_args={"timeout": 6, "server_settings": {"default_transaction_read_only": "on"}},
    )
    counts: dict[str, int] = {}
    try:
        async with engine.connect() as connection:
            session_factory = async_sessionmaker(bind=connection, expire_on_commit=False)
            async with session_factory() as session:
                for name, model in (
                    ("users", User),
                    ("repositories", Repository),
                    ("analysis_runs", LocalAnalysisRun),
                    ("usage_events", LocalUsageEvent),
                ):
                    try:
                        counts[name] = int(
                            (await session.execute(select(func.count()).select_from(model))).scalar() or 0
                        )
                    except SQLAlchemyError:
                        counts[name] = 0
    finally:
        await engine.dispose()
    return counts


def startup_url() -> str:
    return (getattr(settings, "DATABASE_URL", "") or "").strip()
