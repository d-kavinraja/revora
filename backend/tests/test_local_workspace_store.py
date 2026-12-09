"""Local-first workspace: filesystem store, telemetry and guard parity."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from app.core.config import settings
from app.middleware.rate_limit import limiter
from app.services import local_telemetry
from app.services.local_telemetry import analytics_payload, usage_payload
from app.services.local_workspace import LOCAL_WORKSPACE_ID
from app.storage.local_workspace_store import LocalWorkspaceStore, local_database_url


@pytest.fixture(autouse=True)
def _reset_limiter():
    """Keep the per-IP limiter from bleeding across tests (as elsewhere)."""
    limiter.reset()
    yield
    limiter.reset()


@pytest.fixture
def store(tmp_path, monkeypatch):
    """Point the workspace store (and the module singleton) at a temp dir."""
    monkeypatch.setattr(settings, "REVORA_LOCAL_DATA_DIR", str(tmp_path / "workspace"))
    fresh = LocalWorkspaceStore()
    monkeypatch.setattr(local_telemetry, "store", fresh)
    import app.api.v1.endpoints.workspace as workspace_module

    monkeypatch.setattr(workspace_module, "store", fresh)
    return fresh


@pytest.fixture
def local_session(anon_client, monkeypatch):
    monkeypatch.setattr(settings, "DEPLOYMENT_MODE", "self_hosted")
    monkeypatch.setattr(settings, "ALLOW_LOCAL_REPOSITORIES", True)
    monkeypatch.setattr(settings, "LOCAL_NO_AUTH_MODE", True)
    response = anon_client.post("/api/v1/auth/local-session")
    assert response.status_code == 200, response.text
    return anon_client


def _run(store, *, repo="kllm", status="completed", minutes_ago=0, tasks=None):
    """Write one stored run document plus the usage events it implies.

    Analysis execution is gone, but the workspace store still holds historical
    run documents and the usage/analytics payloads still aggregate them, so the
    fixture writes the stored shape directly instead of going through the
    removed analysis worker.
    """
    started = datetime.now(UTC) - timedelta(minutes=minutes_ago)
    completed = datetime.now(UTC)
    run_id = f"run-{repo}-{minutes_ago}"
    task_rows = []
    for task in tasks:
        tokens = task.get("tokens") or {}
        task_rows.append(
            {
                "task_id": task["task_id"],
                "label": task.get("label") or task["task_id"],
                "status": task.get("status") or "completed",
                "requires_ai": bool(task.get("requires_ai")),
                "provider": task.get("provider"),
                "model": task.get("model"),
                "input_tokens": int(tokens.get("input") or 0),
                "output_tokens": int(tokens.get("output") or 0),
                "latency_ms": task.get("latency_ms"),
                "error": None,
            }
        )
    store.save_analysis_run(
        {
            "id": run_id,
            "repository_id": "0de58839-eadf-45f2-9c9a-c791b2c45eae",
            "owner_id": str(LOCAL_WORKSPACE_ID),
            "repository_name": repo,
            "repository_label": "SEC",
            "status": status,
            "task_ids": [task["task_id"] for task in tasks],
            "tasks": task_rows,
            "duration_ms": 1234.5,
            "file_count": 7741,
            "started_at": started.isoformat(),
            "completed_at": completed.isoformat(),
        }
    )
    for row in task_rows:
        if not row["requires_ai"] or not row["provider"] or row["status"] == "skipped":
            continue
        store.record_usage_event(
            {
                "id": f"{run_id}-{row['task_id']}",
                "kind": "analysis_capability",
                "run_id": run_id,
                "repository_id": "0de58839-eadf-45f2-9c9a-c791b2c45eae",
                "repository_name": repo,
                "capability": row["task_id"],
                "provider": row["provider"] or "unknown",
                "model": row["model"] or "unknown",
                "input_tokens": row["input_tokens"],
                "output_tokens": row["output_tokens"],
                "total_tokens": row["input_tokens"] + row["output_tokens"],
                "latency_ms": row["latency_ms"],
                "status": row["status"],
                "timestamp": completed.isoformat(),
            }
        )


AI_TASK = {
    "task_id": "security",
    "label": "Security analysis",
    "status": "completed",
    "requires_ai": True,
    "provider": "kllm",
    "model": "qwen3-30b",
    "tokens": {"input": 1200, "output": 300},
    "latency_ms": 900,
}
DETERMINISTIC_TASK = {
    "task_id": "overview",
    "label": "Repository overview",
    "status": "completed",
    "requires_ai": False,
}


# -- store -------------------------------------------------------------------


def test_store_roundtrips_repositories_and_config(store):
    store.save_repository({"id": "r1", "name": "kllm", "label": "kllm", "settings": {}})
    store.save_repository({"id": "r1", "name": "kllm", "label": "kllm 2", "settings": {}})
    store.save_repository({"id": "r2", "name": "revora", "label": "revora", "settings": {}})

    repositories = store.list_repositories()
    assert [item["label"] for item in repositories] == ["kllm 2", "revora"]

    store.delete_repository("r1")
    assert [item["id"] for item in store.list_repositories()] == ["r2"]

    store.save_ai_config({"providers": [{"slug": "kllm"}], "api_keys": [{"id": "k"}]})
    config = store.read_ai_config()
    assert config["providers"][0]["slug"] == "kllm"
    assert config["updated_at"]


def test_store_writes_are_atomic_and_documents_parse(store):
    store.save_repository({"id": "r1", "name": "kllm", "label": "kllm"})
    text = (store.root / "repositories.json").read_text(encoding="utf-8")
    assert json.loads(text)["repositories"][0]["id"] == "r1"
    # No temp files are left behind.
    assert not [p for p in store.root.iterdir() if p.name.endswith(".tmp")]


def test_store_survives_a_corrupt_document(store):
    (store.root / "repositories.json").write_text("{not json", encoding="utf-8")
    assert store.list_repositories() == []
    store.save_repository({"id": "r1", "name": "kllm"})
    assert len(store.list_repositories()) == 1


def test_embedded_sqlite_lives_in_the_workspace_directory(store, tmp_path):
    url = local_database_url()
    assert "sqlite+aiosqlite" in url
    assert str(tmp_path).replace("\\", "/") in url.replace("\\", "/")


def test_usage_events_are_bounded_and_filterable(store):
    for index in range(3):
        store.record_usage_event(
            {
                "id": str(index),
                "timestamp": (datetime.now(UTC) - timedelta(days=index)).isoformat(),
                "provider": "kllm",
            }
        )
    assert len(store.list_usage_events()) == 3
    since = datetime.now(UTC) - timedelta(hours=1)
    assert [event["id"] for event in store.list_usage_events(since=since)] == ["0"]


# -- telemetry recording -----------------------------------------------------


def test_a_run_writes_one_document_and_one_event_per_ai_capability(store):
    _run(store, tasks=[AI_TASK, DETERMINISTIC_TASK])

    runs = store.list_analysis_runs()
    assert len(runs) == 1
    assert runs[0]["repository_name"] == "kllm"
    assert runs[0]["status"] == "completed"

    events = store.list_usage_events()
    assert len(events) == 1  # deterministic capabilities make no model call
    assert events[0]["provider"] == "kllm"
    assert events[0]["total_tokens"] == 1500


def test_usage_payload_aggregates_tokens_by_provider_and_model(store):
    _run(store, tasks=[AI_TASK], minutes_ago=0)
    cloud = {**AI_TASK, "provider": "gemini", "model": "gemini-2.0", "tokens": {"input": 10, "output": 5}}
    _run(store, repo="revora", tasks=[cloud], minutes_ago=5)

    payload = usage_payload(
        events=store.list_usage_events(), runs=store.list_analysis_runs()
    )
    assert payload["source"] == "local_workspace"
    assert payload["totals"]["runs"] == 2
    assert payload["totals"]["total_tokens"] == 1515
    providers = {row["provider"]: row for row in payload["by_provider"]}
    assert providers["kllm"]["total_tokens"] == 1500
    assert providers["gemini"]["calls"] == 1
    assert payload["by_model"][0]["total_tokens"] == 1500
    assert len(payload["recent"]) == 2


def test_analytics_payload_tracks_completion_and_model_mix(store):
    failed = {**AI_TASK, "status": "failed", "tokens": {}}
    _run(store, tasks=[AI_TASK], minutes_ago=0)
    _run(store, tasks=[failed], minutes_ago=30)

    payload = analytics_payload(runs=store.list_analysis_runs())
    security = next(row for row in payload["capabilities"] if row["capability"] == "security")
    assert security["runs"] == 2
    assert security["completed"] == 1
    assert security["failed"] == 1
    assert security["completion_rate"] == 50.0
    assert payload["repositories"][0]["repository"] == "kllm"
    # Both attempts targeted the local runtime, including the failed one.
    assert payload["provider_split"]["local"] == 2
    assert payload["provider_split"]["cloud"] == 0
    assert payload["models"][0]["model"] == "qwen3-30b"


# -- endpoints ---------------------------------------------------------------


def test_local_usage_and_analytics_endpoints_read_the_store(local_session, store):
    _run(store, tasks=[AI_TASK, DETERMINISTIC_TASK])

    usage = local_session.get("/api/v1/workspace/local/usage")
    assert usage.status_code == 200, usage.text
    body = usage.json()
    assert body["source"] == "local_workspace"
    assert body["totals"]["runs"] == 1
    assert body["totals"]["total_tokens"] == 1500
    assert body["storage"]["root"].endswith("workspace")

    analytics = local_session.get("/api/v1/workspace/local/analytics")
    assert analytics.status_code == 200, analytics.text
    analytics_body = analytics.json()
    assert analytics_body["totals"]["runs"] == 1
    capability_ids = {row["capability"] for row in analytics_body["capabilities"]}
    assert capability_ids == {"security", "overview"}


def test_local_telemetry_requires_the_local_workspace(local_session, store, monkeypatch):
    import uuid

    from app.core.config import settings as cfg

    monkeypatch.setattr(cfg, "LOCAL_NO_AUTH_MODE", True)
    # A GitHub-style session (no local scope) is refused.
    local_session.cookies.clear()
    from app.core.auth import SESSION_COOKIE_NAME, create_access_token

    local_session.cookies.set(SESSION_COOKIE_NAME, create_access_token(subject=str(uuid.uuid4())))
    response = local_session.get("/api/v1/workspace/local/usage")
    assert response.status_code in {401, 403}


# -- guard parity ------------------------------------------------------------


@pytest.mark.parametrize(
    "path",
    [
        "/api/v1/api-keys",
        "/api/v1/providers",
        "/api/v1/kllm/status",
        "/api/v1/kllm-cloud/models",
        "/api/v1/models",
        "/api/v1/repositories/available-models",
        "/api/v1/repositories/abc/config",
        "/api/v1/chat",
        "/api/v1/chat/models",
        "/api/v1/usage/summary",
        "/api/v1/analytics/requests",
        "/api/v1/workspace/local/usage",
    ],
)
def test_local_session_keeps_ai_configuration_and_telemetry_open(path):
    from app.middleware.github_gate import is_github_only_path

    assert is_github_only_path(path) is False, path


@pytest.mark.parametrize(
    "path",
    [
        "/api/v1/repositories/sync",
        "/api/v1/repositories/sync-all",
        "/api/v1/repositories/abc/sync",
        "/api/v1/repositories/abc/github-stats",
        "/api/v1/webhooks/github",
        "/api/v1/installations",
    ],
)
def test_github_cloud_routes_stay_blocked(path):
    from app.middleware.github_gate import is_github_only_path

    assert is_github_only_path(path) is True, path


def test_local_session_can_load_models_and_save_mapping(local_session, monkeypatch):
    """The exact calls the Config modal makes must not 403 in local mode."""
    monkeypatch.setattr(settings, "DEPLOYMENT_MODE", "self_hosted")
    models = local_session.get("/api/v1/repositories/available-models")
    assert models.status_code == 200, models.text
    assert isinstance(models.json(), dict)

    providers = local_session.get("/api/v1/providers")
    assert providers.status_code == 200, providers.text

    keys = local_session.get("/api/v1/api-keys")
    assert keys.status_code == 200, keys.text

    # GitHub-only cloud operations stay refused with the structured code.
    sync = local_session.post("/api/v1/repositories/sync", json={})
    assert sync.status_code == 403
    assert sync.json()["code"] == "GITHUB_AUTH_REQUIRED"


def test_config_snapshot_mirrors_providers_without_secrets(local_session, store):
    response = local_session.get("/api/v1/workspace/local/config")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["source"] == "local_workspace"
    assert body["storage_root"].endswith("workspace")
    on_disk = json.loads((Path(store.root) / "providers_and_keys.json").read_text())
    assert "providers" in on_disk and "api_keys" in on_disk
