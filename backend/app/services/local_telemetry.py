"""Telemetry for the local workspace.

Every number shown on the local Usage and Analytics pages comes from here, and
every number here comes from a run that actually happened on this machine: the
analysis service writes one ``analysis_runs/<id>.json`` document plus one usage
event per model call. Nothing is synthesised.
"""

from __future__ import annotations

from collections import Counter
from datetime import UTC, datetime
from typing import Any

from app.storage.local_workspace_store import store

#: Providers whose calls never leave the machine / a self-hosted runtime.
LOCAL_PROVIDERS = {"kllm", "ollama", "local"}


def _parse_iso(value: Any) -> datetime | None:
    try:
        moment = datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def snapshot_config(providers: list[dict[str, Any]], api_keys: list[dict[str, Any]], repo_count: int) -> None:
    """Mirror the AI configuration (keys already masked, never raw secrets)."""
    try:
        store.save_ai_config(
            {
                "providers": providers,
                "api_keys": api_keys,
                "repository_count": repo_count,
            }
        )
    except OSError:
        pass


def usage_payload(
    *,
    events: list[dict[str, Any]],
    runs: list[dict[str, Any]],
) -> dict[str, Any]:
    """Aggregate usage events into the shape the local Usage page renders."""
    by_provider: dict[str, dict[str, Any]] = {}
    by_model: dict[str, dict[str, Any]] = {}
    total_input = total_output = 0

    for event in events:
        provider = str(event.get("provider") or "unknown")
        model = str(event.get("model") or "unknown")
        input_tokens = int(event.get("input_tokens") or 0)
        output_tokens = int(event.get("output_tokens") or 0)
        total_input += input_tokens
        total_output += output_tokens

        provider_row = by_provider.setdefault(
            provider,
            {
                "provider": provider,
                "calls": 0,
                "input_tokens": 0,
                "output_tokens": 0,
                "total_tokens": 0,
                "local": provider in LOCAL_PROVIDERS,
            },
        )
        provider_row["calls"] += 1
        provider_row["input_tokens"] += input_tokens
        provider_row["output_tokens"] += output_tokens
        provider_row["total_tokens"] += input_tokens + output_tokens

        model_row = by_model.setdefault(
            model,
            {
                "model": model,
                "provider": provider,
                "calls": 0,
                "input_tokens": 0,
                "output_tokens": 0,
                "total_tokens": 0,
            },
        )
        model_row["calls"] += 1
        model_row["input_tokens"] += input_tokens
        model_row["output_tokens"] += output_tokens
        model_row["total_tokens"] += input_tokens + output_tokens

    recent = [
        {
            "id": event.get("id"),
            "timestamp": event.get("timestamp"),
            "repository": event.get("repository_name"),
            "capability": event.get("capability"),
            "provider": event.get("provider"),
            "model": event.get("model"),
            "total_tokens": int(event.get("total_tokens") or 0),
            "latency_ms": event.get("latency_ms"),
            "status": event.get("status"),
        }
        for event in events[:50]
    ]

    completed_runs = [run for run in runs if run.get("status") == "completed"]
    return {
        "source": "local_workspace",
        "totals": {
            "runs": len(runs),
            "completed_runs": len(completed_runs),
            "capability_calls": len(events),
            "input_tokens": total_input,
            "output_tokens": total_output,
            "total_tokens": total_input + total_output,
            "avg_run_ms": round(
                sum(float(run.get("duration_ms") or 0) for run in runs) / len(runs), 1
            )
            if runs
            else 0.0,
        },
        "by_provider": sorted(by_provider.values(), key=lambda row: -row["total_tokens"]),
        "by_model": sorted(by_model.values(), key=lambda row: -row["total_tokens"]),
        "recent": recent,
    }


def analytics_payload(*, runs: list[dict[str, Any]]) -> dict[str, Any]:
    """Aggregate analysis runs into the shape the local Analytics page renders."""
    capability_stats: dict[str, dict[str, Any]] = {}
    repository_stats: dict[str, dict[str, Any]] = {}
    model_usage: Counter[str] = Counter()
    provider_split = {"local": 0, "cloud": 0}
    trend: dict[str, dict[str, Any]] = {}

    for run in runs:
        repo_name = str(run.get("repository_name") or "repository")
        duration = float(run.get("duration_ms") or 0)
        tasks = run.get("tasks") if isinstance(run.get("tasks"), list) else []

        repo_row = repository_stats.setdefault(
            repo_name,
            {"repository": repo_name, "runs": 0, "total_duration_ms": 0.0, "capabilities": 0},
        )
        repo_row["runs"] += 1
        repo_row["total_duration_ms"] += duration
        repo_row["capabilities"] += len(tasks)

        day = str(run.get("started_at") or "")[:10] or "unknown"
        trend_row = trend.setdefault(day, {"date": day, "runs": 0, "capabilities": 0, "completed": 0})
        trend_row["runs"] += 1
        trend_row["capabilities"] += len(tasks)
        if run.get("status") == "completed":
            trend_row["completed"] += 1

        for task in tasks:
            if not isinstance(task, dict):
                continue
            task_id = str(task.get("task_id") or "unknown")
            row = capability_stats.setdefault(
                task_id,
                {
                    "capability": task_id,
                    "label": task.get("label") or task_id,
                    "runs": 0,
                    "completed": 0,
                    "failed": 0,
                    "skipped": 0,
                },
            )
            row["runs"] += 1
            status = str(task.get("status") or "")
            if status in {"completed", "completed_limited"}:
                row["completed"] += 1
            elif status == "skipped":
                row["skipped"] += 1
            else:
                row["failed"] += 1

            model = task.get("model")
            provider = str(task.get("provider") or "")
            if model:
                model_usage[str(model)] += 1
            if task.get("requires_ai") and provider and status != "skipped":
                if provider in LOCAL_PROVIDERS:
                    provider_split["local"] += 1
                else:
                    provider_split["cloud"] += 1

    capabilities = sorted(capability_stats.values(), key=lambda row: -row["runs"])
    for row in capabilities:
        row["completion_rate"] = (
            round((row["completed"] / row["runs"]) * 100, 1) if row["runs"] else 0.0
        )

    repositories = sorted(repository_stats.values(), key=lambda row: -row["runs"])
    for row in repositories:
        row["avg_duration_ms"] = (
            round(row["total_duration_ms"] / row["runs"], 1) if row["runs"] else 0.0
        )

    return {
        "source": "local_workspace",
        "totals": {
            "runs": len(runs),
            "repositories": len(repositories),
            "capabilities": sum(row["runs"] for row in capabilities),
        },
        "trend": sorted(trend.values(), key=lambda row: row["date"]),
        "capabilities": capabilities,
        "repositories": repositories,
        "models": [
            {"model": model, "calls": calls} for model, calls in model_usage.most_common(10)
        ],
        "provider_split": provider_split,
    }