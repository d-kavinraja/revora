from fastapi import APIRouter

from app.api.v1.endpoints import (
    admin,
    analytics,
    analytics_read,
    api_keys,
    auth,
    chat,
    cost,
    dashboard,
    health,
    kllm,
    local_reviews,
    kllm_cloud,
    operations,
    persistent_chat,
    platform,
    providers,
    repositories,
    review_lifecycle,
    review_stream,
    review_workspace,
    reviews,
    routing,
    setup,
    storage,
    ui_settings,
    usage,
    verification,
    webhooks,
    workspace,
)

api_router = APIRouter()
api_router.include_router(webhooks.router, prefix="/webhooks", tags=["webhooks"])
api_router.include_router(admin.router, prefix="/admin", tags=["admin"])
# First-run setup. Public, self-disabling: it stops answering as soon as an
# administrator exists. Kept out of /admin so the admin namespace stays
# strictly authenticated.
api_router.include_router(setup.router, prefix="/setup", tags=["setup"])
api_router.include_router(platform.router, prefix="/platform", tags=["platform"])
api_router.include_router(auth.router, prefix="/auth", tags=["auth"])
api_router.include_router(workspace.router, prefix="/workspace", tags=["workspace"])
api_router.include_router(
    repositories.router, prefix="/repositories", tags=["repositories"]
)
# Local Review routes are declared with their full paths (they span
# /repositories/local/... and /reviews/...).
api_router.include_router(local_reviews.router, tags=["local-reviews"])
# review_stream must precede reviews/review_lifecycle so the literal
# /reviews/stream route wins over /reviews/{review_id}.
api_router.include_router(
    review_stream.router, prefix="/reviews", tags=["review-stream"]
)
api_router.include_router(
    review_lifecycle.router, prefix="/reviews", tags=["review-lifecycle"]
)
api_router.include_router(reviews.router, prefix="/reviews", tags=["reviews"])
api_router.include_router(review_workspace.router, tags=["review-workspace"])
api_router.include_router(dashboard.router, prefix="/dashboard", tags=["dashboard"])
api_router.include_router(api_keys.router, prefix="/api-keys", tags=["api-keys"])
api_router.include_router(operations.router, prefix="/operations", tags=["operations"])
api_router.include_router(
    ui_settings.router, prefix="/ui/settings", tags=["ui-settings"]
)
api_router.include_router(providers.router, prefix="/providers", tags=["providers"])
api_router.include_router(usage.router, prefix="/platform-usage", tags=["usage"])
api_router.include_router(storage.router, tags=["storage"])
api_router.include_router(health.router, prefix="/health", tags=["health"])
api_router.include_router(routing.router, prefix="/routing", tags=["routing"])
api_router.include_router(
    analytics.router, prefix="/platform-analytics", tags=["analytics"]
)
# Phase 3 read-side analytics: the Usage and Analytics dashboards.
api_router.include_router(
    analytics_read.router, prefix="/analytics", tags=["analytics-read"]
)
api_router.include_router(chat.router, prefix="/chat", tags=["chat"])
api_router.include_router(persistent_chat.router, prefix="/persistent-chat", tags=["persistent-chat"])
api_router.include_router(kllm.router, prefix="/kllm", tags=["kllm"])
api_router.include_router(
    kllm_cloud.router, prefix="/kllm-cloud", tags=["kllm-cloud"]
)
api_router.include_router(cost.router, prefix="/cost", tags=["cost"])
api_router.include_router(verification.router, prefix="/verify", tags=["verification"])
