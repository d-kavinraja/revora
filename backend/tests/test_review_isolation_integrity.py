"""Regression tests for repository isolation and retrieval cache integrity."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.retrieval.models import RetrievalConfig, RetrievalResult, RetrievedContext
from app.retrieval.retrievers.documentation_retriever import DocumentationRetriever
from app.retrieval.retrievers.file_reader import read_repo_file


def test_read_repo_file_rejects_traversal_and_absolute_paths(tmp_path):
    outside = tmp_path / "outside.txt"
    outside.write_text("secret", encoding="utf-8")
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "main.py").write_text("print('ok')\n", encoding="utf-8")

    assert read_repo_file(str(repo), "main.py") is not None
    assert read_repo_file(str(repo), "../outside.txt") is None
    assert read_repo_file(str(repo), str(outside)) is None
    assert read_repo_file(str(repo), "/etc/passwd") is None


@pytest.mark.asyncio
async def test_documentation_retriever_does_not_walk_changed_paths_outside_repo(tmp_path):
    (tmp_path / "README.md").write_text("repo docs", encoding="utf-8")
    outside_dir = tmp_path.parent / "outside-docs-dir"
    outside_dir.mkdir(exist_ok=True)
    (outside_dir / "README.md").write_text("outside secret", encoding="utf-8")

    # A crafted diff path that tries to escape the repository root.
    ctx = SimpleNamespace(
        _index=None,
        _repo_path=str(tmp_path),
        _changed_file_paths=["../../outside-docs-dir/x.py"],
    )
    contexts = await DocumentationRetriever().retrieve(RetrievalConfig(), ctx)
    text = "\n".join(c.content for c in contexts)
    assert "outside secret" not in text


def test_retrieval_cache_roundtrip_preserves_all_buckets_and_full_content():
    content = "x" * 2000
    result = RetrievalResult(
        changed_files=[
            RetrievedContext(
                file_path="src/main.py",
                content=content,
                relevance_score=0.9,
                source="changed_file",
                rank_position=2,
            )
        ],
        related_files=[
            RetrievedContext("src/helper.py", "helper", 0.5, "import_graph")
        ],
        api_endpoints=[RetrievedContext("api.py", "endpoint", 0.4, "api")],
        budget_limit=16000,
    )
    restored = RetrievalResult.from_cache_dict(result.to_cache_dict())
    assert restored.changed_files[0].content == content
    assert restored.changed_files[0].file_path == "src/main.py"
    assert restored.related_files[0].file_path == "src/helper.py"
    assert restored.api_endpoints[0].file_path == "api.py"
    assert restored.cache_hit is True


@pytest.mark.asyncio
async def test_verification_endpoint_falls_back_to_persisted_rows(test_db, monkeypatch):
    import uuid
    from unittest.mock import AsyncMock

    import app.api.v1.endpoints.verification as verification_endpoint
    from app.models.review import Review
    from app.models.verification import VerificationResultModel

    review_id = uuid.uuid4()
    test_db.add(Review(id=review_id, source="github", status="completed"))
    await test_db.flush()
    test_db.add(
        VerificationResultModel(
            review_id=review_id,
            finding_id="persisted-1",
            file_path="app.py",
            line_number=2,
            category="BUG",
            severity="HIGH",
            title="Persisted bug",
            description="Bug stored in DB",
            is_verified=True,
            confidence_score=0.8,
        )
    )
    await test_db.commit()

    class _Session:
        async def __aenter__(self):
            return test_db

        async def __aexit__(self, *args):
            return False

    monkeypatch.setattr(verification_endpoint, "AsyncSessionLocal", _Session)
    monkeypatch.setattr(
        verification_endpoint.verification_cache,
        "get_verification_result",
        AsyncMock(return_value=None),
    )
    payload = await verification_endpoint._get_verification_payload(review_id)
    assert payload is not None
    assert payload["findings"][0]["title"] == "Persisted bug"
    assert payload["verified_count"] == 1
    assert payload["source"] == "persisted"


@pytest.mark.asyncio
async def test_stale_worker_cancel_does_not_cancel_replacement_execution(test_db, monkeypatch):
    import uuid
    from types import SimpleNamespace

    from app.models.execution import ReviewExecution
    from app.models.review import Review
    from app.queue import worker

    review_id = uuid.uuid4()
    review = Review(id=review_id, source="github", status="running")
    test_db.add(review)
    await test_db.flush()
    test_db.add_all(
        [
            ReviewExecution(
                review_id=review_id,
                execution_number=1,
                trigger="opened",
                source="github",
                status="completed",
                commit_sha="a" * 40,
            ),
            ReviewExecution(
                review_id=review_id,
                execution_number=2,
                trigger="synchronize",
                source="github",
                status="running",
                commit_sha="b" * 40,
            ),
        ]
    )
    await test_db.commit()

    class _Session:
        async def __aenter__(self):
            return test_db

        async def __aexit__(self, *args):
            return False

    monkeypatch.setattr(worker, "AsyncSessionLocal", _Session)
    old_job = SimpleNamespace(
        payload={"_lifecycle": {"new_review_id": str(review_id)}},
        head_sha="a" * 40,
        delivery_id=None,
    )
    await worker.mark_review_cancelled(old_job)
    await test_db.refresh(review)
    assert review.status == "running"


@pytest.mark.asyncio
async def test_github_client_retries_transient_503_once(monkeypatch):
    import asyncio

    import httpx

    from app.github.client import GitHubClient

    calls = {"n": 0}

    class FakeResponse:
        def __init__(self, status):
            self.status_code = status
            self.headers = {}

        def raise_for_status(self):
            if self.status_code >= 400:
                raise httpx.HTTPStatusError(
                    "error", request=httpx.Request("GET", "https://example.test"), response=self
                )

        def json(self):
            return {"head": {"sha": "a" * 40}}

    class FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def request(self, method, url, **kwargs):
            calls["n"] += 1
            return FakeResponse(503 if calls["n"] == 1 else 200)

    async def no_sleep(*args, **kwargs):
        return None

    monkeypatch.setattr("app.github.client.httpx.AsyncClient", FakeAsyncClient)
    monkeypatch.setattr(asyncio, "sleep", no_sleep)
    client = GitHubClient()
    response = await client._request_with_retry(
        "GET", "https://example.test/prs/1", headers={}
    )
    assert response.status_code == 200
    assert calls["n"] == 2
