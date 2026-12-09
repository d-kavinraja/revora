"""End-to-end Local Review: local change set -> existing Review Engine.

These tests pin the architecture: a local review is an ordinary Review row
with no pull request, an immutable per-execution change-set snapshot, and the
same queued worker job a GitHub review uses.
"""

from __future__ import annotations

import subprocess
import uuid
from pathlib import Path

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.core.config import settings
from app.core.security import encryption_service
from app.models.execution import ReviewExecution
from app.models.github import Repository
from app.models.local_review import LocalReviewSnapshot
from app.models.review import Review
from app.queue import worker as worker_module
from app.queue.models import ReviewJob
from app.services import local_review_service as service_module
from app.services.local_review_service import LocalReviewError


def _git(repo_path, *args):
    return subprocess.run(
        ["git", "-C", str(repo_path), *args], capture_output=True, text=True,
        check=False,
    )


def _commit(repo_path, message):
    result = _git(
        repo_path,
        "-c",
        "user.email=t@example.com",
        "-c",
        "user.name=t",
        "commit",
        "-m",
        message,
    )
    assert result.returncode == 0, result.stderr


def _make_repo(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    assert _git(root, "init", "-b", "main", str(root)).returncode == 0
    (root / "app.py").write_text("print('hello')\n", encoding="utf-8")
    _git(root, "add", ".")
    _commit(root, "init")
    return root


async def _register(test_db, user, workspace: Path) -> Repository:
    repo = Repository(
        id=uuid.uuid4(),
        github_id=None,
        name=workspace.name,
        full_name=f"local/{workspace.name}",
        owner_id=user.id,
        source_kind="local_fs",
        local_path_encrypted=encryption_service.encrypt(str(workspace)),
        settings={},
        is_private=True,
    )
    test_db.add(repo)
    await test_db.commit()
    return repo


@pytest.fixture(autouse=True)
def _allowed_root(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "LOCAL_REPO_ROOTS", str(tmp_path), raising=False)
    yield


@pytest.mark.asyncio
async def test_preview_describes_change_set_without_creating_a_review(
    client, test_db, mock_user, tmp_path
):
    workspace = _make_repo(tmp_path / "demo")
    (workspace / "app.py").write_text("print('changed')\n", encoding="utf-8")
    repo = await _register(test_db, mock_user, workspace)

    response = client.get(
        f"/api/v1/repositories/local/{repo.id}/changes?base_ref=main"
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["changed_files"] == 1
    assert body["files"][0]["path"] == "app.py"
    assert body["by_source"] == {"committed": 0, "staged": 0, "unstaged": 1, "untracked": 0}

    reviews = (await test_db.execute(select(Review))).scalars().all()
    assert reviews == []


@pytest.mark.asyncio
async def test_start_creates_local_review_without_any_pull_request(
    client, test_db, mock_user, tmp_path
):
    workspace = _make_repo(tmp_path / "demo")
    (workspace / "app.py").write_text("print('changed')\n", encoding="utf-8")
    repo = await _register(test_db, mock_user, workspace)

    response = client.post(
        f"/api/v1/repositories/local/{repo.id}/reviews",
        json={"base_ref": "main", "title": "Local pass"},
    )

    assert response.status_code == 202, response.text
    created = response.json()
    review_id = uuid.UUID(created["review_id"])

    review = await test_db.get(Review, review_id)
    assert review is not None
    assert review.pr_id is None
    assert review.source == "local"
    assert review.repository_id == repo.id
    assert review.status == "queued"

    execution = (
        await test_db.execute(
            select(ReviewExecution).where(ReviewExecution.review_id == review_id)
        )
    ).scalars().one()
    assert execution.source == "local"
    assert execution.trigger == "local"
    assert execution.pr_number is None
    assert execution.base_branch == "main"

    snapshot = (
        await test_db.execute(
            select(LocalReviewSnapshot).where(
                LocalReviewSnapshot.execution_id == execution.id
            )
        )
    ).scalars().one()
    assert "print('changed')" in snapshot.plaintext_diff
    # The raw column must not carry repository text in clear.
    assert "print(" not in snapshot.diff_text
    assert snapshot.diff_text.startswith("fernet:v1:")
    assert snapshot.verify_digest() is True
    assert len(snapshot.diff_digest) == 64
    assert snapshot.changed_files == 1
    assert str(workspace) not in snapshot.diff_text

    job = (await test_db.execute(select(ReviewJob))).scalars().one()
    assert job.delivery_id == f"local-{execution.id}"
    assert job.payload["_local"]["review_id"] == str(review_id)


@pytest.mark.asyncio
async def test_second_start_is_rejected_while_a_review_is_active(
    client, test_db, mock_user, tmp_path
):
    workspace = _make_repo(tmp_path / "demo")
    (workspace / "app.py").write_text("print('changed')\n", encoding="utf-8")
    repo = await _register(test_db, mock_user, workspace)

    first = client.post(
        f"/api/v1/repositories/local/{repo.id}/reviews", json={"base_ref": "main"}
    )
    assert first.status_code == 202, first.text

    second = client.post(
        f"/api/v1/repositories/local/{repo.id}/reviews", json={"base_ref": "main"}
    )
    assert second.status_code == 409
    assert second.json()["detail"]["code"] == "review_in_progress"


@pytest.mark.asyncio
async def test_local_review_is_visible_to_its_owner_only(
    client, test_db, mock_user, tmp_path
):
    workspace = _make_repo(tmp_path / "demo")
    (workspace / "app.py").write_text("print('changed')\n", encoding="utf-8")
    repo = await _register(test_db, mock_user, workspace)
    created = client.post(
        f"/api/v1/repositories/local/{repo.id}/reviews", json={"base_ref": "main"}
    ).json()

    from app.api.v1.endpoints.reviews import _ensure_review_access

    listed = client.get("/api/v1/reviews")
    assert listed.status_code == 200, listed.text
    rows = listed.json()
    local_rows = [row for row in rows if row["id"] == created["review_id"]]
    assert local_rows, rows
    assert local_rows[0]["source"] == "local"
    assert local_rows[0]["pull_request"]["pr_number"] is None

    detail = client.get(f"/api/v1/reviews/{created['review_id']}")
    assert detail.status_code == 200, detail.text
    assert detail.json()["source"] == "local"
    assert detail.json()["local_changes"]["diff_digest"]

    changes = client.get(f"/api/v1/reviews/{created['review_id']}/local-changes")
    assert changes.status_code == 200, changes.text
    assert changes.json()["changed_files"] == 1
    # The API payload describes the change set without the host path or the
    # diff text: review prompts read the repository through the workspace, and
    # no local absolute path is ever persisted or served.
    assert str(workspace) not in changes.text
    assert "diff_text" not in changes.text
    assert "print('changed')" not in changes.text

    review = await test_db.get(Review, uuid.UUID(created["review_id"]))
    with pytest.raises(HTTPException) as excinfo:
        await _ensure_review_access(test_db, review.id, uuid.uuid4())
    assert excinfo.value.status_code == 404


@pytest.mark.asyncio
async def test_rerun_adds_an_execution_and_a_fresh_snapshot(
    client, test_db, mock_user, tmp_path
):
    workspace = _make_repo(tmp_path / "demo")
    (workspace / "app.py").write_text("print('first')\n", encoding="utf-8")
    repo = await _register(test_db, mock_user, workspace)
    created = client.post(
        f"/api/v1/repositories/local/{repo.id}/reviews", json={"base_ref": "main"}
    ).json()

    review = await test_db.get(Review, uuid.UUID(created["review_id"]))
    review.status = "completed"
    test_db.add(review)
    await test_db.commit()

    (workspace / "app.py").write_text("print('second')\n", encoding="utf-8")

    result = await service_module.local_review_service.rerun(
        test_db, mock_user, review
    )

    assert result["review_id"] == created["review_id"]
    assert result["execution_id"] != created["execution_id"]

    executions = (
        await test_db.execute(
            select(ReviewExecution).where(ReviewExecution.review_id == review.id)
        )
    ).scalars().all()
    assert len(executions) == 2

    snapshots = (
        await test_db.execute(
            select(LocalReviewSnapshot).where(
                LocalReviewSnapshot.review_id == review.id
            )
        )
    ).scalars().all()
    assert len(snapshots) == 2
    digests = {snapshot.diff_digest for snapshot in snapshots}
    assert len(digests) == 2


@pytest.mark.asyncio
async def test_rerun_refuses_a_github_review(test_db, mock_user):
    review = Review(pr_id=None, source="github", status="completed")
    test_db.add(review)
    await test_db.commit()

    with pytest.raises(LocalReviewError) as excinfo:
        await service_module.local_review_service.rerun(test_db, mock_user, review)

    assert excinfo.value.code == "not_local_review"


@pytest.mark.asyncio
async def test_worker_runs_the_existing_pipeline_on_the_local_workspace(
    client, test_db, mock_user, tmp_path, monkeypatch
):
    workspace = _make_repo(tmp_path / "demo")
    (workspace / "app.py").write_text("print('changed')\n", encoding="utf-8")
    repo = await _register(test_db, mock_user, workspace)
    created = client.post(
        f"/api/v1/repositories/local/{repo.id}/reviews", json={"base_ref": "main"}
    ).json()

    job = (await test_db.execute(select(ReviewJob))).scalars().one()
    row = (
        job.id,
        job.repo_id,
        job.pr_number,
        job.head_sha,
        job.delivery_id,
        job.payload,
    )

    class _Selection:
        is_resolved = True
        provider = "gemini"
        model = "gemini-2.5-pro"
        api_key_id = None
        source = "repository"
        error = None

    async def _fake_selection(db, execution, user_id, db_repo):
        return _Selection()

    captured: dict = {}

    async def _fake_execute(**kwargs):
        captured.update(kwargs)
        return {"status": "success"}

    class _SessionCtx:
        async def __aenter__(self):
            return test_db

        async def __aexit__(self, *exc_info):
            return False

    monkeypatch.setattr(worker_module, "AsyncSessionLocal", lambda: _SessionCtx())
    monkeypatch.setattr(worker_module, "_resolve_execution_selection", _fake_selection)
    monkeypatch.setattr(
        worker_module, "_record_kllm_readiness", lambda *a, **k: _noop()
    )
    monkeypatch.setattr(
        "app.pipeline.orchestrator.review_pipeline.execute", _fake_execute
    )

    ok = await worker_module._execute_local_review(row)

    assert ok is True
    assert captured["installation_id"] is None
    assert captured["pr_number"] is None
    assert captured["review_source"] == "local"
    # The pipeline must read an isolated materialization of the captured
    # state, never the developer's live checkout.
    assert captured["workspace_path"] != str(workspace)
    assert Path(captured["workspace_path"]).name.startswith("revora-local-review-")
    assert captured["changed_files"] == ["app.py"]
    assert "print('changed')" in captured["diff_content"]
    assert captured["repository_id"] == repo.id

    snapshot = (
        await test_db.execute(
            select(LocalReviewSnapshot).where(
                LocalReviewSnapshot.review_id == uuid.UUID(created["review_id"])
            )
        )
    ).scalars().one()
    assert captured["diff_content"] == snapshot.plaintext_diff


async def _noop():
    return None
