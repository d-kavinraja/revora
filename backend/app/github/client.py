from typing import Any

import httpx

from app.github.auth import github_app_auth


class GitHubClient:
    """Client for interacting with the GitHub API."""

    async def _request_with_retry(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str],
        json: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
        attempts: int = 3,
    ) -> httpx.Response:
        """Bounded retry for idempotent GET/PATCH requests.

        Retries only transient transport failures and HTTP 429/5xx responses.
        Respects Retry-After when present and otherwise uses exponential
        backoff with jitter. Authentication/permission/validation errors are
        returned immediately.
        """
        import asyncio
        import random

        retryable_statuses = {429, 500, 502, 503, 504}
        last_error: Exception | None = None
        for attempt in range(attempts):
            try:
                async with httpx.AsyncClient(timeout=20.0) as client:
                    response = await client.request(
                        method,
                        url,
                        headers=headers,
                        json=json,
                        params=params,
                    )
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                last_error = exc
                if attempt >= attempts - 1:
                    raise
                await asyncio.sleep(min(8.0, 0.5 * (2**attempt)) + random.random() * 0.25)
                continue
            if response.status_code in retryable_statuses and attempt < attempts - 1:
                retry_after = response.headers.get("Retry-After")
                delay: float | None = None
                if retry_after:
                    try:
                        delay = float(retry_after)
                    except ValueError:
                        delay = None
                if delay is None:
                    reset = response.headers.get("X-RateLimit-Reset")
                    if reset:
                        try:
                            import time

                            delay = max(0.0, float(reset) - time.time())
                        except ValueError:
                            delay = None
                if delay is None:
                    delay = min(8.0, 0.5 * (2**attempt)) + random.random() * 0.25
                await asyncio.sleep(min(delay, 30.0))
                continue
            response.raise_for_status()
            return response
        if last_error is not None:
            raise last_error
        raise RuntimeError("GitHub request exhausted retries")

    async def get_pull_request(
        self,
        installation_id: int,
        owner: str,
        repo: str,
        pull_number: int,
    ) -> dict[str, Any]:
        """Fetch live PR metadata (used to verify the reviewed head SHA)."""
        headers = await self._get_headers(installation_id)
        url = f"https://api.github.com/repos/{owner}/{repo}/pulls/{pull_number}"
        response = await self._request_with_retry("GET", url, headers=headers)
        return response.json()

    async def _get_headers(self, installation_id: int) -> dict[str, str]:
        token = await github_app_auth.get_installation_token(installation_id)
        return {
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }

    async def create_check_run(
        self,
        installation_id: int,
        owner: str,
        repo: str,
        name: str,
        head_sha: str,
        status: str = "in_progress",
        output: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Creates a check run on a GitHub commit."""
        headers = await self._get_headers(installation_id)
        url = f"https://api.github.com/repos/{owner}/{repo}/check-runs"

        payload = {
            "name": name,
            "head_sha": head_sha,
            "status": status,
        }

        if output:
            payload["output"] = output
            if status == "completed":
                payload["conclusion"] = output.get("conclusion", "success")

        async with httpx.AsyncClient() as client:
            response = await client.post(url, headers=headers, json=payload)
            response.raise_for_status()
            return response.json()

    async def update_check_run(
        self,
        installation_id: int,
        owner: str,
        repo: str,
        check_run_id: int,
        status: str,
        output: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Updates an existing check run."""
        headers = await self._get_headers(installation_id)
        url = f"https://api.github.com/repos/{owner}/{repo}/check-runs/{check_run_id}"

        payload = {"status": status}
        if output:
            payload["output"] = output
            if status == "completed":
                payload["conclusion"] = output.get("conclusion", "success")

        async with httpx.AsyncClient() as client:
            response = await client.patch(url, headers=headers, json=payload)
            response.raise_for_status()
            return response.json()

    async def create_pr_review(
        self,
        installation_id: int,
        owner: str,
        repo: str,
        pull_number: int,
        body: str,
        event: str = "COMMENT",
        comments: list[dict[str, Any]] | None = None,
        commit_id: str | None = None,
    ) -> dict[str, Any]:
        """Submit a full PR review with summary and optional inline comments."""
        headers = await self._get_headers(installation_id)
        url = f"https://api.github.com/repos/{owner}/{repo}/pulls/{pull_number}/reviews"

        payload = {
            "body": body,
            "event": event,  # Can be APPROVE, REQUEST_CHANGES, or COMMENT
        }
        if commit_id:
            # Pin the review to the exact commit that was reviewed.
            payload["commit_id"] = commit_id

        if comments:
            payload["comments"] = comments

        async with httpx.AsyncClient() as client:
            response = await client.post(url, headers=headers, json=payload)
            response.raise_for_status()
            return response.json()

    async def create_issue_comment(
        self, installation_id: int, owner: str, repo: str, issue_number: int, body: str
    ) -> dict[str, Any]:
        """Create a top-level comment on the issue/pull request thread.

        Issue comments are editable (PATCH), so a single comment can be reused
        and updated across reruns instead of creating duplicates.
        """
        headers = await self._get_headers(installation_id)
        url = f"https://api.github.com/repos/{owner}/{repo}/issues/{issue_number}/comments"

        async with httpx.AsyncClient() as client:
            response = await client.post(url, headers=headers, json={"body": body})
            response.raise_for_status()
            return response.json()

    async def update_issue_comment(
        self, installation_id: int, owner: str, repo: str, comment_id: int, body: str
    ) -> dict[str, Any]:
        """Edit an existing issue comment (replaces its body)."""
        headers = await self._get_headers(installation_id)
        url = (
            f"https://api.github.com/repos/{owner}/{repo}/issues/comments/{comment_id}"
        )

        async with httpx.AsyncClient() as client:
            response = await client.patch(url, headers=headers, json={"body": body})
            response.raise_for_status()
            return response.json()

    async def list_pr_reviews(
        self, installation_id: int, owner: str, repo: str, pull_number: int
    ) -> list[dict[str, Any]]:
        """List all reviews submitted on a pull request."""
        headers = await self._get_headers(installation_id)
        url = f"https://api.github.com/repos/{owner}/{repo}/pulls/{pull_number}/reviews"

        reviews: list[dict[str, Any]] = []
        async with httpx.AsyncClient() as client:
            for page in range(1, 11):
                response = await client.get(
                    url,
                    headers=headers,
                    params={"per_page": 100, "page": page},
                )
                response.raise_for_status()
                batch = response.json()
                if not isinstance(batch, list) or not batch:
                    break
                reviews.extend(batch)
                if len(batch) < 100:
                    break
        return reviews

    async def update_pr_review(
        self,
        installation_id: int,
        owner: str,
        repo: str,
        pull_number: int,
        review_id: int,
        body: str,
    ) -> dict[str, Any]:
        """Update the body of an existing pull request review."""
        headers = await self._get_headers(installation_id)
        url = f"https://api.github.com/repos/{owner}/{repo}/pulls/{pull_number}/reviews/{review_id}"

        payload = {"body": body}

        async with httpx.AsyncClient() as client:
            response = await client.patch(url, headers=headers, json=payload)
            response.raise_for_status()
            return response.json()

    async def delete_pr_review(
        self,
        installation_id: int,
        owner: str,
        repo: str,
        pull_number: int,
        review_id: int,
    ) -> dict[str, Any]:
        """Delete a pull request review."""
        headers = await self._get_headers(installation_id)
        url = f"https://api.github.com/repos/{owner}/{repo}/pulls/{pull_number}/reviews/{review_id}"

        async with httpx.AsyncClient() as client:
            response = await client.delete(url, headers=headers)
            response.raise_for_status()
            return response.json()


github_client = GitHubClient()
