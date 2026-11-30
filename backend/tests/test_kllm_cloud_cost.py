"""kLLM Cloud cost policy (F-07).

Cloud cost is explicit: the table carries an owned zero-rate row, operators can
set an explicit per-token rate, and no other provider's rate is inherited.
"""

from __future__ import annotations

from app.core import config as config_module
from app.models.provider import ProviderRegistry
from app.models.token_usage import CostBudget
from app.services import kllm_cloud_catalog as catalog
from app.services.cost_estimator import cost_estimator
from app.services.model_router import model_router

CLOUD_MODEL = next(iter(catalog.CHAT_MODELS))


def _set_rates(monkeypatch, input_rate: float, output_rate: float) -> None:
    monkeypatch.setattr(
        config_module.settings, "KLLM_CLOUD_INPUT_COST_PER_1K", input_rate, raising=False
    )
    monkeypatch.setattr(
        config_module.settings, "KLLM_CLOUD_OUTPUT_COST_PER_1K", output_rate, raising=False
    )


def test_cloud_defaults_to_an_explicit_zero_rate():
    assert cost_estimator.get_rates("kllm-cloud") == {"input": 0.0, "output": 0.0}
    assert cost_estimator.estimate("kllm-cloud", 1_000_000, 1_000_000) == 0.0


def test_cloud_uses_its_explicit_configured_rate(monkeypatch):
    _set_rates(monkeypatch, 1.5, 3.0)
    assert cost_estimator.get_rates("kllm-cloud") == {"input": 1.5, "output": 3.0}
    # The display name resolves to the same explicit policy.
    assert cost_estimator.get_rates("kLLM Cloud") == {"input": 1.5, "output": 3.0}
    assert cost_estimator.estimate("kllm-cloud", 1000, 1000) == 4.5


def test_cloud_never_inherits_the_generic_fallback(monkeypatch):
    _set_rates(monkeypatch, 0.0, 0.0)
    generic = cost_estimator.get_rates("some-unknown-provider")
    cloud = cost_estimator.get_rates("kllm-cloud")
    assert cloud == {"input": 0.0, "output": 0.0}
    assert cloud != generic
    assert cost_estimator.estimate("kllm-cloud", 1000, 1000) != cost_estimator.estimate(
        "some-unknown-provider", 1000, 1000
    )


def test_cloud_rate_does_not_change_other_providers(monkeypatch):
    before = {
        provider: dict(cost_estimator.get_rates(provider))
        for provider in ("openai", "anthropic", "ollama", "kllm", "ollama_cloud")
    }
    _set_rates(monkeypatch, 9.0, 9.0)
    for provider, rates in before.items():
        assert cost_estimator.get_rates(provider) == rates
    assert cost_estimator.estimate("openai", 1000, 1000) == 0.0125


async def test_router_charges_a_cloud_route_at_the_cloud_rate(test_db, mock_user, monkeypatch):
    provider = ProviderRegistry(
        name="kllm-cloud",
        display_name="kLLM Cloud",
        slug="kllm-cloud",
        litellm_provider="kllm-cloud",
        default_model=CLOUD_MODEL,
        is_managed=True,
        status="available",
        is_enabled=True,
        priority=1,
    )
    test_db.add(provider)
    await test_db.commit()

    monkeypatch.setattr(config_module.settings, "KLLM_CLOUD_ENABLED", True, raising=False)
    _set_rates(monkeypatch, 1.0, 2.0)

    from app.services import kllm_cloud_service as cloud

    async def fake_review_models(_db):
        return [
            cloud.CloudModel(
                model_id=CLOUD_MODEL,
                display_name="Cloud Chat Model",
                kind="chat",
                approved=True,
                review_enabled=True,
                ready=True,
                reason_code="ready",
            )
        ]

    monkeypatch.setattr(cloud, "get_review_models", fake_review_models)

    routes = await model_router.route(
        test_db,
        mock_user.id,
        "code_review",
        preferred_provider="kllm-cloud",
        preferred_model=f"kllm-cloud:{CLOUD_MODEL}",
    )
    cloud_routes = [route for route in routes if route.provider == "kllm-cloud"]
    assert len(cloud_routes) == 1
    assert cloud_routes[0].model == CLOUD_MODEL
    assert cloud_routes[0].estimated_cost_per_1k == 3.0
    assert cloud_routes[0].estimated_cost_per_1k == cost_estimator.estimate(
        "kllm-cloud", 1000, 1000
    )


async def test_cloud_budget_uses_the_same_cost_policy(test_db, mock_user, monkeypatch):
    budget = CostBudget(
        user_id=mock_user.id,
        budget_type="daily",
        limit_usd=1.0,
        spent_usd=0.0,
        provider="kllm-cloud",
        is_active=True,
    )
    test_db.add(budget)
    await test_db.commit()

    # Zero-rated Cloud spends nothing, so a tiny budget still allows it.
    assert await cost_estimator.check_and_reserve_budget(
        test_db, mock_user.id, cost_estimator.estimate("kllm-cloud", 1000, 1000), provider="kllm-cloud"
    )

    _set_rates(monkeypatch, 10.0, 10.0)
    expensive = cost_estimator.estimate("kllm-cloud", 1000, 1000)
    assert expensive == 20.0
    assert not await cost_estimator.check_and_reserve_budget(
        test_db, mock_user.id, expensive, provider="kllm-cloud"
    )

