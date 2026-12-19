"""Budget ID path parameters must be validated before reaching the service.

A malformed UUID currently escapes as an unhandled ValueError, which becomes
a 500 response. These tests pin the 400 contract used by other endpoints that
take a UUID in the path.
"""


async def test_update_budget_with_malformed_id_returns_400(client):
    response = client.put(
        "/api/v1/platform-usage/budgets/not-a-uuid",
        json={"limit_usd": 1.0},
    )

    assert response.status_code == 400
    assert response.json()["detail"] == "Invalid budget ID"


async def test_delete_budget_with_malformed_id_returns_400(client):
    response = client.delete("/api/v1/platform-usage/budgets/not-a-uuid")

    assert response.status_code == 400
    assert response.json()["detail"] == "Invalid budget ID"
