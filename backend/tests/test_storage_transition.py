"""Storage transition: Local JSON <-> PostgreSQL, both directions.

These tests cover the four flows from the spec:

1. a fresh clone with no ``DATABASE_URL`` runs on JSON storage;
2. configuring a database afterwards upgrades the JSON records into it;
3. removing ``DATABASE_URL`` after using PostgreSQL blocks the app instead of
   booting onto empty JSON;
4. supplying the previous URL exports everything back, resumably, without ever
   touching the source database and without leaking a credential.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.config import settings
from app.db.base import Base
from app.models.api_key import ApiKey
from app.models.github import PullRequest, Repository
from app.models.local_storage import LocalAnalysisRun, LocalUsageEvent
from app.models.platform import PlatformSetting
from app.models.review import Review, ReviewComment
from app.models.user import User
from app.storage import coordinator, json_pg_migrate, storage_state
from app.storage.local_workspace_store import store

pytestmark = pytest.mark.anyio


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
def _now() -> datetime:
    return datetime.now(UTC).replace(microsecond=0)


def _seed_local_workspace() -> dict[str, str]:
    """Two checkouts, a config snapshot, a run and three usage events."""
    repo_a = str(uuid.uuid4())
    repo_b = str(uuid.uuid4())
    store.save_repository(
        {
            "id": repo_a,
            "name": "alpha",
            "label": "alpha",
            "full_name": "local/alpha",
            "settings": {"assigned_provider": "kllm", "assigned_model": "qwen3"},
            "created_at": _now().isoformat(),
            "last_analyzed_at": None,
        }
    )
    store.save_repository(
        {
            "id": repo_b,
            "name": "beta",
            "label": "beta",
            "full_name": "local/beta",
            "settings": {"assigned_provider": "openai", "fallback_enabled": True},
            "created_at": _now().isoformat(),
            "last_analyzed_at": None,
        }
    )
    store.save_ai_config(
        {"providers": [{"name": "kllm", "enabled": True}], "api_keys": [], "repository_count": 2}
    )
    run_id = str(uuid.uuid4())
    store.save_analysis_run(
        {
            "id": run_id,
            "repository_id": repo_a,
            "started_at": _now().isoformat(),
            "finished_at": _now().isoformat(),
            "status": "completed",
            "findings": [{"rule": "SEC01", "severity": "high"}],
        }
    )
    for index in range(3):
        store.record_usage_event(
            {
                "timestamp": (_now() - timedelta(minutes=index)).isoformat(),
                "provider": "kllm",
                "model": "qwen3",
                "input_tokens": 100 + index,
                "output_tokens": 50,
                "repository_id": repo_a,
            }
        )
    return {"repo_a": repo_a, "repo_b": repo_b, "run_id": run_id}


async def _source_engine(tmp_path, *, encryption_key: str | None = None):
    """A populated Revora schema standing in for the user's PostgreSQL."""
    engine = create_async_engine(f"sqlite+aiosqlite:///{(tmp_path / 'source.db').as_posix()}")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)

    factory = async_sessionmaker(engine, expire_on_commit=False)
    user_id = uuid.uuid4()
    repo_id = uuid.uuid4()
    pr_id = uuid.uuid4()
    review_id = uuid.uuid4()
    run_id = uuid.uuid4()
    async with factory() as session:
        session.add(
            User(
                id=user_id,
                name="Ada",
                email="ada@example.com",
                github_id=4242,
                github_username="ada",
            )
        )
        session.add(
            Repository(
                id=repo_id,
                owner_id=user_id,
                source_kind="github",
                name="revora",
                full_name="ada/revora",
            )
        )
        session.add(
            PullRequest(
                id=pr_id,
                repo_id=repo_id,
                pr_number=7,
                title="Fix the thing",
                author="ada",
                head_sha="a" * 40,
                base_branch="main",
                head_branch="fix",
            )
        )
        session.add(Review(id=review_id, pr_id=pr_id, status="completed"))
        session.add(
            ReviewComment(
                id=uuid.uuid4(),
                review_id=review_id,
                file_path="app/x.py",
                line_number=12,
                body="Consider a guard",
                comment_type="bug",
                severity="high",
            )
        )
        session.add(
            LocalAnalysisRun(
                id=run_id,
                repository_id=repo_id,
                owner_id=user_id,
                started_at=_now(),
                status="completed",
                payload={"id": str(run_id), "findings": [{"rule": "BUG01"}]},
            )
        )
        session.add(
            LocalUsageEvent(
                id=uuid.uuid4(),
                occurred_at=_now(),
                kind="usage",
                repository_id=repo_id,
                payload={"provider": "kllm", "input_tokens": 10, "output_tokens": 5},
            )
        )
        session.add(PlatformSetting(key="chat_modes", value={"modes": ["kllm"]}))
        if encryption_key:
            session.add(
                ApiKey(
                    user_id=user_id,
                    provider="openai",
                    encrypted_key=Fernet(encryption_key.encode())
                    .encrypt(b"sk-source-value")
                    .decode(),
                    label="source credential",
                )
            )
        await session.commit()
    return engine, {"user_id": user_id, "repo_id": repo_id, "pr_id": pr_id, "review_id": review_id, "run_id": run_id}


# ---------------------------------------------------------------------------
# Flow 1 — fresh clone, no DATABASE_URL
# ---------------------------------------------------------------------------
def test_fresh_clone_boots_on_json(monkeypatch):
    monkeypatch.setattr(storage_state.settings, "DATABASE_URL", "", raising=False)
    storage_state.clear_checkpoint()

    mode = storage_state.detect_mode()
    assert mode.mode == storage_state.MODE_JSON
    assert mode.active_backend == storage_state.BACKEND_JSON
    assert mode.migration_required is False

    ids = _seed_local_workspace()
    # Both the local checkout store and the telemetry documents are readable.
    assert {item["id"] for item in store.list_repositories()} == {ids["repo_a"], ids["repo_b"]}
    assert stream_count() == 3
    assert store.read_ai_config()["repository_count"] == 2


def stream_count() -> int:
    return len(store.list_usage_events())


def test_status_endpoint_reports_json_on_a_fresh_clone(monkeypatch, anon_client):
    """Flow 1 over HTTP: a clone with no database is not "blocked"."""
    monkeypatch.setattr(storage_state.settings, "DATABASE_URL", "", raising=False)
    storage_state.clear_checkpoint()
    coordinator.refresh_mode()

    response = anon_client.get("/api/v1/storage/status")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "json"
    assert body["active_backend"] == "json"
    assert body["can_migrate"] is False
    assert "postgres" not in json.dumps(body["postgres_hint"]).lower() or body["postgres_hint"] == {}


# ---------------------------------------------------------------------------
# Flow 3 — PostgreSQL was used, DATABASE_URL removed
# ---------------------------------------------------------------------------
def test_previous_postgres_blocks_empty_json(monkeypatch):
    monkeypatch.setattr(storage_state.settings, "DATABASE_URL", "", raising=False)
    storage_state.write_state(
        {
            "active_backend": "postgres",
            "postgres_fingerprint": storage_state.fingerprint(
                "postgresql://user:secret@db.example.com:5432/revora"
            ),
            "postgres_hint": storage_state.describe_connection(
                "postgresql://user:secret@db.example.com:5432/revora"
            ),
            "last_transition": "json->postgres",
        }
    )

    mode = storage_state.detect_mode()
    assert mode.mode == storage_state.MODE_MIGRATION_REQUIRED
    assert mode.previous_backend == "postgres"
    assert mode.local_counts is not None

    payload = mode.to_payload()
    serialized = json.dumps(payload)
    assert "secret" not in serialized
    assert "postgresql://" not in serialized
    assert payload["postgres_hint"]["host"] == "db.example.com"


def test_storage_state_file_never_contains_credentials(monkeypatch):
    monkeypatch.setattr(storage_state.settings, "DATABASE_URL", "", raising=False)
    url = "postgresql://alice:correct-horse@db.internal:6543/revora"
    storage_state.record_transition(backend="postgres", transition="json->postgres", url=url)

    raw = (storage_state.local_data_dir() / storage_state.STATE_FILE).read_text(encoding="utf-8")
    assert "correct-horse" not in raw
    assert "alice" not in raw
    assert "postgresql://" not in raw
    assert storage_state.fingerprint(url) in raw


def test_sanitize_error_removes_password():
    url = "postgresql://alice:correct-horse@db.internal:5432/revora"
    cleaned = storage_state.sanitize_error(
        f"connection failed for {url} (password=correct-horse)", url
    )
    assert "correct-horse" not in cleaned
    assert "alice" not in cleaned


def test_storage_gate_blocks_data_routes(monkeypatch, anon_client):
    monkeypatch.setattr(storage_state.settings, "DATABASE_URL", "", raising=False)
    storage_state.write_state({"active_backend": "postgres", "last_transition": "json->postgres"})
    coordinator.refresh_mode()

    blocked = anon_client.get("/api/v1/repositories")
    assert blocked.status_code == 503
    assert blocked.json()["code"] == "MIGRATION_REQUIRED"

    # The recovery route must stay reachable, otherwise the user is locked out.
    status = anon_client.get("/api/v1/storage/status")
    assert status.status_code == 200
    body = status.json()
    assert body["status"] == "migration_required"
    assert body["previous_backend"] == "postgres"
    assert body["can_migrate"] is True

    # Liveness must stay reachable so the launcher can still probe the process.
    liveness = anon_client.get("/livez")
    assert liveness.status_code == 200

    storage_state.write_state({"active_backend": "json"})
    coordinator.refresh_mode()


# ---------------------------------------------------------------------------
# Flow 2 — JSON -> PostgreSQL
# ---------------------------------------------------------------------------
@pytest.mark.anyio
async def test_export_to_postgres_is_idempotent(test_db):
    ids = _seed_local_workspace()

    first = await json_pg_migrate.export_to_postgres(test_db)
    assert first.counts["repositories"] == 2
    assert first.counts["usage_events"] == 3
    assert first.counts["analysis_runs"] == 1

    repos = (await test_db.execute(select(Repository))).scalars().all()
    assert {str(repo.id) for repo in repos} == {ids["repo_a"], ids["repo_b"]}

    runs = (await test_db.execute(select(LocalAnalysisRun))).scalars().all()
    assert len(runs) == 1
    assert runs[0].payload["findings"][0]["rule"] == "SEC01"

    # Running it again must not duplicate a single row.
    second = await json_pg_migrate.export_to_postgres(test_db)
    assert second.counts["repositories"] == 2
    assert (await test_db.execute(select(func.count()).select_from(Repository))).scalar() == 2
    assert (await test_db.execute(select(func.count()).select_from(LocalUsageEvent))).scalar() == 3
    assert (await test_db.execute(select(func.count()).select_from(LocalAnalysisRun))).scalar() == 1


@pytest.mark.anyio
async def test_export_preserves_assigned_provider_and_model(test_db):
    ids = _seed_local_workspace()
    await json_pg_migrate.export_to_postgres(test_db)

    repo = await test_db.get(Repository, uuid.UUID(ids["repo_a"]))
    assert repo is not None
    assert repo.settings["assigned_provider"] == "kllm"
    assert repo.settings["assigned_model"] == "qwen3"
    assert repo.source_kind == "local_fs"


@pytest.mark.anyio
async def test_startup_transition_records_postgres_state(test_db, monkeypatch):
    """A successful SQLite → PostgreSQL copy is what activates PostgreSQL.

    The copy itself is exercised by ``test_migration_destination`` and by the
    opt-in PostgreSQL suite; here only the coordinator decision is asserted, with
    the copier replaced so no real server is contacted.
    """
    _seed_local_workspace()
    url = "postgresql://u:p@localhost:5432/revora"
    monkeypatch.setattr(storage_state.settings, "DATABASE_URL", url, raising=False)
    storage_state.write_state({"active_backend": "json"})

    async def fake_migration():
        storage_state.record_transition(
            backend=storage_state.BACKEND_POSTGRES, transition="sqlite->postgres", url=url
        )
        storage_state.mark_sqlite_synced()
        return json_pg_migrate.MigrationResult(direction="sqlite->postgres", counts={"users": 1})

    monkeypatch.setattr(coordinator, "_migrate_sqlite_into_postgres_under_lock", fake_migration)
    # The local database is what decides "needs upgrade", not the JSON mirror.
    monkeypatch.setattr(storage_state, "sqlite_needs_sync", lambda: True)

    session_factory = async_sessionmaker(test_db.bind, expire_on_commit=False)
    mode = await coordinator.run_startup_transition(session_factory)

    assert mode.mode == storage_state.MODE_POSTGRES
    state = storage_state.read_state()
    assert state["active_backend"] == "postgres"
    assert state["last_transition"] == "sqlite->postgres"
    assert state["postgres_fingerprint"] == storage_state.fingerprint(url)
    assert "sqlite_synced" in state


@pytest.mark.anyio
async def test_startup_transition_failure_keeps_the_source_authoritative(test_db, monkeypatch):
    """A failed copy must not record PostgreSQL as active."""
    _seed_local_workspace()
    url = "postgresql://u:p@localhost:5432/revora"
    monkeypatch.setattr(storage_state.settings, "DATABASE_URL", url, raising=False)
    storage_state.write_state({"active_backend": "json"})
    monkeypatch.setattr(storage_state, "sqlite_needs_sync", lambda: True)

    async def boom():
        raise json_pg_migrate.MigrationError("destination refused the copy")

    monkeypatch.setattr(coordinator, "_migrate_sqlite_into_postgres_under_lock", boom)

    session_factory = async_sessionmaker(test_db.bind, expire_on_commit=False)
    mode = await coordinator.run_startup_transition(session_factory)

    assert mode.mode == storage_state.MODE_POSTGRES  # configured, but not activated
    state = storage_state.read_state()
    assert state.get("last_transition") != "sqlite->postgres"
    assert state.get("sqlite_synced") is None


# ---------------------------------------------------------------------------
# Flow 3b — PostgreSQL -> JSON export
# ---------------------------------------------------------------------------
@pytest.mark.anyio
async def test_import_from_postgres_exports_every_table(tmp_path, monkeypatch):
    engine, ids = await _source_engine(tmp_path)
    try:
        result = await json_pg_migrate.import_from_postgres(
            "postgresql://alice:secret@db.internal:5432/revora",
            engine_factory=lambda _url: engine,
        )
    finally:
        await engine.dispose()

    assert result.counts["users"] == 1
    assert result.counts["repositories"] == 1
    assert result.counts["reviews"] == 1
    assert result.counts["review_comments"] == 1
    assert result.counts["analysis_runs"] == 1
    assert result.counts["usage_events"] == 1

    users = store.read_document(storage_state.USERS_FILE, {})["users"]
    assert users[0]["id"] == str(ids["user_id"])
    assert users[0]["email"] == "ada@example.com"

    reviews = store.read_document(storage_state.REVIEWS_FILE, {})["reviews"]
    assert reviews[0]["id"] == str(ids["review_id"])
    assert reviews[0]["pull_request"]["id"] == str(ids["pr_id"])
    assert reviews[0]["comments"][0]["body"] == "Consider a guard"

    runs = store.list_analysis_runs()
    assert [run["id"] for run in runs] == [str(ids["run_id"])]

    # The mode flips to JSON and the checkpoint is gone.
    assert storage_state.read_state()["active_backend"] == "json"
    assert storage_state.read_checkpoint() == {}
    assert (storage_state.local_data_dir() / storage_state.CHECKPOINT_FILE).exists() is False


@pytest.mark.anyio
async def test_import_resumes_from_checkpoint(tmp_path):
    engine, _ = await _source_engine(tmp_path)
    checkpoint = {
        "direction": "postgres->json",
        "steps": {"users": {"done": True, "count": 1}},
        "counts": {"users": 1},
        "backup": "/tmp/pretend-backup",
    }
    storage_state.write_checkpoint(checkpoint)
    try:
        result = await json_pg_migrate.import_from_postgres(
            "postgresql://alice:secret@db.internal:5432/revora",
            engine_factory=lambda _url: engine,
        )
    finally:
        await engine.dispose()

    assert result.resumed_from_checkpoint is True
    assert result.counts["users"] == 1  # carried over from the checkpoint
    # The completed step is not repeated, so the document was never written.
    assert store.read_document(storage_state.USERS_FILE, None) is None
    assert result.counts["repositories"] == 1


@pytest.mark.anyio
async def test_import_failure_keeps_source_and_backup(tmp_path, monkeypatch):
    monkeypatch.setattr(storage_state.settings, "DATABASE_URL", "", raising=False)
    storage_state.write_state({"active_backend": "postgres", "last_transition": "json->postgres"})
    coordinator.refresh_mode()
    _seed_local_workspace()

    empty = create_async_engine(f"sqlite+aiosqlite:///{(tmp_path / 'empty.db').as_posix()}")
    try:
        with pytest.raises(json_pg_migrate.MigrationError):
            await json_pg_migrate.import_from_postgres(
                "postgresql://alice:secret@db.internal:5432/revora",
                engine_factory=lambda _url: empty,
            )
    finally:
        await empty.dispose()

    # Still blocked and local JSON untouched.
    assert coordinator.current_mode().migration_required is True
    assert len(store.list_repositories()) == 2
    # A rejected connection must leave no litter: no backup directory and no
    # checkpoint that would make the next attempt think it had started.
    assert storage_state.list_backups() == []
    assert storage_state.read_checkpoint() == {}

    storage_state.write_state({"active_backend": "json"})
    coordinator.refresh_mode()


@pytest.mark.anyio
async def test_successful_import_backs_up_before_writing(tmp_path):
    """The snapshot exists before any JSON file is rewritten."""
    engine, _ = await _source_engine(tmp_path)
    try:
        result = await json_pg_migrate.import_from_postgres(
            "postgresql://alice:secret@db.internal:5432/revora",
            engine_factory=lambda _url: engine,
        )
    finally:
        await engine.dispose()

    assert result.backed_up_to, "a pre-migration backup must be taken"
    assert Path(result.backed_up_to).is_dir()
    manifest = json.loads((Path(result.backed_up_to) / "manifest.json").read_text())
    assert "counts" in manifest


@pytest.mark.anyio
async def test_import_rejects_non_postgres_url():
    with pytest.raises(json_pg_migrate.MigrationError):
        await json_pg_migrate.import_from_postgres("mysql://user:pass@host/db")


def test_normalize_postgres_url_variants():
    assert json_pg_migrate.normalize_postgres_url("postgres://u:p@h/db").startswith(
        "postgresql+asyncpg://"
    )
    assert json_pg_migrate.normalize_postgres_url("postgresql://u:p@h/db").startswith(
        "postgresql+asyncpg://"
    )
    assert json_pg_migrate.normalize_postgres_url("postgresql+asyncpg://u:p@h/db").startswith(
        "postgresql+asyncpg://"
    )


def test_normalize_postgres_url_accepts_copy_paste_noise():
    expected = "postgresql+asyncpg://u:p@h/db"
    for raw in (
        "  postgres://u:p@h/db  ",
        "POSTGRESQL://u:p@h/db",
        "postgres+asyncpg://u:p@h/db",
        '"postgresql://u:p@h/db"',
        "'postgresql://u:p@h/db'",
        "DATABASE_URL=postgresql://u:p@h/db",
        "# DATABASE_URL=postgresql://u:p@h/db",
        "\ufeffpostgresql://u:p@h/db",
    ):
        assert json_pg_migrate.normalize_postgres_url(raw) == expected


def test_normalize_postgres_url_rejects_other_drivers_without_echoing_input():
    for raw in (
        "postgresql+psycopg://u:p@h/db",
        "mysql://u:p@h/db",
        "not-a-url",
        "postgresql://",
    ):
        with pytest.raises(json_pg_migrate.MigrationError) as raised:
            json_pg_migrate.normalize_postgres_url(raw)
        assert "u:p" not in str(raised.value)


def test_normalize_postgres_url_keeps_special_characters_encoded():
    url = "postgresql://u:p%40ss%23word@h:5432/db"
    assert json_pg_migrate.normalize_postgres_url(url) == (
        "postgresql+asyncpg://u:p%40ss%23word@h:5432/db"
    )


@pytest.mark.anyio
async def test_import_restores_the_relational_database(tmp_path):
    """The JSON documents are a mirror; the SQLite database is what the app reads."""
    from app.storage.local_workspace_store import local_database_url

    engine, _ = await _source_engine(tmp_path)
    try:
        result = await json_pg_migrate.import_from_postgres(
            "postgresql://alice:secret@db.internal:5432/revora",
            engine_factory=lambda _url: engine,
        )
    finally:
        await engine.dispose()

    assert result.relational is not None
    assert result.relational["verified"] is True
    assert result.relational["source_total"] > 0

    local = create_async_engine(local_database_url())
    try:
        async with local.connect() as connection:
            for name in (
                "users",
                "repositories",
                "pull_requests",
                "reviews",
                "review_comments",
                "admin_users",
                "platform_settings",
            ):
                count = await connection.scalar(
                    select(func.count()).select_from(Base.metadata.tables[name])
                )
                if name == "admin_users":
                    continue  # the source fixture has no administrator
                assert count and count > 0, name
    finally:
        await local.dispose()


@pytest.mark.anyio
async def test_sqlite_to_postgres_copies_and_switches(tmp_path):
    from app.storage import relational_migrate
    from app.storage.local_workspace_store import local_database_url

    local = create_async_engine(local_database_url())
    try:
        await relational_migrate.ensure_sqlite_schema(local)
        factory = async_sessionmaker(local, expire_on_commit=False)
        async with factory() as session:
            user = User(name="Local", email="local@example.com")
            session.add(user)
            await session.flush()
            session.add(
                Repository(owner_id=user.id, name="local", full_name="local/repo")
            )
            await session.commit()
    finally:
        await local.dispose()

    destination_url = f"sqlite+aiosqlite:///{(tmp_path / 'destination.db').as_posix()}"
    destination = create_async_engine(destination_url)
    try:
        await relational_migrate.ensure_sqlite_schema(destination)
    finally:
        await destination.dispose()

    result = await json_pg_migrate.migrate_sqlite_to_postgres(destination_url)
    assert result.relational is not None
    assert result.relational["verified"] is True
    assert storage_state.read_state()["active_backend"] == "postgres"

    check = create_async_engine(destination_url)
    try:
        async with check.connect() as connection:
            assert await connection.scalar(select(func.count()).select_from(User)) == 1
            assert await connection.scalar(select(func.count()).select_from(Repository)) == 1
    finally:
        await check.dispose()


@pytest.mark.anyio
async def test_sqlite_to_postgres_refuses_a_conflicting_destination(tmp_path):
    from app.storage import relational_migrate
    from app.storage.local_workspace_store import local_database_url

    shared_id = uuid.uuid4()
    local = create_async_engine(local_database_url())
    try:
        await relational_migrate.ensure_sqlite_schema(local)
        factory = async_sessionmaker(local, expire_on_commit=False)
        async with factory() as session:
            session.add(User(id=shared_id, name="Local name", email="local@example.com"))
            await session.commit()
    finally:
        await local.dispose()

    destination_url = f"sqlite+aiosqlite:///{(tmp_path / 'destination.db').as_posix()}"
    destination = create_async_engine(destination_url)
    try:
        await relational_migrate.ensure_sqlite_schema(destination)
        factory = async_sessionmaker(destination, expire_on_commit=False)
        async with factory() as session:
            session.add(User(id=shared_id, name="Remote name", email="remote@example.com"))
            await session.commit()
    finally:
        await destination.dispose()

    with pytest.raises(relational_migrate.RelationalMigrationError):
        await json_pg_migrate.migrate_sqlite_to_postgres(destination_url)
    # The failed copy must not switch the backend or overwrite the row.
    assert storage_state.read_state().get("active_backend") != "postgres"
    check = create_async_engine(destination_url)
    try:
        async with check.connect() as connection:
            name = await connection.scalar(select(User.name).where(User.id == shared_id))
            assert name == "Remote name"
    finally:
        await check.dispose()


def test_backup_includes_the_embedded_database(tmp_path):
    import sqlite3

    from app.storage.local_workspace_store import local_data_dir

    database = local_data_dir() / "revora.db"
    connection = sqlite3.connect(database)
    connection.execute("create table t (id integer primary key, v text)")
    connection.execute("insert into t (v) values ('kept')")
    connection.commit()
    connection.close()

    target = storage_state.backup_local_workspace("pre-pg")
    manifest = json.loads((target / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["database"] == "revora.db"
    assert "revora.db" in manifest["checksums"]
    restored = sqlite3.connect(target / "revora.db")
    try:
        assert restored.execute("select v from t").fetchone()[0] == "kept"
    finally:
        restored.close()


def test_usage_event_ids_are_deterministic():
    event = {"timestamp": "2026-01-01T00:00:00+00:00", "provider": "kllm"}
    assert json_pg_migrate.usage_event_id(event) == json_pg_migrate.usage_event_id(dict(event))
    assert json_pg_migrate.usage_event_id(event) != json_pg_migrate.usage_event_id(
        {**event, "provider": "openai"}
    )


def test_backup_copies_documents_and_manifest():
    _seed_local_workspace()
    target = storage_state.backup_local_workspace("pre-pg")
    assert (target / "repositories.json").exists()
    assert (target / "providers_and_keys.json").exists()
    assert (target / "manifest.json").exists()
    manifest = json.loads((target / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["counts"]["repositories"] == 2

# ---------------------------------------------------------------------------
# Flow 3c — the source key is proven before a single destination row is written
# ---------------------------------------------------------------------------
async def test_import_refuses_a_wrong_encryption_key_before_writing(tmp_path, monkeypatch):
    source_key = Fernet.generate_key().decode()
    engine, _ = await _source_engine(tmp_path, encryption_key=source_key)
    monkeypatch.setattr(settings, "ENCRYPTION_KEY", Fernet.generate_key().decode(), raising=False)
    try:
        with pytest.raises(json_pg_migrate.MigrationError) as error:
            await json_pg_migrate.import_from_postgres(
                "postgresql://alice:secret@db.internal:5432/revora",
                engine_factory=lambda _url: engine,
            )
    finally:
        await engine.dispose()

    message = str(error.value)
    assert "cannot decrypt encrypted values" in message
    assert "api_keys.encrypted_key" in message
    # Nothing was prepared locally: no checkpoint, no backup, no transition.
    assert storage_state.read_checkpoint() in (None, {})
    workspace = Path(settings.REVORA_LOCAL_DATA_DIR)
    assert not (workspace / "backups").exists()


async def test_import_accepts_the_key_that_decrypts_the_source(tmp_path, monkeypatch):
    source_key = Fernet.generate_key().decode()
    monkeypatch.setattr(settings, "ENCRYPTION_KEY", source_key, raising=False)
    engine, ids = await _source_engine(tmp_path, encryption_key=source_key)
    try:
        result = await json_pg_migrate.import_from_postgres(
            "postgresql://alice:secret@db.internal:5432/revora",
            engine_factory=lambda _url: engine,
        )
    finally:
        await engine.dispose()

    assert result.counts["users"] == 1
    assert not any("could not be verified" in warning for warning in result.warnings)
