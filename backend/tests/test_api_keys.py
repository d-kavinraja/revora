import uuid
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import encryption_service
from app.models.api_key import ApiKey
from app.models.github import Installation, Repository
from app.models.provider import ProviderRegistry
from app.services.model_endpoints import EndpointProbeResult


@pytest.mark.asyncio
async def test_create_api_key(client: TestClient, test_db: AsyncSession):
    response = client.post(
        "/api/v1/api-keys",
        json={
            "provider": "openai",
            "label": "My OpenAI Key",
            "api_key": "sk-1234567890abcdef1234567890abcdef",
        },
    )
    assert response.status_code == 201
    data = response.json()
    assert data["provider"] == "openai"
    assert data["label"] == "My OpenAI Key"
    assert data["masked_key"] == "sk-1...cdef"
    assert "api_key" not in data


@pytest.mark.asyncio
async def test_api_keys_nvidia_prevalidation(client: TestClient, test_db: AsyncSession):
    # Missing nvapi-
    response = client.post(
        "/api/v1/api-keys",
        json={"provider": "nvidia", "label": "test", "api_key": "sk-1234567890abcdef"},
    )
    assert response.status_code == 422
    assert "nvapi-" in response.json()["detail"]

    # Valid nvapi-
    response = client.post(
        "/api/v1/api-keys",
        json={
            "provider": "nvidia",
            "label": "test",
            "api_key": "nvapi-1234567890abcdef",
        },
    )
    assert response.status_code == 201

    # Verify storage in DB is encrypted
    data = response.json()
    key_id = uuid.UUID(data["id"])
    result = await test_db.execute(select(ApiKey).where(ApiKey.id == key_id))
    db_key = result.scalars().first()
    assert db_key is not None
    assert db_key.encrypted_key != "nvapi-1234567890abcdef"

    # Decrypt and verify
    decrypted = encryption_service.decrypt(db_key.encrypted_key)
    assert decrypted == "nvapi-1234567890abcdef"


@pytest.mark.asyncio
async def test_list_api_keys(client: TestClient, test_db: AsyncSession, mock_user):
    # Add a key directly to DB
    encrypted = encryption_service.encrypt("gemi-mysecretkeyval-999")
    key = ApiKey(
        user_id=mock_user.id,
        provider="gemini",
        label="Gemini Key",
        encrypted_key=encrypted,
        is_valid=True,
    )
    test_db.add(key)
    await test_db.commit()

    response = client.get("/api/v1/api-keys")
    assert response.status_code == 200
    data = response.json()
    assert len(data) == 1
    assert data[0]["provider"] == "gemini"
    assert data[0]["label"] == "Gemini Key"
    assert data[0]["masked_key"] == "gemi...-999"


@pytest.mark.asyncio
async def test_update_api_key(client: TestClient, test_db: AsyncSession, mock_user):
    encrypted = encryption_service.encrypt("oldkey")
    key = ApiKey(
        user_id=mock_user.id,
        provider="groq",
        label="Groq Key",
        encrypted_key=encrypted,
        is_valid=True,
    )
    test_db.add(key)
    await test_db.commit()

    # Update label and key value
    response = client.put(
        f"/api/v1/api-keys/{key.id}",
        json={
            "label": "Groq Updated",
            "api_key": "gsk_newgroqkey12345",
        },
    )
    assert response.status_code == 200
    data = response.json()
    assert data["label"] == "Groq Updated"
    assert data["masked_key"] == "gsk_...2345"

    # Verify updated encryption in DB
    await test_db.refresh(key)
    decrypted = encryption_service.decrypt(key.encrypted_key)
    assert decrypted == "gsk_newgroqkey12345"


@pytest.mark.asyncio
async def test_delete_api_key(client: TestClient, test_db: AsyncSession, mock_user):
    encrypted = encryption_service.encrypt("testkey")
    key = ApiKey(
        user_id=mock_user.id,
        provider="deepseek",
        label="Deepseek Key",
        encrypted_key=encrypted,
        is_valid=True,
    )
    test_db.add(key)
    await test_db.commit()

    response = client.delete(f"/api/v1/api-keys/{key.id}")
    assert response.status_code == 204

    # Verify deleted from DB
    result = await test_db.execute(select(ApiKey).where(ApiKey.id == key.id))
    db_key = result.scalars().first()
    assert db_key is None


@pytest.mark.asyncio
async def test_delete_api_key_clears_repo_mappings_in_single_query(
    client: TestClient, test_db: AsyncSession, mock_user
):
    from sqlalchemy import event

    key = ApiKey(
        user_id=mock_user.id,
        provider="openai",
        label="Key To Delete",
        encrypted_key=encryption_service.encrypt("sk-delete-me-123456"),
        is_valid=True,
    )
    other_key = ApiKey(
        user_id=mock_user.id,
        provider="anthropic",
        label="Key To Keep",
        encrypted_key=encryption_service.encrypt("sk-ant-keep-me-123456"),
        is_valid=True,
    )
    test_db.add_all([key, other_key])
    await test_db.flush()

    inst1 = Installation(
        installation_id=10001,
        account_id=20001,
        account_login="org-one",
        account_type="Organization",
        user_id=mock_user.id,
        repository_selection="all",
        permissions={},
        events={},
    )
    inst2 = Installation(
        installation_id=10002,
        account_id=20002,
        account_login="org-two",
        account_type="Organization",
        user_id=mock_user.id,
        repository_selection="all",
        permissions={},
        events={},
    )
    test_db.add_all([inst1, inst2])
    await test_db.flush()

    repo1 = Repository(
        github_id=30001,
        name="repo-one",
        full_name="org-one/repo-one",
        installation_id=inst1.id,
        settings={
            "assigned_key_id": str(key.id),
            "assigned_provider": "openai",
            "assigned_model": "gpt-4o",
            "keep_setting": True,
        },
    )
    repo2 = Repository(
        github_id=30002,
        name="repo-two",
        full_name="org-two/repo-two",
        installation_id=inst2.id,
        settings={
            "assigned_key_id": str(key.id),
            "assigned_provider": "openai",
            "assigned_model": "gpt-4o-mini",
            "other_flag": "ok",
        },
    )
    repo_other = Repository(
        github_id=30003,
        name="repo-other",
        full_name="org-two/repo-other",
        installation_id=inst2.id,
        settings={
            "assigned_key_id": str(other_key.id),
            "assigned_provider": "anthropic",
            "assigned_model": "claude-sonnet",
        },
    )
    test_db.add_all([repo1, repo2, repo_other])
    await test_db.commit()

    statements: list[str] = []

    def _capture_sql(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    # SQLAlchemy rejects event listeners on the AsyncEngine/AsyncConnection;
    # attach the synchronous listener to the underlying sync engine instead.
    sync_conn = await test_db.connection()
    sync_engine = sync_conn.sync_connection.engine
    event.listen(sync_engine, "before_cursor_execute", _capture_sql)
    try:
        response = client.delete(f"/api/v1/api-keys/{key.id}")
    finally:
        event.remove(sync_engine, "before_cursor_execute", _capture_sql)

    assert response.status_code == 204

    repo_selects = [
        stmt
        for stmt in statements
        if stmt.lstrip().upper().startswith("SELECT") and "repositories" in stmt.lower()
    ]
    assert len(repo_selects) == 1, f"Expected 1 repository SELECT, got {len(repo_selects)}: {repo_selects}"
    assert "join" in repo_selects[0].lower()

    await test_db.refresh(repo1)
    await test_db.refresh(repo2)
    await test_db.refresh(repo_other)

    for updated_repo in (repo1, repo2):
        assert "assigned_key_id" not in updated_repo.settings
        assert "assigned_provider" not in updated_repo.settings
        assert "assigned_model" not in updated_repo.settings
    assert repo1.settings.get("keep_setting") is True
    assert repo2.settings.get("other_flag") == "ok"

    assert repo_other.settings["assigned_key_id"] == str(other_key.id)
    assert repo_other.settings["assigned_provider"] == "anthropic"
    assert repo_other.settings["assigned_model"] == "claude-sonnet"


@pytest.mark.asyncio
@patch("app.services.model_discovery.model_discovery_engine.get_available_models")
async def test_available_models_ignores_failed_probe(
    mock_get_models, client: TestClient, test_db: AsyncSession, mock_user
):
    """A failed provider probe must be skipped, never crash the catalogue."""
    mock_get_models.side_effect = Exception("provider unreachable")

    key = ApiKey(
        user_id=mock_user.id,
        provider="openai",
        label="Unreachable Key",
        encrypted_key=encryption_service.encrypt("sk-unreachable-key-1234567890"),
        is_valid=True,
        is_enabled=True,
    )
    test_db.add(key)
    await test_db.commit()

    response = client.get("/api/v1/repositories/available-models")
    assert response.status_code == 200
    assert response.json() == {}


@pytest.mark.asyncio
@patch("app.services.model_endpoints.probe_openai_compatible")
async def test_available_models_includes_custom_endpoint(
    mock_probe, client: TestClient, test_db: AsyncSession, mock_user
):
    """Custom endpoints advertise their own /models catalogue, not a fixed list."""
    mock_probe.return_value = EndpointProbeResult(
        valid=True,
        status="available",
        message="ok",
        models=["ui-model-b", "ui-model-a"],
    )

    test_db.add(
        ProviderRegistry(
            name="openai_compatible",
            display_name="Custom OpenAI-compatible",
            slug="openai_compatible",
            litellm_provider="openai",
            default_model="ui-model-a",
            status="available",
            is_enabled=True,
            allow_key_addition=True,
        )
    )
    key = ApiKey(
        user_id=mock_user.id,
        provider="openai_compatible",
        endpoint_kind="openai_compatible",
        label="UI endpoint",
        base_url="http://127.0.0.1:9899/v1",
        encrypted_key="",
        is_valid=True,
        is_enabled=True,
    )
    test_db.add(key)
    await test_db.commit()

    response = client.get("/api/v1/repositories/available-models")
    assert response.status_code == 200
    custom = response.json().get("openai_compatible")
    assert [model["model_name"] for model in custom] == [
        "ui-model-a",
        "ui-model-b",
    ]
    mock_probe.assert_awaited_once()
    assert mock_probe.await_args.kwargs.get("base_url") is None
    assert mock_probe.await_args.args[0] == "http://127.0.0.1:9899/v1"


@pytest.mark.asyncio
@patch("app.services.model_discovery.model_discovery_engine.get_available_models")
async def test_test_api_key_valid(
    mock_get_models, client: TestClient, test_db: AsyncSession, mock_user
):
    # Setup mock: get_available_models returns a list of models (key is valid)
    mock_get_models.return_value = [{"id": "gpt-4o"}]

    encrypted = encryption_service.encrypt("sk-valid-key-1234567890")
    key = ApiKey(
        user_id=mock_user.id,
        provider="openai",
        label="OpenAI Key Test",
        encrypted_key=encrypted,
        is_valid=False,
    )
    test_db.add(key)
    await test_db.commit()

    response = client.post(f"/api/v1/api-keys/{key.id}/test")
    assert response.status_code == 202
    from tests.operation_helpers import job_items, run_operation_job_inline
    job = await run_operation_job_inline(client, test_db, response.json()["id"])
    item = job_items(job)[str(key.id)]
    assert item["status"] == "success"

    # Check key is marked valid in DB
    await test_db.refresh(key)
    assert key.is_valid is True


@pytest.mark.asyncio
@patch("app.services.model_discovery.model_discovery_engine.get_available_models")
async def test_test_api_key_invalid(
    mock_get_models, client: TestClient, test_db: AsyncSession, mock_user
):
    # Setup mock: get_available_models raises an auth error (key is invalid)
    mock_get_models.side_effect = Exception(
        "Invalid API Key credentials — 401 unauthorized"
    )

    encrypted = encryption_service.encrypt("sk-bad-key-0000000000000")
    key = ApiKey(
        user_id=mock_user.id,
        provider="openai",
        label="OpenAI Key Test",
        encrypted_key=encrypted,
        is_valid=True,
    )
    test_db.add(key)
    await test_db.commit()

    response = client.post(f"/api/v1/api-keys/{key.id}/test")
    assert response.status_code == 202
    from tests.operation_helpers import job_items, run_operation_job_inline
    job = await run_operation_job_inline(client, test_db, response.json()["id"])
    item = job_items(job)[str(key.id)]
    assert item["status"] == "failed"
    assert item["error_type"] == "invalid_key"

    # Check key is marked invalid in DB
    await test_db.refresh(key)
    assert key.is_valid is False
