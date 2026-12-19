"""Malformed api_key_id / repo_id filters are rejected instead of being dropped."""

import uuid

import pytest

ENDPOINTS = ["summary", "trend", "breakdown", "records"]


@pytest.mark.parametrize("endpoint", ENDPOINTS)
@pytest.mark.parametrize("param", ["api_key_id", "repo_id"])
def test_malformed_filter_id_is_rejected(client, endpoint, param):
    response = client.get(
        f"/api/v1/platform-usage/{endpoint}", params={param: "not-a-uuid"}
    )
    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["query", param]


# /trend is left out: its date_trunc query needs PostgreSQL.
@pytest.mark.parametrize("endpoint", ["summary", "breakdown", "records"])
@pytest.mark.parametrize("param", ["api_key_id", "repo_id"])
def test_valid_filter_id_is_accepted(client, endpoint, param):
    response = client.get(
        f"/api/v1/platform-usage/{endpoint}", params={param: str(uuid.uuid4())}
    )
    assert response.status_code == 200
