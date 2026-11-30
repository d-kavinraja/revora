"""Regression tests: Review model config save for managed providers.

A managed mapping is validated at save time. kLLM Cloud models are namespaced
("kllm-cloud:<model>") and are only known to the cloud relay, so they must go
through the cloud gate (approval + per-surface flag) instead of the local kLLM
readiness gate. Local kLLM keeps its own gate, and neither path may substitute
another model.
"""

from __future__ import annotations

import pytest

from app.core import config as config_module
from app.core.auth import SESSION_COOKIE_NAME
from app.middleware.rate_limit import limiter
from app.models.github import Installation, Repository
from app.models.provider import ProviderRegistry
from app.services import kllm_cloud_service as cloud_service
from app.services import kllm_service

MODEL_ID = "qwen3.8-27b"
CLOUD_KEY = cloud_service.cloud_key(MODEL_ID)
REMOVED_MESSAGE = f"Model '{CLOUD_KEY}' is not available in kLLM."


@pytest.fixture(autouse=True)
def _reset(monkeypatch):
    limiter.reset()
    cloud_service.invalidate_cache()
    monkeypatch.setattr(
        config_module.settings, "KLLM_CLOUD_ENABLED", True, raising=False
    )
    monkeypatch.setattr(config_module.settings, "KLLM_ENABLED", True, raising=False)
    monkeypatch.setattr(cloud_service, "is_configured", lambda: True)
    yield
    limiter.reset()
    cloud_service.invalidate_cache()


async def _seed_provider(db, slug: str, *, is_managed: bool = True):
    row = ProviderRegistry(
        name=slug,
        display_name=slug,
        slug=slug,
        litellm_provider=slug,
        default_model=MODEL_ID,
        priority=1,
        status="available",
        is_enabled=True,
        is_managed=is_managed,
        supports_streaming=True,
    )
    db.add(row)
    await db.commit()
    return row


async def _seed_repo(db, user, settings: dict | None = None) -> Repository:
    installation = Installation(
        installation_id=78101,
        account_id=6161,
        account_login="acct",
        account_type="User",
        user_id=user.id,
        repository_selection="all",
        permissions={},
        events={},
    )
    db.add(installation)
    await db.commit()
    await db.refresh(installation)
    repo = Repository(
        github_id=78102,
        name="clouddemo",
        full_name="acct/clouddemo",
        installation_id=installation.id,
        reviews_enabled=True,
        settings=dict(settings or {}),
    )
    db.add(repo)
    await db.commit()
    await db.refresh(repo)
    return repo


def _as_user(anon_client, token):
    anon_client.cookies.set(SESSION_COOKIE_NAME, token)
    return anon_client


def _entry(**overrides):
    base = {
        "model_id": MODEL_ID,
        "display_name": "Qwen3.8 27B",
        "kind": "chat",
        "approved": True,
        "available": True,
        "chat_enabled": True,
        "review_enabled": True,
        "ready": True,
        "reason_code": "ready",
    }
    base.update(overrides)
    return cloud_service.CloudModel(**base)


def _patch_snapshot(monkeypatch, *, reachable: bool = True, entry=None):
    snapshot = cloud_service.CloudSnapshot(
        enabled=True,
        configured=True,
        reachable=reachable,
        models=[entry if entry is not None else _entry()] if reachable else [],
    )

    async def fake_snapshot(db, *, surface="chat"):
        return snapshot

    monkeypatch.setattr(cloud_service, "get_snapshot", fake_snapshot)
    return snapshot


async def test_cloud_model_saves_through_cloud_review_gate(
    test_db, anon_client, user_auth_token, mock_user, monkeypatch
):
    await _seed_provider(test_db, "kllm-cloud")
    repo = await _seed_repo(test_db, mock_user)

    calls: list[tuple[str, str]] = []

    async def fake_ready(db, model, *, surface="chat"):
        calls.append((model, surface))
        return _entry()

    async def local_gate_must_not_run(db, model):
        raise AssertionError("cloud models must not use the local kLLM gate")

    monkeypatch.setattr(cloud_service, "ensure_model_ready", fake_ready)
    monkeypatch.setattr(
        kllm_service, "ensure_model_selectable", local_gate_must_not_run
    )

    client = _as_user(anon_client, user_auth_token)
    response = client.patch(
        f"/api/v1/repositories/{repo.id}/config",
        json={
            "assigned_provider": "kllm-cloud",
            "assigned_model": CLOUD_KEY,
            "reviews_enabled": True,
        },
    )

    assert response.status_code == 200, response.text
    assert calls == [(CLOUD_KEY, "review")]
    await test_db.refresh(repo)
    assert repo.settings["assigned_provider"] == "kllm-cloud"
    assert repo.settings["assigned_model"] == CLOUD_KEY
    assert repo.settings["assigned_key_id"] is None
    assert response.json()["settings"]["assigned_model"] == CLOUD_KEY


async def test_cloud_model_saves_without_provider_in_partial_update(
    test_db, anon_client, user_auth_token, mock_user, monkeypatch
):
    await _seed_provider(test_db, "kllm-cloud")
    repo = await _seed_repo(
        test_db, mock_user, settings={"assigned_provider": "kllm-cloud"}
    )

    async def fake_ready(db, model, *, surface="chat"):
        return _entry()

    monkeypatch.setattr(cloud_service, "ensure_model_ready", fake_ready)

    client = _as_user(anon_client, user_auth_token)
    response = client.patch(
        f"/api/v1/repositories/{repo.id}/config",
        json={"assigned_model": CLOUD_KEY},
    )

    assert response.status_code == 200, response.text
    await test_db.refresh(repo)
    assert repo.settings["assigned_model"] == CLOUD_KEY


async def test_local_managed_model_still_uses_local_gate(
    test_db, anon_client, user_auth_token, mock_user, monkeypatch
):
    await _seed_provider(test_db, "kllm")
    repo = await _seed_repo(test_db, mock_user)

    local_calls: list[str] = []

    async def fake_local(db, model):
        local_calls.append(model)
        return _entry()

    async def cloud_gate_must_not_run(db, model, *, surface="chat"):
        raise AssertionError("local kLLM models must not use the cloud gate")

    monkeypatch.setattr(kllm_service, "ensure_model_selectable", fake_local)
    monkeypatch.setattr(cloud_service, "ensure_model_ready", cloud_gate_must_not_run)

    client = _as_user(anon_client, user_auth_token)
    response = client.patch(
        f"/api/v1/repositories/{repo.id}/config",
        json={"assigned_provider": "kllm", "assigned_model": MODEL_ID},
    )

    assert response.status_code == 200, response.text
    assert local_calls == [MODEL_ID]


async def test_cloud_admin_disabled_model_cannot_be_saved(
    test_db, anon_client, user_auth_token, mock_user, monkeypatch
):
    await _seed_provider(test_db, "kllm-cloud")
    repo = await _seed_repo(test_db, mock_user)
    _patch_snapshot(monkeypatch, entry=_entry(disabled=True))

    client = _as_user(anon_client, user_auth_token)
    response = client.patch(
        f"/api/v1/repositories/{repo.id}/config",
        json={"assigned_provider": "kllm-cloud", "assigned_model": CLOUD_KEY},
    )

    assert response.status_code == 400, response.text
    assert response.json()["detail"] == (
        "This model is temporarily disabled by an administrator."
    )
    await test_db.refresh(repo)
    assert (repo.settings or {}) == {}


async def test_cloud_unapproved_model_cannot_be_saved(
    test_db, anon_client, user_auth_token, mock_user, monkeypatch
):
    await _seed_provider(test_db, "kllm-cloud")
    repo = await _seed_repo(test_db, mock_user)
    _patch_snapshot(monkeypatch, entry=_entry(approved=False))

    client = _as_user(anon_client, user_auth_token)
    response = client.patch(
        f"/api/v1/repositories/{repo.id}/config",
        json={"assigned_provider": "kllm-cloud", "assigned_model": CLOUD_KEY},
    )

    assert response.status_code == 400, response.text
    assert response.json()["detail"] == (
        "This model is not available for Reviews in kLLM Cloud."
    )
    await test_db.refresh(repo)
    assert (repo.settings or {}) == {}


async def test_cloud_review_disabled_model_cannot_be_saved(
    test_db, anon_client, user_auth_token, mock_user, monkeypatch
):
    await _seed_provider(test_db, "kllm-cloud")
    repo = await _seed_repo(test_db, mock_user)
    _patch_snapshot(monkeypatch, entry=_entry(approved=True, review_enabled=False))

    client = _as_user(anon_client, user_auth_token)
    response = client.patch(
        f"/api/v1/repositories/{repo.id}/config",
        json={"assigned_provider": "kllm-cloud", "assigned_model": CLOUD_KEY},
    )

    assert response.status_code == 400, response.text
    assert response.json()["detail"] == (
        "This model is not available for Reviews in kLLM Cloud."
    )
    await test_db.refresh(repo)
    assert (repo.settings or {}) == {}


async def test_cloud_unreachable_relay_blocks_save(
    test_db, anon_client, user_auth_token, mock_user, monkeypatch
):
    await _seed_provider(test_db, "kllm-cloud")
    repo = await _seed_repo(test_db, mock_user)
    _patch_snapshot(monkeypatch, reachable=False)

    client = _as_user(anon_client, user_auth_token)
    response = client.patch(
        f"/api/v1/repositories/{repo.id}/config",
        json={"assigned_provider": "kllm-cloud", "assigned_model": CLOUD_KEY},
    )

    assert response.status_code == 400, response.text
    assert response.json()["detail"] == (
        "kLLM Cloud is temporarily unavailable. Please try again shortly."
    )
    await test_db.refresh(repo)
    assert (repo.settings or {}) == {}


async def test_cloud_save_never_reports_local_kllm_error(
    test_db, anon_client, user_auth_token, mock_user, monkeypatch
):
    """The original defect: the cloud key was judged by the local catalogue."""

    await _seed_provider(test_db, "kllm-cloud")
    repo = await _seed_repo(test_db, mock_user)
    _patch_snapshot(monkeypatch)

    client = _as_user(anon_client, user_auth_token)
    response = client.patch(
        f"/api/v1/repositories/{repo.id}/config",
        json={"assigned_provider": "kllm-cloud", "assigned_model": CLOUD_KEY},
    )

    assert response.status_code == 200, response.text
    assert REMOVED_MESSAGE not in response.text
