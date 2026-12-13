"""Relational copy engine: the part of a storage transition that actually
restores application data.

These tests run the real copier between two isolated SQLite databases (the
same metadata as PostgreSQL, so every table and column type is exercised) and
assert the guarantees the migration flow depends on: ids and relationships are
preserved, re-runs never duplicate, differing destination rows are reported
instead of overwritten, resume skips completed tables, and verification fails
closed when a row is missing.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core import config as app_config
from app.core.security import EncryptionService
from app.db.base import Base
from app.models.admin import AdminSession, AdminUser
from app.models.api_key import ApiKey
from app.models.github import PullRequest, Repository
from app.models.persistent_chat import ChatConversation, ChatMessage
from app.models.platform import PlatformSetting
from app.models.review import Review, ReviewComment
from app.models.user import User
from app.storage import relational_migrate, storage_state

pytestmark = pytest.mark.anyio

NOW = datetime.now(UTC).replace(microsecond=0)


async def _engines(tmp_path):
    source = create_async_engine(f"sqlite+aiosqlite:///{(tmp_path / 'source.db').as_posix()}")
    destination = create_async_engine(
        f"sqlite+aiosqlite:///{(tmp_path / 'destination.db').as_posix()}"
    )
    await relational_migrate.ensure_sqlite_schema(source)
    await relational_migrate.ensure_sqlite_schema(destination)
    return source, destination


async def _seed(engine, monkeypatch) -> dict[str, uuid.UUID]:
    """Representative rows across the relationship graph and every data kind."""
    monkeypatch.setattr(app_config.settings, "ENCRYPTION_KEY", Fernet.generate_key().decode())
    cipher = EncryptionService()

    ids = {
        "user": uuid.uuid4(),
        "admin": uuid.uuid4(),
        "repo": uuid.uuid4(),
        "pr": uuid.uuid4(),
        "review": uuid.uuid4(),
        "comment": uuid.uuid4(),
        "conversation": uuid.uuid4(),
        "message": uuid.uuid4(),
        "api_key": uuid.uuid4(),
    }
    factory = async_sessionmaker(bind=engine, expire_on_commit=False)
    async with factory() as session:
        session.add(
            User(
                id=ids["user"],
                name="Owner",
                email="owner@example.test",
                password_hash="$2b$12$notarealhash",
                role="admin",
                is_verified=True,
                token_version=3,
                settings={"theme": "dark", "nested": {"a": [1, 2, None]}},
                onboarding_completed=True,
                status="active",
                created_at=NOW,
                updated_at=NOW,
            )
        )
        session.add(
            AdminUser(
                id=ids["admin"],
                username="owner-admin",
                password_hash="$2b$12$adminhash",
                is_active=True,
                failed_login_count=0,
                created_at=NOW,
                updated_at=NOW,
            )
        )
        session.add(
            AdminSession(
                admin_id=ids["admin"],
                token_hash="a" * 64,
                expires_at=NOW + timedelta(hours=8),
                created_at=NOW,
                updated_at=NOW,
            )
        )
        session.add(
            PlatformSetting(
                key="setup.admin_bootstrap",
                value={"admin_id": str(ids["admin"]), "completed_at": NOW.isoformat()},
                version=1,
                created_at=NOW,
                updated_at=NOW,
            )
        )
        session.add(
            Repository(
                id=ids["repo"],
                owner_id=ids["user"],
                name="demo",
                full_name="owner/demo",
                source_kind="local_fs",
                local_root_label="demo",
                local_path_encrypted=cipher.encrypt("C:/work/demo"),
                local_path_hash="b" * 64,
                settings={"reviews_enabled": True},
                created_at=NOW,
                updated_at=NOW,
            )
        )
        session.add(
            PullRequest(
                id=ids["pr"],
                repo_id=ids["repo"],
                pr_number=7,
                title="Add feature",
                author="owner",
                head_sha="c" * 40,
                base_branch="main",
                head_branch="feature",
                status="open",
                created_at=NOW,
                updated_at=NOW,
            )
        )
        session.add(
            Review(
                id=ids["review"],
                repository_id=ids["repo"],
                pr_id=ids["pr"],
                status="completed",
                started_at=NOW,
                completed_at=NOW,
                created_at=NOW,
                updated_at=NOW,
            )
        )
        session.add(
            ReviewComment(
                id=ids["comment"],
                review_id=ids["review"],
                file_path="app/main.py",
                line_number=12,
                body="Consider a guard here.",
                comment_type="issue",
                severity="high",
                created_at=NOW,
                updated_at=NOW,
            )
        )
        session.add(
            ApiKey(
                id=ids["api_key"],
                user_id=ids["user"],
                label="openai",
                provider="openai",
                encrypted_key=cipher.encrypt("sk-test-value"),
                created_at=NOW,
                updated_at=NOW,
            )
        )
        session.add(
            ChatConversation(
                id=ids["conversation"],
                user_id=ids["user"],
                title="Hello",
                created_at=NOW,
                updated_at=NOW,
            )
        )
        session.add(
            ChatMessage(
                id=ids["message"],
                conversation_id=ids["conversation"],
                position=1,
                role="user",
                content="Hi there",
                content_bytes=8,
                created_at=NOW,
                updated_at=NOW,
            )
        )
        await session.commit()
    return ids


async def _count(engine, model) -> int:
    from sqlalchemy import func

    async with engine.connect() as connection:
        return int((await connection.scalar(select(func.count()).select_from(model))) or 0)


async def test_copy_all_tables_preserves_ids_and_relationships(tmp_path, monkeypatch):
    source, destination = await _engines(tmp_path)
    try:
        ids = await _seed(source, monkeypatch)
        result = await relational_migrate.copy_all(
            source, destination, direction="sqlite->sqlite", conflict_policy="fail"
        )
        assert result.verified is True
        assert result.inserted_total > 0
        assert result.conflict_total == 0
        # Every metadata table was inventoried, including the ones that are empty.
        assert len(result.tables) == len(relational_migrate.metadata_tables())
        for name in relational_migrate.CORE_TABLES:
            assert name in result.tables

        factory = async_sessionmaker(bind=destination, expire_on_commit=False)
        async with factory() as session:
            copied_user = await session.get(User, ids["user"])
            assert copied_user is not None
            assert copied_user.settings["nested"]["a"] == [1, 2, None]
            copied_repo = await session.get(Repository, ids["repo"])
            assert copied_repo.owner_id == ids["user"]
            assert (await session.get(PullRequest, ids["pr"])).repo_id == ids["repo"]
            assert (await session.get(Review, ids["review"])).pr_id == ids["pr"]
            assert (await session.get(ReviewComment, ids["comment"])).review_id == ids["review"]
            assert (await session.get(AdminUser, ids["admin"])).username == "owner-admin"
            session_rows = (await session.execute(select(AdminSession))).scalars().all()
            assert len(session_rows) == 1
            assert session_rows[0].token_hash == "a" * 64
            # The setup marker survives, so first-run setup will not reappear.
            marker = (
                await session.execute(
                    select(PlatformSetting).where(PlatformSetting.key == "setup.admin_bootstrap")
                )
            ).scalar_one()
            assert marker.value["admin_id"] == str(ids["admin"])
            copied_key = await session.get(ApiKey, ids["api_key"])
            assert EncryptionService().decrypt(copied_key.encrypted_key) == "sk-test-value"
    finally:
        await source.dispose()
        await destination.dispose()


async def test_rerun_is_idempotent(tmp_path, monkeypatch):
    source, destination = await _engines(tmp_path)
    try:
        await _seed(source, monkeypatch)
        first = await relational_migrate.copy_all(
            source, destination, direction="sqlite->sqlite"
        )
        second = await relational_migrate.copy_all(
            source, destination, direction="sqlite->sqlite"
        )
        assert first.inserted_total > 0
        assert second.inserted_total == 0
        assert second.verified is True
        assert await _count(destination, User) == 1
        assert await _count(destination, ReviewComment) == 1
    finally:
        await source.dispose()
        await destination.dispose()


async def test_conflicting_row_is_reported_not_overwritten(tmp_path, monkeypatch):
    source, destination = await _engines(tmp_path)
    try:
        ids = await _seed(source, monkeypatch)
        await relational_migrate.copy_all(source, destination, direction="sqlite->sqlite")
        async with destination.begin() as connection:
            await connection.execute(
                update(Base.metadata.tables["users"])
                .where(Base.metadata.tables["users"].c.id == ids["user"])
                .values(name="Locally renamed")
            )

        with pytest.raises(relational_migrate.RelationalMigrationError) as raised:
            await relational_migrate.copy_all(
                source, destination, direction="sqlite->sqlite", conflict_policy="fail"
            )
        assert "Nothing was overwritten" in str(raised.value)

        merged = await relational_migrate.copy_all(
            source, destination, direction="sqlite->sqlite", conflict_policy="merge"
        )
        assert merged.conflict_total >= 1
        assert any(item["table"] == "users" for item in merged.conflicts)
        factory = async_sessionmaker(bind=destination, expire_on_commit=False)
        async with factory() as session:
            assert (await session.get(User, ids["user"])).name == "Locally renamed"
    finally:
        await source.dispose()
        await destination.dispose()


async def test_resume_skips_completed_tables(tmp_path, monkeypatch):
    source, destination = await _engines(tmp_path)
    try:
        await _seed(source, monkeypatch)
        # Simulate an interrupted run: one table already copied and recorded.
        await relational_migrate.copy_all(
            source, destination, direction="sqlite->sqlite", tables=["users"]
        )
        storage_state.write_checkpoint(
            {
                "direction": "sqlite->sqlite",
                "relational": {
                    "version": 1,
                    "direction": "sqlite->sqlite",
                    "tables": {
                        "users": {
                            "source_rows": 1,
                            "inserted": 1,
                            "existing": 0,
                            "conflicts": 0,
                        }
                    },
                },
            }
        )
        resumed = await relational_migrate.copy_all(
            source, destination, direction="sqlite->sqlite"
        )
        assert resumed.resumed_from_checkpoint is True
        # The counters are the checkpoint's, not a fresh scan: a re-scan would
        # have found the already-copied user as existing=1.
        assert resumed.tables["users"].existing == 0
        assert resumed.verified is True
        assert await _count(destination, ReviewComment) == 1
        # A completed copy clears its own resume state.
        assert storage_state.read_checkpoint().get("relational") is None
    finally:
        await source.dispose()
        await destination.dispose()


async def test_verification_fails_closed(tmp_path, monkeypatch):
    source, destination = await _engines(tmp_path)
    try:
        await _seed(source, monkeypatch)

        async def broken_verify(direction, src, dst, result):
            if "users" in result.tables:
                result.tables["users"].mismatched = 1

        monkeypatch.setattr(relational_migrate, "_verify", broken_verify)
        with pytest.raises(relational_migrate.RelationalMigrationError) as raised:
            await relational_migrate.copy_all(source, destination, direction="sqlite->sqlite")
        assert "Verification failed" in str(raised.value)
        assert "not changed" in str(raised.value)
    finally:
        await source.dispose()
        await destination.dispose()


async def test_identical_unique_row_is_not_duplicated(tmp_path, monkeypatch):
    # A seeded destination row with the same identity but a different id must
    # be recognised as the same record, not inserted twice (unique violation).
    source, destination = await _engines(tmp_path)
    try:
        await _seed(source, monkeypatch)
        factory = async_sessionmaker(destination, expire_on_commit=False)
        async with factory() as session:
            session.add(
                AdminUser(
                    username="owner-admin",
                    password_hash="$2b$12$adminhash",
                    is_active=True,
                    failed_login_count=0,
                )
            )
            await session.commit()

        result = await relational_migrate.copy_all(
            source, destination, direction="sqlite->sqlite", tables=["admin_users"]
        )
        assert result.tables["admin_users"].inserted == 0
        assert result.tables["admin_users"].existing == 1
        assert result.verified is True
        assert await _count(destination, AdminUser) == 1
    finally:
        await source.dispose()
        await destination.dispose()


async def test_divergent_unique_row_fails_before_writing(tmp_path, monkeypatch):
    source, destination = await _engines(tmp_path)
    try:
        await _seed(source, monkeypatch)
        factory = async_sessionmaker(destination, expire_on_commit=False)
        async with factory() as session:
            session.add(
                AdminUser(
                    username="owner-admin",
                    password_hash="$2b$12$different",
                    is_active=True,
                    failed_login_count=0,
                )
            )
            await session.commit()

        with pytest.raises(relational_migrate.RelationalMigrationError) as raised:
            await relational_migrate.copy_all(
                source, destination, direction="sqlite->sqlite", tables=["admin_users"]
            )
        assert "username" in str(raised.value)
        assert await _count(destination, AdminUser) == 1
    finally:
        await source.dispose()
        await destination.dispose()


async def test_snapshot_is_a_restorable_copy(tmp_path, monkeypatch):
    source, _destination = await _engines(tmp_path)
    try:
        ids = await _seed(source, monkeypatch)
        snapshot_path = (tmp_path / "snapshot.db").as_posix()
        result = await relational_migrate.snapshot_into_sqlite(source, snapshot_path)
        assert result.verified is True

        snapshot = create_async_engine(f"sqlite+aiosqlite:///{snapshot_path}")
        try:
            factory = async_sessionmaker(bind=snapshot, expire_on_commit=False)
            async with factory() as session:
                assert (await session.get(Repository, ids["repo"])).full_name == "owner/demo"
        finally:
            await snapshot.dispose()
    finally:
        await source.dispose()


def test_portable_value_uses_declared_enum_labels():
    """Value-based enums (JobStatus: values_callable) must be copied as
    their declared labels ('queued'), not member names ('QUEUED').

    Writing names made migrated review_jobs rows unreadable through the
    ORM on SQLite and stranded any copied queued jobs, because the claim
    query matches the lowercase labels."""
    from types import SimpleNamespace

    from app.queue.models import JobStatus, ReviewJob
    from app.storage.relational_migrate import _portable_value

    column_type = ReviewJob.__table__.c.status.type
    sqlite = SimpleNamespace(name="sqlite")
    postgres = SimpleNamespace(name="postgresql")

    assert _portable_value(JobStatus.QUEUED, column_type, sqlite) == "queued"
    assert _portable_value(JobStatus.COMPLETED, column_type, sqlite) == "completed"
    # Legacy name-stored rows normalize back to the member/label.
    assert _portable_value("COMPLETED", column_type, sqlite) == "completed"
    assert _portable_value("COMPLETED", column_type, postgres) is JobStatus.COMPLETED
    assert _portable_value("completed", column_type, postgres) is JobStatus.COMPLETED
    assert _portable_value(JobStatus.QUEUED, column_type, postgres) is JobStatus.QUEUED
