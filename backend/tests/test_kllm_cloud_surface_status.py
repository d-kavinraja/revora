"""Per-surface readiness for kLLM Cloud (F-08).

Chat and Reviews are independent gates. The status payload must expose both and
never infer one from the other.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from app.core import config as config_module
from app.services import kllm_cloud_catalog as catalog
from app.services import kllm_cloud_service as cloud

CHAT_MODEL = next(iter(catalog.CHAT_MODELS))
KEY = f"kllm-cloud:{CHAT_MODEL}"


def _snapshot(*, chat: bool, review: bool) -> cloud.CloudSnapshot:
    model = cloud.CloudModel(
        model_id=CHAT_MODEL,
        display_name="Cloud Chat Model",
        kind="chat",
        approved=True,
        chat_enabled=chat,
        review_enabled=review,
        ready=True,
        reason_code="ready",
        runtime_state="ready",
    )
    return cloud.CloudSnapshot(
        enabled=True,
        configured=True,
        reachable=True,
        generated_at=datetime.now(UTC),
        models=[model],
        counts={"advertised": 101, "approved": 1},
    )


@pytest.fixture(autouse=True)
def _settings(monkeypatch):
    monkeypatch.setattr(config_module.settings, "KLLM_CLOUD_ENABLED", True, raising=False)


def _status(client, monkeypatch, *, chat: bool, review: bool):
    snapshot = _snapshot(chat=chat, review=review)

    async def fake_snapshot(_db, **_kwargs):
        return snapshot

    monkeypatch.setattr(cloud, "get_snapshot", fake_snapshot)
    response = client.get("/api/v1/kllm-cloud/status")
    assert response.status_code == 200, response.text
    body = response.json()
    assert [model["key"] for model in body["models"]] == [KEY]
    return body["models"][0]


def test_chat_only_readiness_does_not_imply_review(client, monkeypatch):
    model = _status(client, monkeypatch, chat=True, review=False)
    assert model["chat_ready"] is True
    assert model["chat_reason_code"] == "ready"
    assert model["review_ready"] is False
    assert model["review_reason_code"] == "review_not_enabled"
    # Chat aliases remain accurate for older clients.
    assert model["ready"] is True and model["reason_code"] == "ready"


def test_review_only_readiness_does_not_imply_chat(client, monkeypatch):
    model = _status(client, monkeypatch, chat=False, review=True)
    assert model["chat_ready"] is False
    assert model["chat_reason_code"] == "chat_not_enabled"
    assert model["review_ready"] is True
    assert model["review_reason_code"] == "ready"
    assert model["ready"] is False and model["reason_code"] == "chat_not_enabled"


def test_both_surfaces_ready(client, monkeypatch):
    model = _status(client, monkeypatch, chat=True, review=True)
    assert model["chat_ready"] is True and model["review_ready"] is True
    assert model["chat_reason_code"] == "ready"
    assert model["review_reason_code"] == "ready"


def test_neither_surface_enabled(client, monkeypatch):
    model = _status(client, monkeypatch, chat=False, review=False)
    assert model["chat_ready"] is False and model["review_ready"] is False
    assert model["chat_reason_code"] == "chat_not_enabled"
    assert model["review_reason_code"] == "review_not_enabled"


def test_surface_readiness_prioritizes_global_reasons():
    snapshot = _snapshot(chat=True, review=True)
    row = snapshot.models[0]
    assert cloud.surface_readiness(snapshot, row, surface="chat") == (True, "ready")
    disabled = cloud.CloudModel(
        model_id=CHAT_MODEL,
        display_name="Disabled",
        kind="chat",
        approved=True,
        disabled=True,
        chat_enabled=True,
        review_enabled=True,
        ready=False,
        reason_code="model_disabled",
        runtime_state="ready",
    )
    assert cloud.surface_readiness(snapshot, disabled, surface="review") == (
        False,
        "model_disabled",
    )
    removed = cloud.CloudModel(
        model_id="gone-model",
        display_name="Gone",
        kind="chat",
        approved=True,
        available=False,
        chat_enabled=True,
        review_enabled=True,
        ready=False,
    )
    assert cloud.surface_readiness(snapshot, removed, surface="chat") == (
        False,
        "model_removed",
    )

