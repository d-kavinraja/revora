"""Local Review access control, isolation and lifecycle safety.

Every test here exercises the real code path: the zero-sign-in local session
(``POST /api/v1/auth/local-session``) is created through actual auth, and the
review endpoints run without any ``get_current_user`` override. They pin four
guarantees:

* a local session can reach every resource of its own Local Review,
* it can never reach a GitHub review or another user's local review,
* review history never mixes two users' local reviews (no ``pr_id IS NULL``
  query),
* cancelling a local review touches only that execution's queued job.
"""

from __future__ import annotations

import subprocess
import uuid
from pathlib import Path

import pytest
from sqlalchemy import select

from app.core.config import settings
from app.core.security import encryption_service
from app.middleware.rate_limit import limiter
from app.models.execution import ReviewExecution
from app.models.github import Installation, PullRequest, Repository
from app.models.local_review import LocalReviewSnapshot
from app.models.review import Review
from app.models.user import User
from app.queue import worker as worker_module
from app.queue.models import JobStatus, ReviewJob
from app.services import local_review_service as service_module
from app.services.local_review_service import LocalReviewError
from app.services.local_workspace import LOCAL_WORKSPACE_ID

SYNTHETIC_SECRET = "ghp_local_review_synthetic_secret_do_not_use_0001"


@pytest.fixture(autouse=True)
def _reset_limiter():
    """Keep the per-IP limiter from bleeding across tests (as elsewhere)."""
    limiter.reset()
    yield
    limiter.reset()


def _git(repo_path, *args):
    return subprocess.run(
        ["git", "-C", str(repo_path), *args],
        capture_output=True,
        text=True,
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
    (root / "app.py").write_text("print('hello')" + chr(10), encoding="utf-8")
    _git(root, "add", ".")
    _commit(root, "init")
    return root


def _enable_local_mode(monkeypatch, root: Path):
    monkeypatch.setattr(settings, "DEPLOYMENT_MODE", "self_hosted")
    monkeypatch.setattr(settings, "ALLOW_LOCAL_REPOSITORIES", True)
    monkeypatch.setattr(settings, "LOCAL_NO_AUTH_MODE", True)
    monkeypatch.setattr(settings, "LOCAL_REPO_ROOTS", str(root))
    monkeypatch.setattr(settings, "LOCAL_REPO_ALLOW_UNC", False)


async def _local_repo(test_db, owner_id, workspace: Path, name: str) -> Repository:
    repo = Repository(
        id=uuid.uuid4(),
        github_id=None,
        name=name,
        full_name=f"local/{name}",
        owner_id=owner_id,
        source_kind="local_fs",
        local_path_encrypted=encryption_service.encrypt(str(workspace)),
        settings={},
        is_private=True,
    )
    test_db.add(repo)
    await test_db.commit()
    return repo


async def _github_review(test_db, owner: User) -> Review:
    """Seed a GitHub-backed review owned by ``owner``."""
    installation = Installation(
        id=uuid.uuid4(),
        installation_id=990001,
        account_id=990001,
        account_login="gh-owner",
        account_type="User",
        user_id=owner.id,
        repository_selection="all",
        permissions={},
        events={},
        permissions_ok=True,
    )
    test_db.add(installation)
    repo = Repository(
        id=uuid.uuid4(),
        github_id=991001,
        name="cloud-repo",
        full_name="gh-owner/cloud-repo",
        installation_id=installation.id,
        reviews_enabled=True,
    )
    test_db.add(repo)
    pr = PullRequest(
        id=uuid.uuid4(),
        repo_id=repo.id,
        pr_number=7,
        title="Cloud PR",
        author="gh-owner",
        head_sha="a" * 40,
        base_branch="main",
        head_branch="feature",
        status="open",
    )
    test_db.add(pr)
    await test_db.flush()
    review = Review(
        id=uuid.uuid4(),
        pr_id=pr.id,
        source="github",
        repository_id=repo.id,
        status="completed",
    )
    test_db.add(review)
    await test_db.commit()
    return review


@pytest.fixture(autouse=True)
def _allowed_root(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "LOCAL_REPO_ROOTS", str(tmp_path), raising=False)
    yield


@pytest.fixture
def local_session(anon_client, monkeypatch, tmp_path):
    """A real zero-sign-in local session (cookie), no auth override."""
    _enable_local_mode(monkeypatch, tmp_path)
    response = anon_client.post("/api/v1/auth/local-session")
    assert response.status_code == 200, response.text
    return anon_client


def _start(client, repo_id) -> str:
    response = client.post(
        f"/api/v1/repositories/local/{repo_id}/reviews",
        json={"base_ref": "main", "title": "Local pass"},
    )
    assert response.status_code == 202, response.text
    return response.json()["review_id"]


@pytest.mark.asyncio
async def test_local_session_reaches_every_local_review_resource(
    local_session, test_db, tmp_path, monkeypatch
):
    """The P0 regression: a local session must reach its own Local Review."""
    workspace = _make_repo(tmp_path / "e2e")
    (workspace / "app.py").write_text("print('changed')" + chr(10), encoding="utf-8")

    connect = local_session.post(
        "/api/v1/repositories/local",
        json={"path": str(workspace), "label": "E2E"},
    )
    assert connect.status_code == 201, connect.text
    repo_id = connect.json()["id"]

    review_id = _start(local_session, repo_id)

    detail = local_session.get(f"/api/v1/reviews/{review_id}")
    assert detail.status_code == 200, detail.text
    assert detail.json()["source"] == "local"

    history = local_session.get(f"/api/v1/reviews/{review_id}/history")
    assert history.status_code == 200, history.text
    assert history.json()["current_review_id"] == review_id

    timeline = local_session.get(f"/api/v1/reviews/{review_id}/timeline")
    assert timeline.status_code == 200, timeline.text

    findings = local_session.get(f"/api/v1/reviews/{review_id}/findings")
    assert findings.status_code == 200, findings.text
    assert findings.json() == []

    changes = local_session.get(f"/api/v1/reviews/{review_id}/local-changes")
    assert changes.status_code == 200, changes.text
    assert changes.json()["changed_files"] == 1
    assert str(workspace) not in changes.text

    # SSE: authorize, then stream. The generator body is replaced so the test
    # does not block on polling, but the authorization above it is real.
    import contextlib

    from app.api.v1.endpoints import review_stream as stream_module

    @contextlib.asynccontextmanager
    async def _factory():
        yield test_db

    captured: dict[str, object] = {}

    async def _fake_generator(**kwargs):
        captured.update(kwargs)
        yield "event: ping" + chr(10) + "data: {}" + chr(10) + chr(10)

    monkeypatch.setattr(stream_module, "AsyncSessionLocal", _factory)
    monkeypatch.setattr(stream_module, "event_generator", _fake_generator)

    with local_session.stream(
        "GET", f"/api/v1/reviews/{review_id}/stream"
    ) as response:
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        body = "".join(response.iter_text())
    assert "event: ping" in body
    assert captured["review_id"] == review_id
    assert captured["pr_id"] is None
    assert captured["user_id"] == str(LOCAL_WORKSPACE_ID)

    cancelled = local_session.post(f"/api/v1/reviews/{review_id}/cancel")
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["status"] == "success"

    stored = await test_db.get(Review, uuid.UUID(review_id))
    await test_db.refresh(stored)
    assert stored.status == "cancelled"

    # Rerun is another lifecycle action the old GitHub gate blocked for local
    # sessions. It is only legal from a terminal status, so mark the review
    # completed and drive it through the real endpoint.
    stored.status = "completed"
    test_db.add(stored)
    await test_db.commit()
    rerun = local_session.post(f"/api/v1/reviews/{review_id}/rerun")
    assert rerun.status_code == 200, rerun.text
    assert rerun.json()["status"] == "success"
    assert rerun.json()["new_review_id"] == review_id


@pytest.mark.asyncio
async def test_local_session_cannot_read_another_users_local_review(
    local_session, test_db, tmp_path
):
    other = User(
        id=uuid.uuid4(),
        name="Other",
        email="other@example.com",
        role="user",
        is_verified=True,
    )
    test_db.add(other)
    await test_db.commit()

    foreign_workspace = _make_repo(tmp_path / "foreign")
    (foreign_workspace / "app.py").write_text(
        "print('theirs')" + chr(10), encoding="utf-8"
    )
    foreign_repo = await _local_repo(
        test_db, other.id, foreign_workspace, "foreign"
    )
    review = Review(
        id=uuid.uuid4(),
        pr_id=None,
        source="local",
        repository_id=foreign_repo.id,
        status="completed",
    )
    test_db.add(review)
    await test_db.commit()

    for path in (
        f"/api/v1/reviews/{review.id}",
        f"/api/v1/reviews/{review.id}/history",
        f"/api/v1/reviews/{review.id}/timeline",
        f"/api/v1/reviews/{review.id}/findings",
        f"/api/v1/reviews/{review.id}/local-changes",
    ):
        response = local_session.get(path)
        assert response.status_code == 404, (path, response.text)

    assert (
        local_session.post(f"/api/v1/reviews/{review.id}/cancel").status_code
        == 404
    )
    assert (
        local_session.post(f"/api/v1/reviews/{review.id}/rerun").status_code
        == 404
    )


@pytest.mark.asyncio
async def test_local_session_cannot_read_a_github_review(
    local_session, test_db, monkeypatch
):
    workspace_user = await test_db.get(User, LOCAL_WORKSPACE_ID)
    assert workspace_user is not None

    # A GitHub review owned by the very same user row: even then the local
    # scope must not expose it.
    review = await _github_review(test_db, workspace_user)

    for path in (
        f"/api/v1/reviews/{review.id}",
        f"/api/v1/reviews/{review.id}/history",
        f"/api/v1/reviews/{review.id}/timeline",
        f"/api/v1/reviews/{review.id}/local-changes",
    ):
        response = local_session.get(path)
        assert response.status_code == 404, (path, response.text)

    # The single-review SSE must be refused before any stream is opened.
    import contextlib

    from app.api.v1.endpoints import review_stream as stream_module

    @contextlib.asynccontextmanager
    async def _factory():
        yield test_db

    called = False

    async def _fake_generator(**kwargs):  # pragma: no cover - must not run
        nonlocal called
        called = True
        yield "data: {}" + chr(10) + chr(10)

    monkeypatch.setattr(stream_module, "AsyncSessionLocal", _factory)
    monkeypatch.setattr(stream_module, "event_generator", _fake_generator)

    response = local_session.get(f"/api/v1/reviews/{review.id}/stream")
    assert response.status_code == 404, response.text
    assert called is False

    listed = local_session.get("/api/v1/reviews")
    assert listed.status_code == 200, listed.text
    assert listed.json() == []


@pytest.mark.asyncio
async def test_review_history_does_not_mix_two_users_local_reviews(
    test_db, mock_user, tmp_path
):
    """Two local reviews with pr_id NULL must never share one history."""
    other = User(
        id=uuid.uuid4(),
        name="Other",
        email="other2@example.com",
        role="user",
        is_verified=True,
    )
    test_db.add(other)
    await test_db.commit()

    mine_ws = _make_repo(tmp_path / "mine")
    theirs_ws = _make_repo(tmp_path / "theirs")
    mine = await _local_repo(test_db, mock_user.id, mine_ws, "mine")
    theirs = await _local_repo(test_db, other.id, theirs_ws, "theirs")

    mine_review = Review(
        id=uuid.uuid4(),
        pr_id=None,
        source="local",
        repository_id=mine.id,
        status="completed",
    )
    theirs_review = Review(
        id=uuid.uuid4(),
        pr_id=None,
        source="local",
        repository_id=theirs.id,
        status="completed",
    )
    test_db.add_all([mine_review, theirs_review])
    await test_db.commit()

    from app.services.review_lifecycle import review_lifecycle_service

    history = await review_lifecycle_service.get_review_history(
        test_db,
        mine_review.pr_id,
        mine_review.id,
        source=mine_review.source,
        repository_id=mine_review.repository_id,
    )

    ids = {row["id"] for row in history["lifecycles"]}
    assert ids == {str(mine_review.id)}
    assert str(theirs_review.id) not in ids
    row = history["lifecycles"][0]
    assert row["source"] == "local"
    assert row["repository_id"] == str(mine.id)


@pytest.mark.asyncio
async def test_github_history_still_scopes_by_pull_request(test_db, mock_user):
    review = await _github_review(test_db, mock_user)
    from app.services.review_lifecycle import review_lifecycle_service

    history = await review_lifecycle_service.get_review_history(
        test_db,
        review.pr_id,
        review.id,
        source=review.source,
        repository_id=review.repository_id,
    )
    rows = history["lifecycles"]
    assert [row["id"] for row in rows] == [str(review.id)]
    assert rows[0]["source"] == "github"


@pytest.mark.asyncio
async def test_snapshot_keeps_raw_diff_and_contents_encrypted_at_rest(
    local_session, test_db, tmp_path
):
    workspace = _make_repo(tmp_path / "secret")
    (workspace / "config.py").write_text(
        "TOKEN = " + repr(SYNTHETIC_SECRET) + chr(10), encoding="utf-8"
    )
    owner = await test_db.get(User, LOCAL_WORKSPACE_ID)
    repo = await _local_repo(test_db, owner.id, workspace, "secret")

    review_id = _start(local_session, repo.id)
    execution = (
        await test_db.execute(
            select(ReviewExecution).where(
                ReviewExecution.review_id == uuid.UUID(review_id)
            )
        )
    ).scalars().one()
    snapshot = (
        await test_db.execute(
            select(LocalReviewSnapshot).where(
                LocalReviewSnapshot.execution_id == execution.id
            )
        )
    ).scalars().one()

    # Nothing repository-controlled is stored in clear.
    assert SYNTHETIC_SECRET not in (snapshot.diff_text or "")
    assert SYNTHETIC_SECRET not in (snapshot.file_contents_text or "")
    assert (snapshot.diff_text or "").startswith("fernet:v1:")
    assert (snapshot.file_contents_text or "").startswith("fernet:v1:")

    # ... and the plaintext is still recoverable and digest-verified.
    assert SYNTHETIC_SECRET in snapshot.plaintext_diff
    assert SYNTHETIC_SECRET in snapshot.file_contents["config.py"]
    assert snapshot.verify_digest() is True

    # The API must never echo the raw diff either.
    detail = local_session.get(f"/api/v1/reviews/{review_id}")
    assert detail.status_code == 200, detail.text
    assert SYNTHETIC_SECRET not in detail.text
    changes = local_session.get(f"/api/v1/reviews/{review_id}/local-changes")
    assert changes.status_code == 200, changes.text
    assert SYNTHETIC_SECRET not in changes.text


@pytest.mark.asyncio
async def test_worker_reads_the_captured_snapshot_not_the_live_checkout(
    local_session, test_db, tmp_path, monkeypatch
):
    """Snapshot consistency: edits after collection must not change the review."""
    workspace = _make_repo(tmp_path / "snapshot")
    (workspace / "app.py").write_text(
        "print('captured')" + chr(10), encoding="utf-8"
    )
    owner = await test_db.get(User, LOCAL_WORKSPACE_ID)
    repo = await _local_repo(test_db, owner.id, workspace, "snapshot")
    review_id = _start(local_session, repo.id)

    # The developer keeps working while the review is queued.
    (workspace / "app.py").write_text(
        "print('live-edit')" + chr(10), encoding="utf-8"
    )
    (workspace / "later.py").write_text("print('later')" + chr(10), encoding="utf-8")

    seen: dict[str, object] = {}

    async def _fake_execute(**kwargs):
        seen.update(kwargs)
        root = Path(kwargs["workspace_path"])
        seen["app_py"] = (root / "app.py").read_text(encoding="utf-8")
        seen["has_later"] = (root / "later.py").exists()
        return {"status": "success"}

    async def _fake_selection(*args, **kwargs):
        class _Selection:
            is_resolved = True
            provider = "openai"
            model = "gpt-4o"
            api_key_id = None
            source = "test"
            error = None

        return _Selection()

    async def _noop():
        return None

    execution = (
        await test_db.execute(
            select(ReviewExecution).where(
                ReviewExecution.review_id == uuid.UUID(review_id)
            )
        )
    ).scalars().one()

    row = [
        uuid.uuid4(),
        0,
        None,
        "a" * 40,
        "queued",
        {"_local": {"review_id": review_id, "execution_id": str(execution.id)}},
    ]

    class _SessionCtx:
        async def __aenter__(self):
            return test_db

        async def __aexit__(self, *exc_info):
            return False

    monkeypatch.setattr(worker_module, "AsyncSessionLocal", lambda: _SessionCtx())
    monkeypatch.setattr(worker_module, "_resolve_execution_selection", _fake_selection)
    monkeypatch.setattr(worker_module, "_record_kllm_readiness", lambda *a, **k: _noop())
    monkeypatch.setattr(
        "app.pipeline.orchestrator.review_pipeline.execute", _fake_execute
    )

    ok = await worker_module._execute_local_review(row)

    assert ok is True
    assert "captured" in str(seen["app_py"])
    assert "live-edit" not in str(seen["app_py"])
    assert seen["has_later"] is False
    assert "captured" in str(seen["diff_content"])
    # The temporary materialization is removed after the execution.
    assert not Path(str(seen["workspace_path"])).exists()


@pytest.mark.asyncio
async def test_second_start_while_active_is_rejected_atomically(
    test_db, mock_user, tmp_path, monkeypatch
):
    """The unique index (not just the pre-check) yields exactly one active row."""
    workspace = _make_repo(tmp_path / "race")
    (workspace / "app.py").write_text("print('race')" + chr(10), encoding="utf-8")
    repo = await _local_repo(test_db, mock_user.id, workspace, "race")
    repo_id = repo.id
    service = service_module.local_review_service

    first = await service.start(test_db, mock_user, repo_id, "main")
    assert first["status"] == "queued"

    # Simulate a second worker that raced past the friendly pre-check. The
    # partial unique index is what actually prevents two active reviews, and
    # the failure has to surface as the same 409 the pre-check raises. Only the
    # pre-check is disabled so the real query stays usable for the assertion.
    monkeypatch.setattr(service, "ensure_not_active", lambda *_a, **_k: None)

    with pytest.raises(LocalReviewError) as exc_info:
        await service.start(test_db, mock_user, repo_id, "main")

    assert exc_info.value.code == "review_in_progress"
    assert exc_info.value.status_code == 409

    active = await service_module.local_review_service.active_review(
        test_db, repo_id
    )
    assert active is not None
    assert str(active.id) == first["review_id"]


@pytest.mark.asyncio
async def test_cancel_targets_only_the_exact_local_execution(
    local_session, test_db, tmp_path
):
    """A cancel must not sweep every ``local-%`` job of the repository."""
    workspace = _make_repo(tmp_path / "cancel")
    (workspace / "app.py").write_text("print('cancel')" + chr(10), encoding="utf-8")
    owner = await test_db.get(User, LOCAL_WORKSPACE_ID)
    repo = await _local_repo(test_db, owner.id, workspace, "cancel")

    review_id = _start(local_session, repo.id)
    rid = uuid.UUID(review_id)
    execution = (
        await test_db.execute(
            select(ReviewExecution).where(ReviewExecution.review_id == rid)
        )
    ).scalars().one()

    current_job = (
        await test_db.execute(
            select(ReviewJob).where(
                ReviewJob.delivery_id == f"local-{execution.id}"
            )
        )
    ).scalars().one()
    assert current_job.status == JobStatus.QUEUED

    # A stale job from an earlier execution of the same repository.
    stale = ReviewJob(
        id=uuid.uuid4(),
        repo_id=repo.id,
        pr_number=0,
        head_sha="b" * 40,
        status=JobStatus.QUEUED,
        delivery_id=f"local-{uuid.uuid4()}",
        payload={"_local": {"review_id": review_id, "execution_id": str(uuid.uuid4())}},
    )
    test_db.add(stale)
    await test_db.commit()

    cancelled = local_session.post(f"/api/v1/reviews/{review_id}/cancel")
    assert cancelled.status_code == 200, cancelled.text

    await test_db.refresh(current_job)
    await test_db.refresh(stale)
    assert current_job.status == JobStatus.CANCELLED
    assert stale.status == JobStatus.QUEUED
