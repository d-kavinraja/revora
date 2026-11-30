"""Review history must expose the authoritative execution count for a review.

The collapsed "Review History" header shows how many executions belong to the
review before the section is expanded, so the backend payload it reads has to
carry every execution of that review (unpaginated) and nothing else.
"""


import pytest

from app.models.execution import ReviewExecution
from app.models.github import Installation, PullRequest, Repository
from app.models.review import Review
from app.services.review_lifecycle import review_lifecycle_service


async def _seed_review(test_db, mock_user, *, executions: int = 0):
    """Create one pull request with one reused review row and N executions."""
    installation = Installation(
        installation_id=987654,
        account_id=4242,
        account_login="test-org",
        account_type="Organization",
        user_id=mock_user.id,
        repository_selection="all",
        permissions={},
        events={},
    )
    test_db.add(installation)
    await test_db.flush()

    repo = Repository(
        github_id=778899,
        name="repo",
        full_name="test-org/repo",
        is_private=True,
        installation_id=installation.id,
    )
    test_db.add(repo)
    await test_db.flush()

    pr = PullRequest(
        repo_id=repo.id,
        pr_number=7,
        title="Count PR",
        author="test-org",
        head_sha="b" * 40,
        base_branch="main",
        head_branch="feature",
        status="open",
    )
    test_db.add(pr)
    await test_db.flush()

    review = Review(pr_id=pr.id, status="completed")
    test_db.add(review)
    await test_db.flush()

    for number in range(1, executions + 1):
        test_db.add(
            ReviewExecution(
                review_id=review.id,
                execution_number=number,
                trigger="webhook",
                status="completed",
                provider="openai",
                model="gpt-4o",
            )
        )
    await test_db.commit()
    await test_db.refresh(review)
    return review, pr


@pytest.mark.asyncio
async def test_history_returns_every_execution_of_the_review(test_db, mock_user):
    review, _pr = await _seed_review(test_db, mock_user, executions=24)

    history = await review_lifecycle_service.get_review_history(
        test_db, review.pr_id, review.id
    )

    # The execution list is complete: it is the authoritative total used by the
    # collapsed Review History header.
    assert len(history["executions"]) == 24
    assert [e["execution_number"] for e in history["executions"]] == list(
        range(1, 25)
    )
    # The lifecycle rows are a different collection (one reused review row) and
    # must never be mistaken for the execution count.
    assert len(history["lifecycles"]) == 1


@pytest.mark.asyncio
async def test_history_is_not_truncated_to_a_page(test_db, mock_user):
    # A single page of results would silently under-report the count.
    review, _pr = await _seed_review(test_db, mock_user, executions=34)

    history = await review_lifecycle_service.get_review_history(
        test_db, review.pr_id, review.id
    )

    assert len(history["executions"]) == 34


@pytest.mark.asyncio
async def test_history_reports_zero_executions(test_db, mock_user):
    review, _pr = await _seed_review(test_db, mock_user, executions=0)

    history = await review_lifecycle_service.get_review_history(
        test_db, review.pr_id, review.id
    )

    assert history["executions"] == []
    assert len(history["lifecycles"]) == 1


@pytest.mark.asyncio
async def test_history_excludes_executions_of_other_reviews(test_db, mock_user):
    review, pr = await _seed_review(test_db, mock_user, executions=2)

    other_pr = PullRequest(
        repo_id=pr.repo_id,
        pr_number=8,
        title="Other PR",
        author="test-org",
        head_sha="c" * 40,
        base_branch="main",
        head_branch="feature",
        status="open",
    )
    test_db.add(other_pr)
    await test_db.flush()
    other_review = Review(pr_id=other_pr.id, status="completed")
    test_db.add(other_review)
    await test_db.flush()
    for number in range(1, 6):
        test_db.add(
            ReviewExecution(
                review_id=other_review.id,
                execution_number=number,
                trigger="webhook",
                status="completed",
                provider="openai",
                model="gpt-4o",
            )
        )
    await test_db.commit()

    history = await review_lifecycle_service.get_review_history(
        test_db, review.pr_id, review.id
    )

    assert len(history["executions"]) == 2


async def test_history_endpoint_returns_the_full_execution_set(
    client, test_db, mock_user
):
    review, _pr = await _seed_review(test_db, mock_user, executions=34)

    response = client.get(f"/api/v1/reviews/{review.id}/history")

    assert response.status_code == 200, response.text
    body = response.json()
    assert len(body["executions"]) == 34
    assert len(body["history"]) == 1
    assert body["current_review_id"] == str(review.id)
