"""Admin platform / deployment capability view.

Read-only operational surface derived from the same settings that enforce
deployment policy at request time. Secrets and local filesystem paths are
never returned; local root availability is reported as a status only.
"""

from datetime import UTC, datetime

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.deps_admin import get_current_admin
from app.db.session import get_db
from app.models.api_key import ApiKey
from app.models.github import Repository
from app.models.workspace import RepositoryReviewPolicy, ReviewFindingFeedback
from app.repositories.local_paths import (
    LocalRepositoryError,
    local_repository_roots,
)
from app.schemas.admin import (
    AdminCapabilityRead,
    AdminPlatformConfigRead,
    AdminPlatformRead,
)
from app.services.platform_settings import platform_settings_service

router = APIRouter()


def _capability(
    key: str,
    label: str,
    enabled: bool,
    enforced_by: str,
    description: str,
    reason: str | None = None,
) -> dict:
    return {
        "key": key,
        "label": label,
        "enabled": enabled,
        "enforced_by": enforced_by,
        "description": description,
        "reason": reason,
    }


@router.get("/platform", response_model=AdminPlatformRead)
async def get_platform(
    db: AsyncSession = Depends(get_db),
    _admin: object = Depends(get_current_admin),
) -> AdminPlatformRead:
    mode = settings.deployment_mode()
    validated_roots: list[str] = []
    roots_error: str | None = None
    if settings.ALLOW_LOCAL_REPOSITORIES and mode != "cloud":
        try:
            validated_roots = local_repository_roots()
        except LocalRepositoryError as exc:
            roots_error = exc.message
    local_enabled = (
        settings.ALLOW_LOCAL_REPOSITORIES
        and mode != "cloud"
        and roots_error is None
    )
    if mode == "cloud":
        local_reason = "Unavailable in cloud deployment mode."
    elif not settings.ALLOW_LOCAL_REPOSITORIES:
        local_reason = "Disabled by ALLOW_LOCAL_REPOSITORIES."
    else:
        local_reason = roots_error

    openai_enabled = bool(settings.OPENAI_COMPATIBLE_ENABLED)
    flags = await platform_settings_service.get_flags(db)
    flag_statuses = {
        key: str(value.get("status") or "enabled")
        for key, value in flags.items()
    }

    source_rows = (
        await db.execute(
            select(Repository.source_kind, func.count(Repository.id))
            .where(Repository.removed_at.is_(None))
            .group_by(Repository.source_kind)
        )
    ).all()
    repository_sources = {
        str(kind or "github"): int(count or 0)
        for kind, count in source_rows
    }
    custom_total = (
        await db.execute(
            select(func.count(ApiKey.id)).where(
                ApiKey.endpoint_kind == "openai_compatible"
            )
        )
    ).scalar_one()
    custom_enabled = (
        await db.execute(
            select(func.count(ApiKey.id)).where(
                ApiKey.endpoint_kind == "openai_compatible",
                ApiKey.is_enabled == True,
            )
        )
    ).scalar_one()
    policies_total = (
        await db.execute(select(func.count(RepositoryReviewPolicy.id)))
    ).scalar_one()
    feedback_total = (
        await db.execute(select(func.count(ReviewFindingFeedback.id)))
    ).scalar_one()
    await db.execute(select(1))

    capabilities = [
        _capability(
            "local_repositories",
            "Local repositories",
            local_enabled,
            "backend registration + path resolver",
            "Register read-only repositories under an operator-approved root.",
            local_reason,
        ),
        _capability(
            "openai_compatible",
            "Custom OpenAI-compatible endpoints",
            openai_enabled,
            "backend endpoint creation + discovery",
            "Allow users to register custom OpenAI-compatible model endpoints.",
            None
            if openai_enabled
            else "Disabled by OPENAI_COMPATIBLE_ENABLED.",
        ),
        _capability(
            "private_model_endpoints",
            "Private model endpoints",
            bool(settings.ALLOW_PRIVATE_MODEL_ENDPOINTS)
            or bool(settings.model_endpoint_allowlist()),
            "SSRF policy + endpoint allowlist",
            "Permit localhost/private-network model endpoints under policy.",
            None,
        ),
        _capability(
            "github_app",
            "GitHub App",
            bool(settings.GITHUB_APP_ID and settings.GITHUB_APP_PRIVATE_KEY),
            "GitHub integration settings",
            "GitHub App authentication and repository installation sync.",
            None,
        ),
        _capability(
            "github_webhook",
            "GitHub webhooks",
            bool(settings.GITHUB_WEBHOOK_SECRET),
            "webhook signature verification",
            "Accept signed GitHub webhook deliveries.",
            None,
        ),
        _capability(
            "reviews",
            "Review workspace",
            flags.get("reviews", {}).get("status") == "enabled",
            "feature flag middleware",
            "Run repository reviews and expose the review workspace.",
            flags.get("reviews", {}).get("message"),
        ),
        _capability(
            "chat",
            "Chat",
            flags.get("chat", {}).get("status") == "enabled",
            "feature flag middleware",
            "Temporary and persistent chat surfaces.",
            flags.get("chat", {}).get("message"),
        ),
    ]

    configuration = AdminPlatformConfigRead(
        local_repo_roots_count=len(validated_roots),
        local_repo_follow_symlinks=bool(settings.LOCAL_REPO_FOLLOW_SYMLINKS),
        local_repo_allow_unc=bool(settings.LOCAL_REPO_ALLOW_UNC),
        local_repo_max_files=int(settings.LOCAL_REPO_MAX_FILES),
        local_repo_max_bytes=int(settings.LOCAL_REPO_MAX_BYTES),
        local_repo_max_path_depth=int(settings.LOCAL_REPO_MAX_PATH_DEPTH),
        openai_compatible_enabled=openai_enabled,
        allow_private_model_endpoints=bool(
            settings.ALLOW_PRIVATE_MODEL_ENDPOINTS
        ),
        model_endpoint_allowlist_count=len(settings.model_endpoint_allowlist()),
        model_endpoint_timeout_s=float(settings.MODEL_ENDPOINT_TIMEOUT_S),
        model_endpoint_max_redirects=int(settings.MODEL_ENDPOINT_MAX_REDIRECTS),
        github_app_configured=bool(
            settings.GITHUB_APP_ID and settings.GITHUB_APP_PRIVATE_KEY
        ),
        github_client_configured=bool(settings.GITHUB_CLIENT_ID),
        github_webhook_configured=bool(settings.GITHUB_WEBHOOK_SECRET),
        review_worker_enabled=bool(settings.REVIEW_WORKER_ENABLED),
        operation_worker_enabled=bool(settings.OPERATION_WORKER_ENABLED),
        redis_configured=bool(settings.REDIS_URL),
    )

    return AdminPlatformRead(
        deployment_mode=mode,
        environment=str(settings.APP_ENV),
        allowed_deployment_modes=["cloud", "self_hosted", "local"],
        capabilities=[AdminCapabilityRead(**item) for item in capabilities],
        configuration=configuration,
        feature_flags=flag_statuses,
        repository_sources=repository_sources,
        custom_endpoints_total=int(custom_total or 0),
        custom_endpoints_enabled=int(custom_enabled or 0),
        review_policies_total=int(policies_total or 0),
        feedback_total=int(feedback_total or 0),
        database="connected",
        generated_at=datetime.now(UTC),
    )
