"""Rerun blocked by a stale ``configuration_error`` — root-cause regressions.

Covers the three defects behind "GitHub App installation is
configuration_error; cannot rerun a review":

1. Legacy installations (``app_id`` never recorded) were marked
   ``configuration_error`` by sync and ``metadata_recheck_due`` then refused
   to ever re-probe them — permanently blocked, no recovery path.
2. The rerun gate only read the persisted status; an administrator fixing
   ``GITHUB_APP_ID`` / ``GITHUB_APP_PRIVATE_KEY`` (Admin Portal → Environment
   → GitHub App) and restarting never took effect until a sync pass happened
   to clear it, and the error named no concrete cause.
3. The diff fetched for the original execution was discarded, so every
   rerun needed live GitHub access even though the exact change set had
   already been reviewed. Verified stored diffs now answer snapshot reruns
   locally; anything else falls back to the (rechecking) live path.

All GitHub API contact is mocked; no real installation is touched.
"""

import uuid
from datetime import UTC, datetime, timedelta

import pytest

from app.core.config import settings
from app.github.auth import GitHubAppAuth, github_app_auth
from app.github.errors import GitHubConfigurationError
from app.models.execution import ReviewExecution
from app.models.github import Installation, PullRequest, Repository
from app.models.review import Review
from app.services.installation_lifecycle import (
    ACTIVE,
    CONFIGURATION_ERROR,
    INACCESSIBLE,
    SUSPENDED,
    block_reason,
    is_app_mismatch,
    metadata_recheck_due,
    needs_app_id_backfill,
    refresh_installation_from_github,
)
from app.services.review_lifecycle import (
    ReviewLifecycleService,
    review_lifecycle_service,
)

FULL_PERMISSIONS = {"contents": "read", "pull_requests": "write", "checks": "write"}
HEAD_SHA = "a" * 40
DIFF = "diff --git a/x.py b/x.py\n@@ -1 +1 @@\n-old\n+new\n"


def _inst(**overrides) -> Installation:
    values = {
        "id": uuid.uuid4(),
        "installation_id": 424242,
        "account_id": 777,
        "account_login": "owner",
        "account_type": "User",
        "user_id": uuid.uuid4(),
        "repository_selection": "all",
        "permissions": dict(FULL_PERMISSIONS),
        "events": {},
        "permissions_ok": True,
        "lifecycle_status": ACTIVE,
        "suspended_at": None,
        "retry_after": None,
        "app_id": None,
        "auth_failure_count": 0,
    }
    values.update(overrides)
    return Installation(**values)


def _repo(**overrides) -> Repository:
    values = {
        "id": uuid.uuid4(),
        "github_id": 987654,
        "name": "demo",
        "full_name": "owner/demo",
        "removed_at": None,
    }
    values.update(overrides)
    return Repository(**values)


def _configure_app(monkeypatch, app_id="222", private_key="fake-key"):
    monkeypatch.setattr(settings, "GITHUB_APP_ID", app_id, raising=False)
    monkeypatch.setattr(settings, "GITHUB_APP_PRIVATE_KEY", private_key, raising=False)


# ---------------------------------------------------------------------------
# 1. Legacy app_id backfill / recheck-due matrix
# ---------------------------------------------------------------------------


def test_legacy_null_app_id_is_recheckable(monkeypatch):
    _configure_app(monkeypatch)
    inst = _inst(app_id=None, lifecycle_status=CONFIGURATION_ERROR)
    assert needs_app_id_backfill(inst) is True
    assert is_app_mismatch(inst) is False
    # The trap: this used to be False forever, so sync never re-probed.
    assert metadata_recheck_due(inst) is True


def test_known_app_mismatch_is_not_recheckable(monkeypatch):
    _configure_app(monkeypatch, app_id="222")
    inst = _inst(app_id=111, lifecycle_status=CONFIGURATION_ERROR)
    assert is_app_mismatch(inst) is True
    assert metadata_recheck_due(inst) is False
    assert block_reason(inst) == "app_mismatch"


def test_backoff_window_gates_recheck_until_due(monkeypatch):
    _configure_app(monkeypatch, app_id=None)
    future = _inst(lifecycle_status=INACCESSIBLE, retry_after=datetime.now(UTC) + timedelta(hours=1))
    past = _inst(lifecycle_status=INACCESSIBLE, retry_after=datetime.now(UTC) - timedelta(minutes=1))
    assert metadata_recheck_due(future) is False
    assert metadata_recheck_due(past) is True
    # Concrete statuses outrank the generic backoff explanation...
    assert block_reason(future) == INACCESSIBLE
    # ...while a transiently-failing ACTIVE row reports the backoff window.
    backing_off = _inst(
        lifecycle_status=ACTIVE,
        last_auth_error_category="rate_limited",
        retry_after=datetime.now(UTC) + timedelta(minutes=30),
    )
    assert block_reason(backing_off) == "backoff"


def test_block_reason_distinguishes_statuses(monkeypatch):
    _configure_app(monkeypatch, app_id=None, private_key=None)
    assert block_reason(_inst(lifecycle_status=SUSPENDED, suspended_at=datetime.now(UTC))) == SUSPENDED
    assert block_reason(_inst(lifecycle_status=INACCESSIBLE)) == INACCESSIBLE
    assert block_reason(_inst(lifecycle_status=CONFIGURATION_ERROR)) == CONFIGURATION_ERROR
    assert block_reason(_inst(permissions_ok=False)) == "reauthorization_required"
    assert block_reason(_inst()) is None


# ---------------------------------------------------------------------------
# 2. Precise, actionable block messages (no secrets, variable names only)
# ---------------------------------------------------------------------------


def test_block_message_missing_credentials_names_variables(monkeypatch):
    _configure_app(monkeypatch, app_id=None, private_key=None)
    inst = _inst(lifecycle_status=CONFIGURATION_ERROR, app_id=222)
    message = ReviewLifecycleService._installation_block_message(inst, "rerun")
    assert "GITHUB_APP_ID" in message
    assert "GITHUB_APP_PRIVATE_KEY" in message
    assert "Admin Portal" in message and "GitHub App" in message
    assert "OAuth sign-in is a separate integration" in message


def test_block_message_rejected_credentials(monkeypatch):
    _configure_app(monkeypatch)
    inst = _inst(
        lifecycle_status=CONFIGURATION_ERROR,
        app_id=222,
        last_auth_error_category="configuration_error",
    )
    message = ReviewLifecycleService._installation_block_message(inst, "rerun")
    assert "configuration_error" in message
    assert "GITHUB_APP_PRIVATE_KEY" in message
    assert "cannot rerun" in message


def test_block_message_app_mismatch(monkeypatch):
    _configure_app(monkeypatch, app_id="222")
    inst = _inst(app_id=111, lifecycle_status=CONFIGURATION_ERROR)
    message = ReviewLifecycleService._installation_block_message(inst, "rerun")
    assert "different GitHub App" in message
    assert "GITHUB_APP_ID" in message
    assert "222" not in message and "111" not in message


def test_block_message_suspended_and_inaccessible(monkeypatch):
    _configure_app(monkeypatch, app_id=None)
    suspended = ReviewLifecycleService._installation_block_message(
        _inst(lifecycle_status=SUSPENDED, suspended_at=datetime.now(UTC)), "rerun"
    )
    assert "suspended" in suspended
    inaccessible = ReviewLifecycleService._installation_block_message(
        _inst(lifecycle_status=INACCESSIBLE), "rerun"
    )
    assert "inaccessible" in inaccessible
    assert "Reinstall" in inaccessible


def test_block_message_permissions_and_backoff(monkeypatch):
    _configure_app(monkeypatch, app_id=None)
    perms = ReviewLifecycleService._installation_block_message(
        _inst(permissions_ok=False), "retry"
    )
    assert "pull_requests: write" in perms
    retry_after = datetime.now(UTC) + timedelta(minutes=30)
    backoff = ReviewLifecycleService._installation_block_message(
        _inst(lifecycle_status=ACTIVE, retry_after=retry_after), "rerun"
    )
    assert "temporarily unavailable" in backoff
    assert "Retry after" in backoff


# ---------------------------------------------------------------------------
# 3. Metadata recheck recovery (mocked GitHub API)
# ---------------------------------------------------------------------------


async def test_refresh_backfills_legacy_app_id_and_recovers(monkeypatch):
    _configure_app(monkeypatch, app_id="222")
    inst = _inst(app_id=None, lifecycle_status=CONFIGURATION_ERROR, auth_failure_count=3)

    async def fake_get_installation(_installation_id):
        return {"app_id": 222, "suspended_at": None, "permissions": dict(FULL_PERMISSIONS)}

    monkeypatch.setattr(github_app_auth, "get_installation", fake_get_installation)
    ok, error = await refresh_installation_from_github(inst)
    assert ok is True and error is None
    assert inst.lifecycle_status == ACTIVE
    assert inst.app_id == 222
    assert inst.auth_failure_count == 0
    assert inst.retry_after is None


async def test_refresh_proves_genuine_app_mismatch(monkeypatch):
    _configure_app(monkeypatch, app_id="222")
    inst = _inst(app_id=None, lifecycle_status=CONFIGURATION_ERROR)

    async def fake_get_installation(_installation_id):
        return {"app_id": 999, "suspended_at": None, "permissions": dict(FULL_PERMISSIONS)}

    monkeypatch.setattr(github_app_auth, "get_installation", fake_get_installation)
    ok, error = await refresh_installation_from_github(inst)
    assert ok is False
    assert "different GitHub App" in (error or "")
    assert inst.lifecycle_status == CONFIGURATION_ERROR
    assert inst.last_auth_error_category == "app_mismatch"


async def test_refresh_deleted_installation_is_inaccessible(monkeypatch):
    _configure_app(monkeypatch)
    inst = _inst(lifecycle_status=CONFIGURATION_ERROR)

    async def fake_get_installation(_installation_id):
        return None

    monkeypatch.setattr(github_app_auth, "get_installation", fake_get_installation)
    ok, error = await refresh_installation_from_github(inst)
    assert ok is False
    assert inst.lifecycle_status == INACCESSIBLE


async def test_refresh_invalid_credentials_stays_configuration_error(monkeypatch):
    _configure_app(monkeypatch)
    inst = _inst(lifecycle_status=CONFIGURATION_ERROR)

    async def fake_get_installation(_installation_id):
        raise GitHubConfigurationError(
            "configuration_error",
            status_code=None,
            retryable=False,
            message="GITHUB_APP_PRIVATE_KEY is missing in server environment variables.",
        )

    monkeypatch.setattr(github_app_auth, "get_installation", fake_get_installation)
    ok, error = await refresh_installation_from_github(inst)
    assert ok is False
    assert "GITHUB_APP_PRIVATE_KEY" in (error or "")
    assert inst.lifecycle_status == CONFIGURATION_ERROR


async def test_ensure_after_recheck_recovers_stale_configuration_error(
    test_db, mock_user, monkeypatch
):
    """The exact reported failure: stale configuration_error + fixed config
    (restarted backend) must rerun, not block forever."""
    _configure_app(monkeypatch, app_id="222")
    inst = _inst(
        user_id=mock_user.id,
        app_id=None,
        lifecycle_status=CONFIGURATION_ERROR,
        last_auth_error_category="app_mismatch",
        auth_failure_count=2,
    )
    test_db.add(inst)
    await test_db.flush()
    repo = _repo(installation_id=inst.id)
    test_db.add(repo)
    await test_db.commit()

    async def fake_get_installation(_installation_id):
        return {"app_id": 222, "suspended_at": None, "permissions": dict(FULL_PERMISSIONS)}

    monkeypatch.setattr(github_app_auth, "get_installation", fake_get_installation)
    await ReviewLifecycleService._ensure_review_target_usable_after_recheck(
        test_db, repo, inst, "rerun"
    )
    await test_db.refresh(inst)
    assert inst.lifecycle_status == ACTIVE
    assert inst.app_id == 222


async def test_ensure_after_recheck_still_blocks_when_probe_fails(
    test_db, mock_user, monkeypatch
):
    _configure_app(monkeypatch, app_id="222")
    inst = _inst(
        user_id=mock_user.id,
        app_id=None,
        lifecycle_status=CONFIGURATION_ERROR,
        last_auth_error_category="configuration_error",
    )
    test_db.add(inst)
    await test_db.flush()
    repo = _repo(installation_id=inst.id)
    test_db.add(repo)
    await test_db.commit()

    async def fake_get_installation(_installation_id):
        return None  # deleted on GitHub

    monkeypatch.setattr(github_app_auth, "get_installation", fake_get_installation)
    with pytest.raises(ValueError, match="inaccessible"):
        await ReviewLifecycleService._ensure_review_target_usable_after_recheck(
            test_db, repo, inst, "rerun"
        )


async def test_ensure_after_recheck_skips_probe_for_known_mismatch(
    test_db, mock_user, monkeypatch
):
    _configure_app(monkeypatch, app_id="222")
    inst = _inst(
        user_id=mock_user.id,
        app_id=111,
        lifecycle_status=CONFIGURATION_ERROR,
        last_auth_error_category="app_mismatch",
    )
    test_db.add(inst)
    await test_db.flush()
    repo = _repo(installation_id=inst.id)
    test_db.add(repo)
    await test_db.commit()

    async def fail_if_called(_installation_id):
        raise AssertionError("must not probe a proven App mismatch")

    monkeypatch.setattr(github_app_auth, "get_installation", fail_if_called)
    with pytest.raises(ValueError, match="different GitHub App"):
        await ReviewLifecycleService._ensure_review_target_usable_after_recheck(
            test_db, repo, inst, "rerun"
        )


# ---------------------------------------------------------------------------
# 4. Invalid private key classification (no live GitHub call)
# ---------------------------------------------------------------------------


def test_invalid_private_key_is_configuration_error(monkeypatch):
    _configure_app(monkeypatch, private_key="definitely-not-a-pem")
    auth = GitHubAppAuth()
    with pytest.raises(GitHubConfigurationError) as excinfo:
        auth._create_app_jwt()
    assert excinfo.value.category == "configuration_error"
    assert "GITHUB_APP_PRIVATE_KEY" in excinfo.value.message
    assert "definitely-not-a-pem" not in excinfo.value.message


# ---------------------------------------------------------------------------
# 5. Stored-diff snapshot: persistence, verification, snapshot rerun
# ---------------------------------------------------------------------------


async def test_attach_and_verify_diff_snapshot(test_db, mock_user):
    from app.services.review_execution_service import (
        attach_diff_snapshot,
        diff_digest_of,
        get_execution_diff_snapshot,
        stored_diff_text,
    )

    execution = ReviewExecution(
        id=uuid.uuid4(),
        review_id=uuid.uuid4(),
        execution_number=1,
        trigger="webhook",
        status="completed",
        commit_sha=HEAD_SHA,
    )
    test_db.add(execution)
    await test_db.flush()
    assert await attach_diff_snapshot(test_db, execution.id, DIFF) is True
    await test_db.commit()
    await test_db.refresh(execution)
    assert execution.diff_digest == diff_digest_of(DIFF)
    assert execution.diff_text != DIFF  # encrypted at rest
    assert stored_diff_text(execution) == DIFF

    found = await get_execution_diff_snapshot(test_db, execution.review_id, HEAD_SHA)
    assert found is not None and found[1] == DIFF
    # A different commit must never answer from this snapshot.
    assert await get_execution_diff_snapshot(test_db, execution.review_id, "b" * 40) is None

    # Tampered content fails the digest check and is ignored.
    execution.diff_text = "fernet:v1:garbage"
    assert stored_diff_text(execution) is None


async def test_attach_diff_snapshot_rejects_oversized(test_db):
    from app.services.review_execution_service import (
        MAX_STORED_DIFF_BYTES,
        attach_diff_snapshot,
    )

    execution = ReviewExecution(
        id=uuid.uuid4(),
        review_id=uuid.uuid4(),
        execution_number=1,
        trigger="webhook",
        status="completed",
        commit_sha=HEAD_SHA,
    )
    test_db.add(execution)
    await test_db.flush()
    oversized = "x" * (MAX_STORED_DIFF_BYTES + 1)
    assert await attach_diff_snapshot(test_db, execution.id, oversized) is False
    assert execution.diff_text is None


async def test_snapshot_rerun_bypasses_installation_gate(
    test_db, mock_user, monkeypatch
):
    """Completed GitHub review + stored diff + configuration_error
    installation: rerun queues from the snapshot with zero live GitHub calls
    (no recheck probe, no PR-state fetch) and carries _snapshot identity."""
    from app.services.review_execution_service import attach_diff_snapshot

    _configure_app(monkeypatch, app_id="222", private_key=None)
    inst = _inst(
        user_id=mock_user.id,
        lifecycle_status=CONFIGURATION_ERROR,
        last_auth_error_category="configuration_error",
    )
    test_db.add(inst)
    await test_db.flush()
    repo = _repo(installation_id=inst.id)
    test_db.add(repo)
    await test_db.flush()
    pr = PullRequest(
        repo_id=repo.id,
        pr_number=9,
        title="Demo PR",
        author="owner",
        head_sha=HEAD_SHA,
        base_branch="main",
        head_branch="feature",
        status="open",
    )
    test_db.add(pr)
    await test_db.flush()
    review = Review(pr_id=pr.id, status="completed")
    test_db.add(review)
    await test_db.flush()
    execution = ReviewExecution(
        review_id=review.id,
        execution_number=1,
        trigger="webhook",
        status="completed",
        commit_sha=HEAD_SHA,
    )
    test_db.add(execution)
    await test_db.flush()
    assert await attach_diff_snapshot(test_db, execution.id, DIFF) is True
    await test_db.commit()
    await test_db.refresh(review)

    async def fail_probe(_installation_id):
        raise AssertionError("snapshot rerun must not probe GitHub")

    async def fail_get_pr(*args, **kwargs):
        raise AssertionError("snapshot rerun must not fetch live PR state")

    monkeypatch.setattr(github_app_auth, "get_installation", fail_probe)
    monkeypatch.setattr(
        "app.services.review_lifecycle.github_service.get_pull_request", fail_get_pr
    )

    captured = {}

    async def fake_enqueue(db, payload, delivery_id, **kwargs):
        captured["payload"] = payload
        captured["delivery_id"] = delivery_id

    monkeypatch.setattr(
        "app.services.review_lifecycle.enqueue_lifecycle_job", fake_enqueue
    )

    result = await review_lifecycle_service.rerun_completed_review(
        test_db, review.id, mock_user.id
    )
    assert result["status"] == "success"
    snapshot = captured["payload"]["_snapshot"]
    assert snapshot["execution_id"] == str(execution.id)
    assert snapshot["commit_sha"] == HEAD_SHA
    assert snapshot["diff_digest"]
    # The stale installation row was never consulted for recovery.
    await test_db.refresh(inst)
    assert inst.lifecycle_status == CONFIGURATION_ERROR


async def test_no_snapshot_rerun_still_validates_live_installation(
    test_db, mock_user, monkeypatch
):
    """Legacy completed review (no stored diff) keeps the live gate: a
    configuration_error installation with unconfigured credentials blocks
    with missing-variable guidance, and nothing is queued."""
    _configure_app(monkeypatch, app_id=None, private_key=None)
    inst = _inst(
        user_id=mock_user.id,
        app_id=222,
        lifecycle_status=CONFIGURATION_ERROR,
        last_auth_error_category="configuration_error",
    )
    test_db.add(inst)
    await test_db.flush()
    repo = _repo(installation_id=inst.id)
    test_db.add(repo)
    await test_db.flush()
    pr = PullRequest(
        repo_id=repo.id,
        pr_number=10,
        title="Legacy PR",
        author="owner",
        head_sha=HEAD_SHA,
        base_branch="main",
        head_branch="feature",
        status="open",
    )
    test_db.add(pr)
    await test_db.flush()
    review = Review(pr_id=pr.id, status="completed")
    test_db.add(review)
    await test_db.commit()
    await test_db.refresh(review)

    enqueued = []

    async def fake_enqueue(db, payload, delivery_id, **kwargs):
        enqueued.append(payload)

    monkeypatch.setattr(
        "app.services.review_lifecycle.enqueue_lifecycle_job", fake_enqueue
    )
    with pytest.raises(ValueError, match="GITHUB_APP_ID"):
        await review_lifecycle_service.rerun_completed_review(
            test_db, review.id, mock_user.id
        )
    assert enqueued == []
    await test_db.refresh(review)
    assert review.status == "completed"  # untouched: failure precedes queueing


async def test_worker_load_snapshot_diff_verifies_identity(
    test_db, mock_user, monkeypatch
):
    from app.queue import worker
    from app.services.review_execution_service import (
        attach_diff_snapshot,
        diff_digest_of,
    )

    execution = ReviewExecution(
        id=uuid.uuid4(),
        review_id=uuid.uuid4(),
        execution_number=1,
        trigger="webhook",
        status="completed",
        commit_sha=HEAD_SHA,
    )
    test_db.add(execution)
    await test_db.flush()
    assert await attach_diff_snapshot(test_db, execution.id, DIFF) is True
    await test_db.commit()

    class _Ctx:
        async def __aenter__(self):
            return test_db

        async def __aexit__(self, *args):
            return False

    monkeypatch.setattr(worker, "AsyncSessionLocal", lambda: _Ctx())
    payload = {
        "_snapshot": {
            "execution_id": str(execution.id),
            "diff_digest": diff_digest_of(DIFF),
            "commit_sha": HEAD_SHA,
        }
    }
    assert await worker._load_snapshot_diff(payload, HEAD_SHA) == DIFF
    # Wrong commit / wrong digest: caller must fall back to the live path.
    assert await worker._load_snapshot_diff(payload, "b" * 40) is None
    tampered = {
        "_snapshot": {
            "execution_id": str(execution.id),
            "diff_digest": "0" * 64,
            "commit_sha": HEAD_SHA,
        }
    }
    assert await worker._load_snapshot_diff(tampered, HEAD_SHA) is None
    assert await worker._load_snapshot_diff({}, HEAD_SHA) is None
