"""Repository-scoped Local Review history.

These tests pin the contract of ``GET /api/v1/repositories/local/{id}/reviews``
— the read-only feed behind the dedicated Reviews page:

* it lists persisted ``Review`` rows for one repository, newest first, with the
  latest execution and that execution's findings (no duplicate rows),
* it is tenant-scoped: another user's repository is 404 and their reviews are
  never returned,
* filters, pagination and summary metrics come from real database rows,
* a read creates nothing (no review, execution or job side effects),
* GitHub review history and git branch discovery are unchanged.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select

from app.middleware.rate_limit import limiter
from app.models.execution import ReviewExecution
from app.models.github import Repository
from app.models.local_review import LocalReviewSnapshot
from app.models.review import Review
from app.models.user import User
from app.models.verification import VerificationResultModel
from app.queue import worker as worker_module
from app.queue.models import ReviewJob
from app.services.local_workspace import LOCAL_WORKSPACE_ID
from app.services.review_execution_service import mark_execution_final
from tests.test_local_review_access import (
    _enable_local_mode,
    _git,
    _local_repo,
    _make_repo,
)

BASE_TIME = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _reset_limiter():
    """Keep the per-IP limiter from bleeding across tests (as elsewhere)."""
    limiter.reset()
    yield
    limiter.reset()


async def _seed_review(
    db,
    repo: Repository,
    *,
    status: str,
    created_at: datetime,
    executions: int = 1,
    severities: tuple[str, ...] = (),
    head_ref: str = "feature",
    base_ref: str = "main",
) -> Review:
    """Create one local Review with its executions, snapshot and findings."""
    review = Review(
        id=uuid.uuid4(),
        pr_id=None,
        source="local",
        repository_id=repo.id,
        status=status,
        created_at=created_at,
        started_at=created_at,
        completed_at=(
            created_at + timedelta(seconds=30)
            if status in {"completed", "failed", "timed_out"}
            else None
        ),
    )
    db.add(review)
    await db.flush()

    for number in range(1, executions + 1):
        execution = ReviewExecution(
            id=uuid.uuid4(),
            review_id=review.id,
            execution_number=number,
            trigger="manual",
            source="local",
            status=status,
            started_at=created_at,
            completed_at=review.completed_at,
            duration_ms=30_000,
            head_branch=head_ref,
            base_branch=base_ref,
            commit_sha=("f" * 39) + str(number % 10),
            summary=f"execution {number}",
        )
        db.add(execution)
        await db.flush()

        snapshot = LocalReviewSnapshot(
            review_id=review.id,
            execution_id=execution.id,
            repository_id=repo.id,
            base_ref=base_ref,
            head_ref=head_ref,
            base_sha="a" * 40,
            head_sha=("b" * 39) + str(number % 10),
            diff_text="diff --git a/x.py b/x.py",
            diff_digest="0" * 64,
            diff_bytes=10,
            files=[],
            by_source={},
            additions=4,
            deletions=2,
            changed_files=1,
            truncated=False,
            collected_at=created_at,
        )
        db.add(snapshot)

        # Findings belong to this execution only, so reruns do not double-count.
        for index, severity in enumerate(severities):
            db.add(
                VerificationResultModel(
                    id=uuid.uuid4(),
                    review_id=review.id,
                    execution_id=execution.id,
                    finding_id=f"{review.id}-{number}-{index}-{severity}",
                    file_path="x.py",
                    category="SECURITY",
                    severity=severity,
                    description="finding",
                )
            )

    await db.commit()
    return review


@pytest.fixture
def local_session(anon_client, monkeypatch, tmp_path):
    _enable_local_mode(monkeypatch, tmp_path)
    response = anon_client.post("/api/v1/auth/local-session")
    assert response.status_code == 200, response.text
    return anon_client


def _history(client, repo_id, **params):
    return client.get(
        f"/api/v1/repositories/local/{repo_id}/reviews", params=params
    )


@pytest.mark.asyncio
async def test_history_lists_reviews_newest_first_with_latest_execution(
    local_session, test_db, tmp_path
):
    workspace = _make_repo(tmp_path / "history")
    owner = await test_db.get(User, LOCAL_WORKSPACE_ID)
    repo = await _local_repo(test_db, owner.id, workspace, "history")

    older = await _seed_review(
        test_db, repo, status="completed", created_at=BASE_TIME
    )
    newer = await _seed_review(
        test_db,
        repo,
        status="failed",
        created_at=BASE_TIME + timedelta(hours=1),
        executions=2,
        severities=("HIGH", "HIGH", "LOW"),
    )

    response = _history(local_session, repo.id)
    assert response.status_code == 200, response.text
    payload = response.json()

    assert payload["repository"]["id"] == str(repo.id)
    assert payload["repository"]["name"] == "history"

    ids = [item["id"] for item in payload["reviews"]]
    assert ids == [str(newer.id), str(older.id)]

    item = payload["reviews"][0]
    assert item["source"] == "local"
    assert item["repository_id"] == str(repo.id)
    assert item["execution_count"] == 2
    assert item["latest_execution"]["execution_number"] == 2
    assert item["latest_execution"]["summary"] == "execution 2"
    assert item["current_branch"] == "feature"
    assert item["target_branch"] == "main"
    assert item["findings"]["total"] == 3
    assert item["findings"]["high"] == 2
    assert item["pull_request"] is None

    # One row per review regardless of how many executions it accumulated.
    assert len({item["id"] for item in payload["reviews"]}) == 2


@pytest.mark.asyncio
async def test_repository_listing_reports_local_review_activity(
    local_session, test_db, tmp_path
):
    """The local list payload drives the card's active-review badge."""
    workspace = _make_repo(tmp_path / "listing")
    owner = await test_db.get(User, LOCAL_WORKSPACE_ID)
    repo = await _local_repo(test_db, owner.id, workspace, "listing")

    await _seed_review(test_db, repo, status="completed", created_at=BASE_TIME)
    await _seed_review(
        test_db, repo, status="running", created_at=BASE_TIME + timedelta(hours=1)
    )

    response = local_session.get("/api/v1/repositories/local")
    assert response.status_code == 200, response.text
    listed = {item["id"]: item for item in response.json()}
    card = listed[str(repo.id)]

    assert card["active_review_status"] == "running"
    assert card["total_reviews"] == 2
    assert card["last_reviewed_at"] is not None


@pytest.mark.asyncio
async def test_summary_and_status_filters(local_session, test_db, tmp_path):
    workspace = _make_repo(tmp_path / "summary")
    owner = await test_db.get(User, LOCAL_WORKSPACE_ID)
    repo = await _local_repo(test_db, owner.id, workspace, "summary")

    await _seed_review(test_db, repo, status="completed", created_at=BASE_TIME)
    await _seed_review(
        test_db, repo, status="running", created_at=BASE_TIME + timedelta(hours=1)
    )
    await _seed_review(
        test_db, repo, status="failed", created_at=BASE_TIME + timedelta(hours=2)
    )
    await _seed_review(
        test_db,
        repo,
        status="completed",
        created_at=BASE_TIME + timedelta(hours=3),
        severities=("CRITICAL", "MEDIUM"),
    )

    payload = _history(local_session, repo.id).json()
    summary = payload["summary"]
    assert summary["total_reviews"] == 4
    assert summary["completed"] == 2
    assert summary["in_progress"] == 1
    assert summary["failed"] == 1
    assert summary["total_findings"] == 2
    # Findings are counted only from the latest execution of each review.
    assert summary["critical_findings"] == 1
    assert summary["high_findings"] == 0

    completed = _history(local_session, repo.id, status="completed").json()
    assert {item["status"] for item in completed["reviews"]} == {"completed"}
    assert completed["pagination"]["total"] == 2

    in_progress = _history(local_session, repo.id, status="in_progress").json()
    assert {item["status"] for item in in_progress["reviews"]} == {"running"}

    failed = _history(local_session, repo.id, status="failed").json()
    assert {item["status"] for item in failed["reviews"]} == {"failed"}

    unknown = _history(local_session, repo.id, status="bogus")
    assert unknown.status_code == 422


@pytest.mark.asyncio
async def test_pagination_limits_and_has_more(local_session, test_db, tmp_path):
    workspace = _make_repo(tmp_path / "paging")
    owner = await test_db.get(User, LOCAL_WORKSPACE_ID)
    repo = await _local_repo(test_db, owner.id, workspace, "paging")

    for index in range(5):
        await _seed_review(
            test_db,
            repo,
            status="completed",
            created_at=BASE_TIME + timedelta(minutes=index),
        )

    first = _history(local_session, repo.id, limit=2, offset=0).json()
    assert len(first["reviews"]) == 2
    assert first["pagination"] == {
        "limit": 2,
        "offset": 0,
        "total": 5,
        "has_more": True,
    }

    last = _history(local_session, repo.id, limit=2, offset=4).json()
    assert len(last["reviews"]) == 1
    assert last["pagination"]["has_more"] is False

    # Pages never overlap.
    all_ids = []
    for offset in range(0, 6, 2):
        page = _history(local_session, repo.id, limit=2, offset=offset).json()
        all_ids.extend(item["id"] for item in page["reviews"])
    assert len(all_ids) == len(set(all_ids)) == 5


@pytest.mark.asyncio
async def test_history_is_tenant_scoped(local_session, test_db, tmp_path):
    workspace = _make_repo(tmp_path / "owner")
    owner = await test_db.get(User, LOCAL_WORKSPACE_ID)
    repo = await _local_repo(test_db, owner.id, workspace, "owner")
    await _seed_review(test_db, repo, status="completed", created_at=BASE_TIME)

    # Another user's repository and review must be invisible.
    other = User(
        id=uuid.uuid4(),
        email="other@example.com",
        github_username="other",
        name="Other",
    )
    test_db.add(other)
    await test_db.commit()
    other_workspace = _make_repo(tmp_path / "other")
    other_repo = await _local_repo(
        test_db, other.id, other_workspace, "other-repo"
    )
    await _seed_review(
        test_db, other_repo, status="completed", created_at=BASE_TIME
    )

    mine = _history(local_session, repo.id).json()
    assert [item["repository_id"] for item in mine["reviews"]] == [str(repo.id)]

    denied = _history(local_session, other_repo.id)
    assert denied.status_code == 404

    # A GitHub repository id is equally unreachable.
    github_repo = Repository(
        id=uuid.uuid4(),
        github_id=777001,
        name="cloud",
        full_name="someone/cloud",
        reviews_enabled=True,
    )
    test_db.add(github_repo)
    await test_db.commit()
    assert _history(local_session, github_repo.id).status_code == 404


@pytest.mark.asyncio
async def test_history_requires_authentication(anon_client):
    response = anon_client.get(
        f"/api/v1/repositories/local/{uuid.uuid4()}/reviews"
    )
    assert response.status_code in {401, 403}


@pytest.mark.asyncio
async def test_history_has_no_side_effects(local_session, test_db, tmp_path):
    workspace = _make_repo(tmp_path / "readonly")
    owner = await test_db.get(User, LOCAL_WORKSPACE_ID)
    repo = await _local_repo(test_db, owner.id, workspace, "readonly")
    await _seed_review(test_db, repo, status="completed", created_at=BASE_TIME)

    async def counts() -> tuple[int, int, int]:
        return (
            int(await test_db.scalar(select(func.count()).select_from(Review)) or 0),
            int(
                await test_db.scalar(
                    select(func.count()).select_from(ReviewExecution)
                )
                or 0
            ),
            int(await test_db.scalar(select(func.count()).select_from(ReviewJob)) or 0),
        )

    before = await counts()
    for _ in range(3):
        assert _history(local_session, repo.id).status_code == 200
    after = await counts()
    assert before == after


@pytest.mark.asyncio
async def test_history_only_returns_reviews_for_the_requested_repository(
    local_session, test_db, tmp_path
):
    """A second repo of the same owner must not bleed into the first feed."""
    owner = await test_db.get(User, LOCAL_WORKSPACE_ID)
    first_ws = _make_repo(tmp_path / "one")
    second_ws = _make_repo(tmp_path / "two")
    first = await _local_repo(test_db, owner.id, first_ws, "one")
    second = await _local_repo(test_db, owner.id, second_ws, "two")

    await _seed_review(test_db, first, status="completed", created_at=BASE_TIME)
    await _seed_review(test_db, second, status="completed", created_at=BASE_TIME)

    payload = _history(local_session, first.id).json()
    assert payload["summary"]["total_reviews"] == 1
    assert [item["repository_id"] for item in payload["reviews"]] == [str(first.id)]


@pytest.mark.asyncio
async def test_branch_discovery_still_works_for_local_repo(
    local_session, test_db, tmp_path
):
    workspace = _make_repo(tmp_path / "branches")
    assert _git(workspace, "branch", "feature-x").returncode == 0
    owner = await test_db.get(User, LOCAL_WORKSPACE_ID)
    repo = await _local_repo(test_db, owner.id, workspace, "branches")

    response = local_session.get(
        f"/api/v1/repositories/local/{repo.id}/git/branches"
    )
    assert response.status_code == 200, response.text
    names = {branch["name"] for branch in response.json()["branches"]}
    assert {"main", "feature-x"}.issubset(names)


@pytest.mark.asyncio
async def test_acceptance_local_session_queued_to_completed_history_persists(
    local_session, test_db, tmp_path, monkeypatch
):
    """The Reviews page acceptance path, end to end over HTTP + worker.

    local-session auth -> empty history creates nothing -> start via the same
    endpoint the dialog calls -> queued visible -> controlled worker run ->
    completed with a persisted finding -> fresh request still sees it (refresh /
    restart) -> a second review preserves the first.
    """
    workspace = _make_repo(tmp_path / "acceptance")
    (workspace / "app.py").write_text("print('reviewed')" + chr(10), encoding="utf-8")
    owner = await test_db.get(User, LOCAL_WORKSPACE_ID)
    repo = await _local_repo(test_db, owner.id, workspace, "acceptance")

    # Opening the page is a pure read: no review is created automatically.
    empty = _history(local_session, repo.id)
    assert empty.status_code == 200, empty.text
    assert empty.json()["reviews"] == []
    assert empty.json()["summary"]["total_reviews"] == 0
    assert int(
        await test_db.scalar(select(func.count()).select_from(Review)) or 0
    ) == 0

    # The New Review dialog starts through this exact endpoint.
    started = local_session.post(
        f"/api/v1/repositories/local/{repo.id}/reviews",
        json={"base_ref": "main"},
    )
    assert started.status_code == 202, started.text
    review_id = started.json()["review_id"]

    queued = _history(local_session, repo.id).json()
    assert [item["id"] for item in queued["reviews"]] == [review_id]
    assert queued["reviews"][0]["status"] in {"queued", "pending"}
    assert queued["summary"]["in_progress"] == 1

    # Controlled worker: the real local execution path with a fake provider.
    job = (await test_db.execute(select(ReviewJob))).scalars().one()
    row = [
        job.id,
        job.repo_id,
        job.pr_number,
        job.head_sha,
        job.delivery_id,
        job.payload,
    ]

    class _Selection:
        is_resolved = True
        provider = "mock-provider"
        model = "mock-model"
        api_key_id = None
        source = "test"
        error = None

    async def _fake_selection(*args, **kwargs):
        return _Selection()

    async def _fake_execute(**kwargs):
        return {"status": "success"}

    async def _noop():
        return None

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

    assert await worker_module._execute_local_review(row) is True

    # Same finalization the job runner performs, plus one persisted finding.
    review = await test_db.get(Review, uuid.UUID(review_id))
    execution = (
        await test_db.execute(
            select(ReviewExecution).where(
                ReviewExecution.review_id == uuid.UUID(review_id)
            )
        )
    ).scalars().one()
    await mark_execution_final(
        test_db,
        review.id,
        "completed",
        duration_ms=4_321,
        summary="mock review complete",
    )
    review.status = "completed"
    review.completed_at = datetime.now(UTC)
    test_db.add(review)
    test_db.add(
        VerificationResultModel(
            id=uuid.uuid4(),
            review_id=review.id,
            execution_id=execution.id,
            finding_id="acceptance-1",
            file_path="app.py",
            category="SECURITY",
            severity="HIGH",
            description="persisted finding",
        )
    )
    await test_db.commit()

    completed = _history(local_session, repo.id).json()
    item = completed["reviews"][0]
    assert item["id"] == review_id
    assert item["status"] == "completed"
    assert item["latest_execution"]["status"] == "completed"
    assert item["findings"]["total"] == 1
    assert item["findings"]["high"] == 1
    assert completed["summary"]["completed"] == 1
    assert completed["summary"]["in_progress"] == 0
    assert completed["summary"]["total_findings"] == 1

    # A fresh request (page refresh, backend restart) reads the same DB rows.
    again = _history(local_session, repo.id).json()
    assert [row["id"] for row in again["reviews"]] == [review_id]
    assert again["reviews"][0]["findings"]["total"] == 1

    # The history row links to the existing review detail (ReviewWorkspace).
    detail = local_session.get(f"/api/v1/reviews/{review_id}")
    assert detail.status_code == 200, detail.text
    assert detail.json()["source"] == "local"

    # A second review is allowed once the first is terminal and preserves it.
    (workspace / "app.py").write_text(
        "print('reviewed again')" + chr(10), encoding="utf-8"
    )
    second = local_session.post(
        f"/api/v1/repositories/local/{repo.id}/reviews",
        json={"base_ref": "main"},
    )
    assert second.status_code == 202, second.text
    second_id = second.json()["review_id"]

    both = _history(local_session, repo.id).json()
    ids = [row["id"] for row in both["reviews"]]
    assert ids == [second_id, review_id]
    assert both["summary"]["total_reviews"] == 2
    assert both["pagination"]["total"] == 2
    assert both["reviews"][1]["status"] == "completed"

