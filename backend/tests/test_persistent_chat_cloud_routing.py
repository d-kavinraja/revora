"""Persistent Chat routing integrity for kLLM Cloud (F-01; no real inference).

The stored model string is the only provider identity a persistent conversation
has, so every lifecycle path (first turn, follow-up, edit, regenerate) must
keep the ``kllm-cloud:<id>`` namespace and only strip it at the upstream call.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from fastapi.responses import JSONResponse
from sqlalchemy import select

from app.ai.llm import llm_service
from app.api.v1.endpoints import persistent_chat as persistent_endpoint
from app.core import config as config_module
from app.models.persistent_chat import ChatConversation, ChatMessage
from app.services import kllm_cloud_service as cloud
from app.services import kllm_service, persistent_chat_service
from app.services.platform_settings import platform_settings_service

CLOUD_MODEL = "qwen3.8-27b"
CLOUD_KEY = f"kllm-cloud:{CLOUD_MODEL}"
LOCAL_MODEL = "qwen3.8-27b"
CONVERSATIONS = "/api/v1/persistent-chat/conversations"


async def _enable_persistent(db) -> None:
    await platform_settings_service.set_chat_modes(
        db, {"temporary_enabled": True, "persistent_enabled": True}
    )
    await db.commit()


def _snapshot(*, approved: bool = True, chat_enabled: bool = True):
    entry = cloud.CloudModel(
        model_id=CLOUD_MODEL,
        display_name="Qwen 3.8 27B",
        kind="chat",
        context_window=131_072,
        approved=approved,
        chat_enabled=chat_enabled,
        review_enabled=True,
        ready=approved and chat_enabled,
        reason_code="ready" if approved else "not_approved",
    )
    return cloud.CloudSnapshot(
        enabled=True, configured=True, reachable=True,
        catalog_ids=(CLOUD_MODEL,), models=[entry],
    )


def _patch_cloud(monkeypatch, *, approved: bool = True, chat_enabled: bool = True):
    """Let the real Cloud gate run, but never touch the network."""
    snapshot = _snapshot(approved=approved, chat_enabled=chat_enabled)

    async def fake_enabled(_db):
        return True

    async def fake_snapshot(_db, **_kwargs):
        return snapshot

    async def never_local(*_args, **_kwargs):
        raise AssertionError("a kLLM Cloud model must never reach the local kLLM gateway")

    monkeypatch.setattr(config_module.settings, "KLLM_CLOUD_ENABLED", True, raising=False)
    monkeypatch.setattr(
        config_module.settings, "KLLM_CLOUD_BASE_URL", "https://relay.example.com", raising=False
    )
    monkeypatch.setattr(cloud, "is_configured", lambda: True)
    monkeypatch.setattr(cloud, "is_enabled", fake_enabled)
    monkeypatch.setattr(cloud, "get_snapshot", fake_snapshot)
    monkeypatch.setattr(llm_service, "stream_managed_completion", never_local)
    monkeypatch.setattr(llm_service, "complete_managed", never_local)
    monkeypatch.setattr(kllm_service, "ensure_model_ready", never_local)
    return snapshot


def _patch_dispatch(monkeypatch, captured: dict) -> None:
    """Record the model handed to generation and release the real claim."""

    async def fake_generate(db, conversation, user_id, claim_id, **kwargs):
        captured.setdefault("models", []).append(kwargs["model"])
        captured.setdefault("providers", []).append(
            "kllm-cloud" if cloud.is_cloud_key(kwargs["model"]) else "kllm"
        )
        await persistent_chat_service.release_claim(
            db, user_id, conversation.id, claim_id
        )
        return JSONResponse({"ok": True})

    async def no_limits(*_args, **_kwargs):
        return SimpleNamespace(lease_id="test-lease", user_id="test", chat_id=None)

    async def noop(*_args, **_kwargs):
        return None

    monkeypatch.setattr(persistent_endpoint, "_generate", fake_generate)
    monkeypatch.setattr(persistent_endpoint, "enforce_chat_limits", no_limits)
    monkeypatch.setattr(persistent_endpoint, "release_chat_lease", noop)


def _new_conversation(client, model: str) -> dict:
    created = client.post(CONVERSATIONS, json={"title": "routing", "model": model})
    assert created.status_code == 201, created.text
    return created.json()


def _send(client, conversation_id: str, content: str, model: str) -> dict:
    response = client.post(
        f"{CONVERSATIONS}/{conversation_id}/messages",
        json={"model": model, "content": content},
    )
    assert response.status_code == 200, response.text
    return response.json()


async def _stored_messages(db, conversation_id: str):
    return (await db.execute(
        select(ChatMessage)
        .where(ChatMessage.conversation_id == uuid.UUID(conversation_id))
        .order_by(ChatMessage.position)
    )).scalars().all()


async def test_prepare_model_keeps_the_cloud_namespace(client, test_db, monkeypatch):
    _patch_cloud(monkeypatch)
    canonical, provider, context, _max_tokens, window = await persistent_endpoint._prepare_model(
        test_db, CLOUD_KEY, None, [{"role": "user", "content": "hi"}], None,
    )
    assert canonical == CLOUD_KEY
    assert provider == "kllm-cloud"
    assert context == [{"role": "user", "content": "hi"}]
    assert window == 131_072
    # Only the transport boundary strips the namespace.
    assert cloud.model_id_from_key(canonical) == CLOUD_MODEL


async def test_first_cloud_turn_persists_and_dispatches_the_namespaced_key(client, test_db, monkeypatch):
    await _enable_persistent(test_db)
    _patch_cloud(monkeypatch)
    captured: dict = {}
    _patch_dispatch(monkeypatch, captured)
    conversation = _new_conversation(client, CLOUD_KEY)
    conversation_id = conversation["id"]

    assert _send(client, conversation_id, "hello", CLOUD_KEY) == {"ok": True}
    assert captured["models"] == [CLOUD_KEY]
    assert captured["providers"] == ["kllm-cloud"]

    row = await test_db.get(ChatConversation, uuid.UUID(conversation_id))
    await test_db.refresh(row)
    assert row.model == CLOUD_KEY
    messages = await _stored_messages(test_db, conversation_id)
    assert [message.model for message in messages] == [CLOUD_KEY]


async def test_follow_up_reuses_the_persisted_namespaced_key(client, test_db, monkeypatch):
    await _enable_persistent(test_db)
    _patch_cloud(monkeypatch)
    captured: dict = {}
    _patch_dispatch(monkeypatch, captured)
    conversation = _new_conversation(client, CLOUD_KEY)
    conversation_id = conversation["id"]
    _send(client, conversation_id, "first", CLOUD_KEY)

    persisted = client.get(f"{CONVERSATIONS}/{conversation_id}").json()["model"]
    assert persisted == CLOUD_KEY
    _send(client, conversation_id, "second", persisted)

    assert captured["models"] == [CLOUD_KEY, CLOUD_KEY]
    assert captured["providers"] == ["kllm-cloud", "kllm-cloud"]
    messages = await _stored_messages(test_db, conversation_id)
    assert [message.model for message in messages] == [CLOUD_KEY, CLOUD_KEY]


async def test_edit_inherits_the_cloud_identity_without_a_model_override(client, test_db, monkeypatch):
    await _enable_persistent(test_db)
    _patch_cloud(monkeypatch)
    captured: dict = {}
    _patch_dispatch(monkeypatch, captured)
    conversation = _new_conversation(client, CLOUD_KEY)
    conversation_id = conversation["id"]
    _send(client, conversation_id, "original", CLOUD_KEY)
    user_message = (await _stored_messages(test_db, conversation_id))[0]

    response = client.put(
        f"{CONVERSATIONS}/{conversation_id}/messages/{user_message.id}",
        json={"content": "edited"},
    )
    assert response.status_code == 200, response.text
    assert captured["models"] == [CLOUD_KEY, CLOUD_KEY]
    assert captured["providers"] == ["kllm-cloud", "kllm-cloud"]
    messages = await _stored_messages(test_db, conversation_id)
    assert [(message.role, message.content) for message in messages] == [
        ("user", "edited")
    ]
    assert messages[0].model == CLOUD_KEY


async def test_regenerate_inherits_the_cloud_identity_without_a_model_override(client, test_db, monkeypatch):
    await _enable_persistent(test_db)
    _patch_cloud(monkeypatch)
    captured: dict = {}
    _patch_dispatch(monkeypatch, captured)
    conversation = _new_conversation(client, CLOUD_KEY)
    conversation_id = conversation["id"]
    _send(client, conversation_id, "prompt", CLOUD_KEY)
    # A real regenerate targets a stored assistant message; seed one directly
    # so the test never depends on the streaming writer.
    stored = ChatMessage(
        conversation_id=uuid.UUID(conversation_id),
        position=2,
        role="assistant",
        content="previous answer",
        content_bytes=len("previous answer"),
        model=CLOUD_KEY,
        status="complete",
    )
    test_db.add(stored)
    await test_db.commit()

    response = client.post(
        f"{CONVERSATIONS}/{conversation_id}/messages/{stored.id}/regenerate",
        json={},
    )
    assert response.status_code == 200, response.text
    assert captured["models"] == [CLOUD_KEY, CLOUD_KEY]
    assert captured["providers"] == ["kllm-cloud", "kllm-cloud"]
    messages = await _stored_messages(test_db, conversation_id)
    assert [message.model for message in messages] == [CLOUD_KEY]


async def test_provider_mismatch_is_still_rejected_for_cloud_keys(client, test_db, monkeypatch):
    _patch_cloud(monkeypatch)
    with pytest.raises(HTTPException) as rejected:
        await persistent_endpoint._prepare_model(
            test_db, CLOUD_KEY, "kllm", [{"role": "user", "content": "hi"}], None,
        )
    assert rejected.value.status_code == 400
    assert "does not match" in rejected.value.detail


async def test_unapproved_cloud_model_is_rejected_before_any_dispatch(client, test_db, monkeypatch):
    await _enable_persistent(test_db)
    _patch_cloud(monkeypatch, approved=False)
    captured: dict = {}
    _patch_dispatch(monkeypatch, captured)
    conversation = _new_conversation(client, CLOUD_KEY)
    conversation_id = conversation["id"]

    response = client.post(
        f"{CONVERSATIONS}/{conversation_id}/messages",
        json={"model": CLOUD_KEY, "content": "hello"},
    )
    assert response.status_code == 404, response.text
    assert response.json()["detail"]["code"] == "not_approved"
    assert captured == {}
    assert await _stored_messages(test_db, conversation_id) == []


async def test_chat_disabled_cloud_model_is_rejected_before_any_dispatch(client, test_db, monkeypatch):
    await _enable_persistent(test_db)
    _patch_cloud(monkeypatch, chat_enabled=False)
    captured: dict = {}
    _patch_dispatch(monkeypatch, captured)
    conversation = _new_conversation(client, CLOUD_KEY)
    conversation_id = conversation["id"]

    response = client.post(
        f"{CONVERSATIONS}/{conversation_id}/messages",
        json={"model": CLOUD_KEY, "content": "hello"},
    )
    assert response.status_code == 404, response.text
    assert response.json()["detail"]["code"] == "chat_not_enabled"
    assert captured == {}


async def test_local_kllm_turn_is_unchanged(client, test_db, monkeypatch):
    await _enable_persistent(test_db)
    _patch_cloud(monkeypatch)

    async def fake_enabled(_db):
        return True

    async def fake_ready(_db, model, **_kwargs):
        return SimpleNamespace(context_window=32_768, model_id=model)

    monkeypatch.setattr(kllm_service, "is_enabled", fake_enabled)
    monkeypatch.setattr(kllm_service, "ensure_model_ready", fake_ready)
    captured: dict = {}
    _patch_dispatch(monkeypatch, captured)
    conversation = _new_conversation(client, LOCAL_MODEL)
    conversation_id = conversation["id"]

    _send(client, conversation_id, "hello", LOCAL_MODEL)
    assert captured["models"] == [LOCAL_MODEL]
    assert captured["providers"] == ["kllm"]
    messages = await _stored_messages(test_db, conversation_id)
    assert [message.model for message in messages] == [LOCAL_MODEL]

