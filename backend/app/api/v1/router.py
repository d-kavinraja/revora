from fastapi import APIRouter

from app.api.v1.endpoints import (
    admin,
    analytics,
    analytics_read,
    api_keys,
    auth,
    botaniq,
    chat,
    cost,
    dashboard,
    health,
    kllm,
    kllm_cloud,
    llm,
    models,
    mouthmap,
    operations,
    platform,
    persistent_chat,
    providers,
    repositories,
    review_lifecycle,
    review_stream,
    reviews,
    routing,
    stt,
    ui_settings,
    usage,
    verification,
    webhooks,
)

api_router = APIRouter()
api_router.include_router(webhooks.router, prefix="/webhooks", tags=["webhooks"])
api_router.include_router(admin.router, prefix="/admin", tags=["admin"])
api_router.include_router(platform.router, prefix="/platform", tags=["platform"])
api_router.include_router(auth.router, prefix="/auth", tags=["auth"])
api_router.include_router(
    repositories.router, prefix="/repositories", tags=["repositories"]
)
# review_stream must precede reviews/review_lifecycle so the literal
# /reviews/stream route wins over /reviews/{review_id}.
api_router.include_router(
    review_stream.router, prefix="/reviews", tags=["review-stream"]
)
api_router.include_router(
    review_lifecycle.router, prefix="/reviews", tags=["review-lifecycle"]
)
api_router.include_router(reviews.router, prefix="/reviews", tags=["reviews"])
api_router.include_router(dashboard.router, prefix="/dashboard", tags=["dashboard"])
api_router.include_router(api_keys.router, prefix="/api-keys", tags=["api-keys"])
api_router.include_router(operations.router, prefix="/operations", tags=["operations"])
api_router.include_router(
    ui_settings.router, prefix="/ui/settings", tags=["ui-settings"]
)
api_router.include_router(providers.router, prefix="/providers", tags=["providers"])
api_router.include_router(usage.router, prefix="/platform-usage", tags=["usage"])
api_router.include_router(health.router, prefix="/health", tags=["health"])
api_router.include_router(routing.router, prefix="/routing", tags=["routing"])
api_router.include_router(
    analytics.router, prefix="/platform-analytics", tags=["analytics"]
)
# Phase 3 read-side analytics: the Usage and Analytics dashboards.
api_router.include_router(
    analytics_read.router, prefix="/analytics", tags=["analytics-read"]
)
api_router.include_router(llm.router, prefix="/llm", tags=["llm"])
api_router.include_router(chat.router, prefix="/chat", tags=["chat"])
api_router.include_router(persistent_chat.router, prefix="/persistent-chat", tags=["persistent-chat"])
api_router.include_router(stt.router, prefix="/stt", tags=["stt"])
api_router.include_router(kllm.router, prefix="/kllm", tags=["kllm"])
api_router.include_router(
    kllm_cloud.router, prefix="/kllm-cloud", tags=["kllm-cloud"]
)
api_router.include_router(mouthmap.router, prefix="/mouthmap", tags=["mouthmap"])
api_router.include_router(botaniq.router, prefix="/botaniq", tags=["botaniq"])
api_router.include_router(models.router, prefix="/models", tags=["models"])
api_router.include_router(cost.router, prefix="/cost", tags=["cost"])
api_router.include_router(verification.router, prefix="/verify", tags=["verification"])
