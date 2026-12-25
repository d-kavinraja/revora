import os
import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.git_utils import GitService
from app.api.v1.endpoints.reviews import _ensure_review_access
from app.core.deps import get_current_user
from app.db.session import AsyncSessionLocal, get_db
from app.models.execution import ReviewExecution
from app.models.github import Installation, PullRequest, Repository
from app.models.review import Review
from app.models.user import User
from app.models.verification import (
    FalsePositiveReportModel,
    HallucinationReportModel,
    VerificationMetricModel,
    VerificationResultModel,
)
from app.schemas.verification import VerificationRequest
from app.security.error_sanitizer import sanitize_error_message
from app.verification.cache import verification_cache
from app.verification.engine import verification_engine

router = APIRouter()


async def _load_persisted_verification(review_id: uuid.UUID) -> dict[str, Any] | None:
    """Build the verification result from persisted rows when cache misses.

    Redis is optional in local-first deployments and the verification cache
    has a 24h TTL. Persisted verification results must remain readable after a
    restart or cache expiry.
    """
    try:
        async with AsyncSessionLocal() as db:
            latest_execution = await db.scalar(
                select(ReviewExecution.id)
                .where(ReviewExecution.review_id == review_id)
                .order_by(ReviewExecution.execution_number.desc())
                .limit(1)
            )
            stmt = select(VerificationResultModel).where(
                VerificationResultModel.review_id == review_id
            )
            if latest_execution is not None:
                stmt = stmt.where(
                    VerificationResultModel.execution_id == latest_execution
                )
            else:
                stmt = stmt.where(VerificationResultModel.execution_id.is_(None))
            rows = (
                await db.execute(
                    stmt.order_by(VerificationResultModel.created_at.desc())
                )
            ).scalars().all()
            if not rows:
                return None
            hallucination_rows = (
                await db.execute(
                    select(HallucinationReportModel).where(
                        HallucinationReportModel.verification_result_id.in_(
                            [r.id for r in rows]
                        )
                    )
                )
            ).scalars().all()
            false_positive_rows = (
                await db.execute(
                    select(FalsePositiveReportModel).where(
                        FalsePositiveReportModel.verification_result_id.in_(
                            [r.id for r in rows]
                        )
                    )
                )
            ).scalars().all()
            findings = [
                {
                    "id": r.finding_id,
                    "file_path": r.file_path,
                    "line_number": r.line_number,
                    "issue_type": str(r.category or "improvement").lower(),
                    "severity": str(r.severity or "medium").lower(),
                    "title": r.title or "",
                    "description": r.description,
                    "suggestion": [r.suggested_fix] if r.suggested_fix else [],
                    "confidence": r.confidence_score,
                    "is_verified": r.is_verified,
                    "introduced_by_pr": r.introduced_by_pr,
                    "checks_passed": [],
                    "checks_failed": [],
                    "rejection_reason": r.rejection_reason,
                }
                for r in rows
            ]
            verified = sum(1 for r in rows if r.is_verified)
            rejected = sum(1 for r in rows if not r.is_verified)
            avg_conf = (
                sum(float(r.confidence_score or 0) for r in rows if r.is_verified)
                / verified
                if verified
                else 0.0
            )
            return {
                "findings": findings,
                "total_findings": len(rows),
                "verified_count": verified,
                "rejected_count": rejected,
                "avg_confidence": avg_conf,
                "hallucination_reports": [
                    {
                        "id": str(h.id),
                        "finding_id": str(h.verification_result_id),
                        "type": h.hallucination_type,
                        "details": h.details,
                    }
                    for h in hallucination_rows
                ],
                "false_positive_reports": [
                    {
                        "id": str(fp.id),
                        "finding_id": str(fp.verification_result_id),
                        "reason_category": fp.reason_category,
                        "details": fp.details,
                    }
                    for fp in false_positive_rows
                ],
                "parse_ok": True,
                "llm_truncated": False,
                "verification_error": None,
                "untrusted_instruction_detected": False,
                "untrusted_instruction_rules": [],
                "source": "persisted",
            }
    except Exception:
        return None


async def _get_verification_payload(review_id: uuid.UUID) -> dict[str, Any] | None:
    cached = await verification_cache.get_verification_result(str(review_id))
    if cached:
        return cached
    return await _load_persisted_verification(review_id)


@router.post("/review", response_model=dict[str, Any])
async def verify_review(
    request: VerificationRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Verifies an AI-generated review against the repository.
    """
    repo_path = None
    try:
        # Authorization before any external work: verifying another tenant's
        # review would disclose its content (and cache it under their id).
        review_result = await db.execute(
            select(Review).where(Review.id == request.review_id)
        )
        review = review_result.scalars().first()
        if not review:
            raise HTTPException(status_code=404, detail="Review not found")
        await _ensure_review_access(db, review.id, current_user.id)

        # Clone the repository dynamically using GitService instead of hardcoding
        # The request schema should ideally have clone_url and token, but we assume
        # repository_url works for public repos if token is not provided.
        # Fallback to empty if not provided.
        # SSRF Protection: strictly allow only github.com HTTPS URLs
        if not request.repository_url or not request.repository_url.startswith(
            "https://github.com/"
        ):
            raise HTTPException(
                status_code=400,
                detail="Invalid repository URL. Only https://github.com/ URLs are allowed.",
            )

        try:
            repo_path = await GitService.clone_repository(
                request.repository_url, getattr(request, "token", "")
            )
        except Exception:
            # Do not reflect exception details which could expose internal network probing info
            raise HTTPException(
                status_code=400,
                detail="Failed to clone repository. Please check the URL and your access token.",
            )

        result = await verification_engine.verify(
            ai_response=request.ai_response_text,
            repo_path=repo_path,
            changed_files=request.changed_files,
            context={"review_id": str(request.review_id)},
        )

        return result.to_dict()
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=f"Verification failed: {sanitize_error_message(e)}",
        )
    finally:
        if repo_path and os.path.exists(repo_path):
            try:
                await GitService.cleanup_repository(repo_path)
            except Exception:
                pass


@router.get("/metrics", response_model=dict[str, Any])
async def get_global_metrics(current_user: User = Depends(get_current_user)):
    """
    Retrieves verification metrics scoped to the current user's installations.
    """
    try:
        async with AsyncSessionLocal() as db:
            installs = await db.execute(
                select(Installation.id).where(
                    Installation.user_id == current_user.id
                )
            )
            installation_ids = list(installs.scalars().all())
            if not installation_ids:
                return {
                    "total_findings": 0,
                    "verified_count": 0,
                    "rejected_count": 0,
                    "avg_confidence": 0.0,
                }
            repos = await db.execute(
                select(Repository.id).where(
                    Repository.installation_id.in_(installation_ids)
                )
            )
            repo_ids = list(repos.scalars().all())
            if not repo_ids:
                return {
                    "total_findings": 0,
                    "verified_count": 0,
                    "rejected_count": 0,
                    "avg_confidence": 0.0,
                }
            prs = await db.execute(
                select(PullRequest.id).where(PullRequest.repo_id.in_(repo_ids))
            )
            pr_ids = list(prs.scalars().all())
            if not pr_ids:
                return {
                    "total_findings": 0,
                    "verified_count": 0,
                    "rejected_count": 0,
                    "avg_confidence": 0.0,
                }
            reviews = await db.execute(
                select(Review.id).where(Review.pr_id.in_(pr_ids))
            )
            review_ids = list(reviews.scalars().all())
            if not review_ids:
                return {
                    "total_findings": 0,
                    "verified_count": 0,
                    "rejected_count": 0,
                    "avg_confidence": 0.0,
                }
            result = await db.execute(
                select(
                    func.sum(VerificationMetricModel.total_findings).label("total"),
                    func.sum(VerificationMetricModel.verified_findings).label(
                        "verified"
                    ),
                    func.sum(VerificationMetricModel.rejected_findings).label(
                        "rejected"
                    ),
                    func.avg(VerificationMetricModel.avg_confidence).label(
                        "avg_confidence"
                    ),
                ).where(VerificationMetricModel.review_id.in_(review_ids))
            )
            row = result.first()
            return {
                "total_findings": int(row.total) if row and row.total else 0,
                "verified_count": int(row.verified) if row and row.verified else 0,
                "rejected_count": int(row.rejected) if row and row.rejected else 0,
                "avg_confidence": (
                    float(row.avg_confidence) if row and row.avg_confidence else 0.0
                ),
            }
    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=f"Failed to fetch global metrics: {sanitize_error_message(e)}",
        )


@router.get("/hallucinations", response_model=list[dict[str, Any]])
async def get_global_hallucinations(
    limit: int = 50, current_user: User = Depends(get_current_user)
):
    """
    Retrieves recent hallucination reports for the current user's reviews.
    """
    limit = max(1, min(int(limit or 50), 100))
    try:
        async with AsyncSessionLocal() as db:
            installs = await db.execute(
                select(Installation.id).where(
                    Installation.user_id == current_user.id
                )
            )
            installation_ids = list(installs.scalars().all())
            if not installation_ids:
                return []
            repos = await db.execute(
                select(Repository.id).where(
                    Repository.installation_id.in_(installation_ids)
                )
            )
            repo_ids = list(repos.scalars().all())
            if not repo_ids:
                return []
            prs = await db.execute(
                select(PullRequest.id).where(PullRequest.repo_id.in_(repo_ids))
            )
            pr_ids = list(prs.scalars().all())
            if not pr_ids:
                return []
            reviews = await db.execute(
                select(Review.id).where(Review.pr_id.in_(pr_ids))
            )
            review_ids = list(reviews.scalars().all())
            if not review_ids:
                return []
            results = await db.execute(
                select(VerificationResultModel.id).where(
                    VerificationResultModel.review_id.in_(review_ids)
                )
            )
            verification_ids = list(results.scalars().all())
            if not verification_ids:
                return []
            result = await db.execute(
                select(HallucinationReportModel)
                .where(
                    HallucinationReportModel.verification_result_id.in_(
                        verification_ids
                    )
                )
                .order_by(HallucinationReportModel.id.desc())
                .limit(limit)
            )
            reports = result.scalars().all()
            return [
                {
                    "id": str(r.id),
                    "finding_id": str(r.verification_result_id),
                    "type": r.hallucination_type,
                    "details": r.details,
                }
                for r in reports
            ]
    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=(
                "Failed to fetch global hallucinations: "
                f"{sanitize_error_message(e)}"
            ),
        )


@router.get("/{id}", response_model=dict[str, Any])
async def get_verification_result(
    id: uuid.UUID, current_user: User = Depends(get_current_user)
):
    """
    Retrieves the verification result for a given review ID.
    """
    async with AsyncSessionLocal() as db:
        review_result = await db.execute(select(Review).where(Review.id == id))
        review = review_result.scalars().first()
        if not review:
            raise HTTPException(status_code=404, detail="Verification result not found")
        await _ensure_review_access(db, review.id, current_user.id)

    result = await _get_verification_payload(id)
    if not result:
        raise HTTPException(status_code=404, detail="Verification result not found")
    return result


@router.get("/{id}/metrics", response_model=dict[str, Any])
async def get_verification_metrics(
    id: uuid.UUID, current_user: User = Depends(get_current_user)
):
    """
    Retrieves the verification metrics for a given review ID.
    """
    async with AsyncSessionLocal() as db:
        review_result = await db.execute(select(Review).where(Review.id == id))
        review = review_result.scalars().first()
        if not review:
            raise HTTPException(status_code=404, detail="Metrics not found")
        await _ensure_review_access(db, review.id, current_user.id)

    result = await _get_verification_payload(id)
    if not result:
        raise HTTPException(status_code=404, detail="Metrics not found")

    return {
        "total_findings": result.get("total_findings", 0),
        "verified_count": result.get("verified_count", 0),
        "rejected_count": result.get("rejected_count", 0),
        "avg_confidence": result.get("avg_confidence", 0.0),
    }


@router.get("/{id}/confidence", response_model=dict[str, Any])
async def get_verification_confidence(
    id: uuid.UUID, current_user: User = Depends(get_current_user)
):
    """
    Retrieves confidence details.
    """
    async with AsyncSessionLocal() as db:
        review_result = await db.execute(select(Review).where(Review.id == id))
        review = review_result.scalars().first()
        if not review:
            raise HTTPException(status_code=404, detail="Confidence data not found")
        await _ensure_review_access(db, review.id, current_user.id)

    result = await _get_verification_payload(id)
    if not result:
        raise HTTPException(status_code=404, detail="Confidence data not found")
    return {"avg_confidence": result.get("avg_confidence", 0.0)}


@router.get("/{id}/hallucinations", response_model=list[dict[str, Any]])
async def get_verification_hallucinations(
    id: uuid.UUID, current_user: User = Depends(get_current_user)
):
    """
    Retrieves hallucination reports.
    """
    async with AsyncSessionLocal() as db:
        review_result = await db.execute(select(Review).where(Review.id == id))
        review = review_result.scalars().first()
        if not review:
            raise HTTPException(status_code=404, detail="Hallucination data not found")
        await _ensure_review_access(db, review.id, current_user.id)

    result = await _get_verification_payload(id)
    if not result:
        raise HTTPException(status_code=404, detail="Hallucination data not found")
    return result.get("hallucination_reports", [])
