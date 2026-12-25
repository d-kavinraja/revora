"""Review pipeline orchestrator.

Orchestrates the full Context Engineering review pipeline with
per-stage error handling and graceful degradation.

BYOK Architecture:
- Execution context (provider/model/key) is resolved ONCE before review starts.
- The resolved context is IMMUTABLE for the entire review.
- No provider fallback, no key cycling, no model switching.
"""

import asyncio
import logging
import os
import re
import time
import uuid
from datetime import UTC, datetime, timedelta

import httpx
from sqlalchemy import select, update

from app.ai.git_utils import GitService
from app.db.session import AsyncSessionLocal
from app.github.client import github_client
from app.github_review.generator import github_review_generator
from app.indexing.indexer import repository_indexer
from app.intelligence.engine import intelligence_engine
from app.knowledge.knowledge_store import knowledge_store
from app.models.github import Repository
from app.models.review import Review
from app.orchestrator.models import CONFIG_SOURCE_REPO, CONFIG_SOURCE_ROUTING
from app.orchestrator.orchestrator import llm_orchestrator
from app.prompt_engine.builder import prompt_builder
from app.prompt_engine.models import RepositorySize, ReviewType
from app.retrieval.engine import retrieval_engine
from app.retrieval.init import initialize_retrieval_engine
from app.retrieval.models import RetrievalConfig
from app.security.content_guard import neutralize_untrusted, sanitize_input
from app.security.error_sanitizer import sanitize_error_message
from app.services.analytics_shared import SURFACE_REVIEW
from app.services.platform_settings import platform_settings_service
from app.services.review_policy_service import (
    build_policy_rules,
    format_skill_selection_message,
    get_policy,
    select_skills_for_context,
)
from app.services.review_selection import KLLM_READINESS_KEY
from app.services.usage_recorder import (
    EVIDENCE_ESTIMATED,
    EVIDENCE_PROVIDER,
    STATUS_SUCCESS,
    UsageRecord,
    record_if_enabled,
)
from app.sse.emitter import SSEEmitter
from app.sse.events import EventType
from app.verification.diff_scope import filter_anchorable_comments
from app.verification.engine import verification_engine

logger = logging.getLogger(__name__)

# Reason codes that must survive to the review execution snapshot instead of
# being replaced by a later best-effort readiness refresh.
_AUTHORITATIVE_KLLM_REASONS = {
    "load_timeout",
    "manual_unload",
    "admin_disabled",
    "model_failed",
    "idle_unloaded",
    "review_autoload_disabled",
    "lifecycle_lock_busy",
    "lifecycle_lock_unavailable",
    "global_load_limit_busy",
    "global_load_gate_unavailable",
}

# Initialize the retrieval engine with all retrievers, scorers, and strategies
initialize_retrieval_engine()

# In-process serialisation of publication per pull request. The dispatcher
# already supersedes in-flight runs for a PR; this closes the smaller window
# where two tasks in one process could race between reconciliation and posting.
_PUBLISH_LOCKS: dict[str, asyncio.Lock] = {}


def _publish_lock(key: str) -> asyncio.Lock:
    lock = _PUBLISH_LOCKS.get(key)
    if lock is None:
        lock = asyncio.Lock()
        _PUBLISH_LOCKS[key] = lock
    return lock


class ReviewPipeline:
    """Orchestrates the full Context Engineering review pipeline.

    Each stage has independent error handling. A failure in one stage
    causes graceful degradation rather than pipeline failure.
    """

    async def execute(
        self,
        review_id: uuid.UUID,
        installation_id: int | None,
        owner: str,
        repo_name: str,
        pr_number: int | None,
        pr_title: str,
        pr_description: str,
        head_sha: str,
        diff_content: str,
        user_id: str,
        provider: str = "gemini",
        model: str | None = None,
        clone_url: str | None = None,
        token: str | None = None,
        api_key_id: str | None = None,
        config_source: str = CONFIG_SOURCE_ROUTING,
        fallback_routes: list | None = None,
        cancel_check=None,
        *,
        workspace_path: str | None = None,
        changed_files: list[str] | None = None,
        base_sha: str | None = None,
        review_source: str = "github",
        repository_id: uuid.UUID | None = None,
        repository_full_name: str | None = None,
    ) -> dict:
        """Execute the full review pipeline.

        Args:
            review_id: Review UUID.
            installation_id: GitHub installation ID.
            owner: Repository owner.
            repo_name: Repository name.
            pr_number: Pull request number.
            pr_title: PR title.
            pr_description: PR description.
            head_sha: HEAD commit SHA.
            diff_content: PR diff content.
            user_id: User UUID.
            provider: LLM provider name.
            model: Optional model override.
            clone_url: Optional clone URL for the repository.
            token: Optional GitHub token for cloning.
            fallback_routes: Optional ranked alternatives from ModelRouter,
                used only when the repository opted into fallback. The saved
                repository mapping is never changed.
            cancel_check: Optional async callable returning True when the review
                has been cancelled; checked before each LLM attempt.
            workspace_path: Local workspace to review instead of cloning a
                GitHub repository. Local Review passes the resolved checkout;
                indexing, retrieval, file inspection and verification all read
                from it.
            changed_files: Authoritative changed-file list from the change
                collector. When provided it replaces diff-header scraping, so
                renames and synthetic untracked-file blocks are attributed to
                the correct path.
            review_source: "github" (default) or "local". GitHub-only stages
                (check run, PR diff, PR publication) run only for "github".
            repository_id: Repository row for local reviews, used to resolve
                knowledge/policy without a GitHub full name.
            repository_full_name: Optional explicit full name for knowledge
                lookup (GitHub path keeps deriving it from owner/repo_name).

        Returns:
            Dict with status and metrics.
        """
        start = time.time()
        emitter = SSEEmitter(str(review_id))
        metrics = {}
        repo_path = None
        cloned_repo = False
        check_run_id = None

        # Helper to record timeline events
        async def _record_timeline(stage, status, message="", duration_ms=None):
            try:
                from app.services.timeline_recorder import record_stage

                async with AsyncSessionLocal() as tl_db:
                    await record_stage(
                        tl_db,
                        review_id,
                        stage,
                        status,
                        message=message,
                        duration_ms=duration_ms,
                    )
                    await tl_db.commit()
            except Exception as e:
                logger.warning(f"Failed to record timeline for {stage}: {e}")

        try:
            # Stage 0: Validate AI Configuration
            # This runs BEFORE any expensive operations (clone, indexing, etc.)
            # If validation fails, we stop immediately with an actionable error.
            await emitter.emit(
                "validating_ai_configuration", "running", EventType.STAGE_START
            )
            await emitter.emit_log(
                "validating_ai_configuration",
                f"Validating AI configuration: {provider}/{model}",
            )

            validation_source = {
                CONFIG_SOURCE_REPO: "Repository Configuration",
                CONFIG_SOURCE_ROUTING: "User Routing Preferences",
            }.get(config_source, "Unknown")

            await emitter.emit(
                "validating_ai_configuration",
                "completed",
                EventType.STAGE_COMPLETE,
                metrics={
                    "provider": provider,
                    "model": model,
                    "source": config_source,
                    "source_label": validation_source,
                },
            )
            await _record_timeline(
                "validating_ai_configuration",
                "completed",
                message=f"Provider: {provider}, Model: {model}",
            )

            await emitter.emit(
                "execution_context_ready",
                "completed",
                metrics={
                    "provider": provider,
                    "model": model,
                    "api_key_id": api_key_id or "",
                    "source": validation_source,
                },
            )

            # Stage 1: Prepare (create GitHub check run)
            # Only reached if validation passed
            await emitter.emit("preparing_review", "running", EventType.STAGE_START)
            await emitter.emit_log(
                "preparing_review",
                (
                    f"Starting local review of {head_sha[:8]}"
                    if review_source != "github"
                    else f"Starting review for PR #{pr_number}"
                ),
            )

            if review_source == "github" and installation_id is not None:
                try:
                    from app.github.client import GitHubClient

                    check_run = await GitHubClient().create_check_run(
                        installation_id=installation_id,
                        owner=owner,
                        repo=repo_name,
                        name="Revora AI Review",
                        head_sha=head_sha,
                        status="in_progress",
                    )
                    check_run_id = check_run.get("id")
                    # Persist the check_run_id to DB immediately so the cancel endpoint can retrieve it
                    if check_run_id:
                        async with AsyncSessionLocal() as db:
                            from sqlalchemy import update as sa_update

                            await db.execute(
                                sa_update(Review)
                                .where(Review.id == review_id)
                                .values(github_check_run_id=check_run_id)
                            )
                            await db.commit()
                            logger.info(
                                f"Saved check_run_id={check_run_id} to review {review_id}"
                            )
                except Exception as e:
                    logger.warning(f"Failed to create GitHub check run: {e}")
            else:
                # Local reviews never call GitHub. The stage completes so the
                # progress view stays truthful instead of showing a stuck step.
                await emitter.emit(
                    "preparing_review",
                    "completed",
                    EventType.STAGE_COMPLETE,
                    metrics={"source": review_source},
                )

            # Stage 2: Clone repository (GitHub) or adopt the local workspace.
            # The local workspace is never cloned and never deleted.
            if workspace_path:
                repo_path = workspace_path
                await emitter.emit(
                    "cloning_repository",
                    "completed",
                    EventType.STAGE_COMPLETE,
                    metrics={"source": "local_workspace"},
                )
            else:
                repo_path = await self._stage_clone(
                    emitter,
                    clone_url,
                    token,
                    head_sha,
                    pr_number=pr_number,
                    base_sha=base_sha,
                )
                cloned_repo = bool(repo_path)

            # Isolation invariant: never review the backend process working
            # directory when a clone or isolated workspace is unavailable.
            if not repo_path or not os.path.isdir(repo_path):
                raise RuntimeError(
                    "Repository workspace is unavailable; refusing to review "
                    "without an isolated checkout."
                )

            diff_metadata_status = "available"
            if diff_content is None:
                diff_metadata_status = "missing"
            elif not isinstance(diff_content, str):
                diff_metadata_status = "invalid"
            elif not diff_content.strip():
                diff_metadata_status = "empty"
            metrics["diff_metadata_status"] = diff_metadata_status

            # Stage 3: Intelligence analysis (if cloned)
            intelligence_data = await self._stage_intelligence(emitter, repo_path)

            # Stage 4: Indexing (if cloned)
            index = await self._stage_indexing(
                emitter, repo_path, owner, repo_name, head_sha
            )

            # Cleanup cloned repo immediately after indexing
            # (Removed early cleanup so Verification Engine can access the files)
            # Cleanup will be handled in the finally block.

            # Derive changed files once so knowledge skill selection and
            # context retrieval share the same view of the change set.
            effective_changed_files = (
                list(changed_files)
                if changed_files
                else list(
                    dict.fromkeys(
                        re.findall(r"diff --git a/(.*?) b/", diff_content or "")
                    )
                )
            )

            # Stage 5: Knowledge retrieval
            conventions, rules, repo_id = await self._stage_knowledge(
                emitter,
                owner,
                repo_name,
                repository_id=repository_id,
                repo_path=repo_path,
                repository_full_name=repository_full_name,
                intelligence_data=intelligence_data,
                changed_files=effective_changed_files,
                review_metrics=metrics,
            )

            # Stage 6: Context retrieval (reads the same workspace as indexing)
            retrieval_result = await self._stage_retrieval(
                emitter,
                index,
                diff_content,
                repo_id=repo_id,
                repo_path=repo_path,
                changed_files=changed_files,
            )

            # Stage 7: Build prompt
            prompt = await self._stage_prompt(
                emitter,
                intelligence_data,
                conventions,
                rules,
                diff_content,
                retrieval_result,
                provider,
                repo_path=repo_path,
                pr_number=pr_number or 0,
                pr_title=pr_title or "",
                pr_description=pr_description or "",
                base_sha=base_sha or "",
                head_sha=head_sha or "",
                diff_label=(
                    "local_diff" if review_source != "github" else "pull_request_diff"
                ),
            )

            # Model quality check â€” warn when a model is too weak for code review
            _WEAK_MODEL_PATTERNS = ("flash-lite", "nano", "micro")
            model_lower = (model or "").lower()
            if any(p in model_lower for p in _WEAK_MODEL_PATTERNS):
                weak_msg = (
                    f"Model '{model}' may not have sufficient reasoning capability "
                    f"for thorough code review. Consider using a stronger model "
                    f"(e.g., gemini-2.5-flash or gemini-2.5-pro) for better results."
                )
                logger.warning(
                    f"Weak model detected for review {review_id}: {weak_msg}"
                )
                await emitter.emit(
                    "model_quality_warning",
                    "warning",
                    message=weak_msg,
                    metrics={"model": model, "provider": provider},
                )

            # Stage 8: LLM call â€” primary first, then eligible fallbacks
            llm_response = await self._stage_llm(
                emitter,
                prompt,
                user_id,
                provider,
                model,
                api_key_id,
                config_source,
                fallback_routes=fallback_routes,
                cancel_check=cancel_check,
            )
            metrics.update(
                {
                    "provider": llm_response.provider,
                    "model": llm_response.model,
                    "input_tokens": llm_response.input_tokens,
                    "output_tokens": llm_response.output_tokens,
                    "estimated_cost": llm_response.estimated_cost_usd,
                }
            )

            # Stage 9: Verification
            from app.security.content_guard import detect_untrusted_instruction

            untrusted_injection, untrusted_rules = detect_untrusted_instruction(
                f"{pr_title or ''}\n{pr_description or ''}\n{diff_content or ''}"
            )
            if untrusted_injection:
                logger.warning(
                    "Untrusted instruction-like content detected in PR inputs "
                    "(rules=%s); approval will be withheld.",
                    ",".join(untrusted_rules),
                )
            verified = await self._stage_verification(
                emitter,
                llm_response.content,
                repo_path or "",
                diff_content,
                str(review_id),
                changed_files=changed_files,
                llm_truncated=bool(getattr(llm_response, "truncated", False)),
                base_sha=base_sha,
                untrusted_instruction_detected=untrusted_injection,
                untrusted_instruction_rules=untrusted_rules,
                diff_metadata_available=(
                    diff_metadata_status in ("available", "empty")
                ),
                diff_metadata_status=diff_metadata_status,
            )
            metrics.update(
                {
                    "verification_parse_ok": bool(getattr(verified, "parse_ok", True)),
                    "llm_truncated": bool(getattr(verified, "llm_truncated", False)),
                    "verification_error": getattr(
                        verified, "verification_error", None
                    ),
                    "introduced_findings": sum(
                        1
                        for f in getattr(verified, "findings", [])
                        if getattr(f, "introduced_by_pr", None) is True
                    ),
                    "preexisting_findings": sum(
                        1
                        for f in getattr(verified, "findings", [])
                        if getattr(f, "introduced_by_pr", None) is False
                    ),
                    "untrusted_instruction_detected": bool(
                        getattr(verified, "untrusted_instruction_detected", False)
                    ),
                    "untrusted_instruction_rules": list(
                        getattr(verified, "untrusted_instruction_rules", [])
                    ),
                }
            )

            # Stage 10: Generate and publish review.
            # The publish stage records its own timeline entry (completed or
            # failed) based on the actual GitHub publish result.
            publish_state: dict = {}
            # Serialise publication per PR so two runs in this process cannot
            # both decide a finding is new and post it twice. Across processes
            # the dispatcher guarantees one active run per PR.
            async with _publish_lock(f"{owner}/{repo_name}#{pr_number}"):
                review_summary_body = await self._stage_publish(
                    emitter,
                    verified,
                    pr_title,
                    installation_id,
                    owner,
                    repo_name,
                    pr_number,
                    intelligence_data,
                    llm_response,
                    start,
                    review_id=review_id,
                    cancel_check=cancel_check,
                    publish=review_source == "github" and installation_id is not None,
                    head_sha=head_sha,
                    base_sha=base_sha,
                    diff_content=diff_content,
                    publish_state=publish_state,
                )
            metrics["publish_ok"] = bool(publish_state.get("ok", True))
            metrics["inline_comments_skipped"] = int(
                publish_state.get("inline_skipped", 0)
            )

            # Save to DB
            await self._save_completed(
                review_id,
                verified,
                llm_response,
                metrics,
                start,
                user_id,
                review_summary_body,
                api_key_id,
            )

            # Complete
            duration_ms = (time.time() - start) * 1000
            await emitter.emit(
                "completed",
                "completed",
                EventType.REVIEW_COMPLETE,
                metrics={
                    "duration_ms": duration_ms,
                    **metrics,
                },
            )
            await _record_timeline(
                "pipeline_complete",
                "completed",
                message=f"Total duration: {duration_ms:.0f}ms",
                duration_ms=duration_ms,
            )

            if check_run_id:
                try:
                    from app.github.client import GitHubClient

                    incomplete = (
                        not getattr(verified, "parse_ok", True)
                        or bool(getattr(verified, "llm_truncated", False))
                        or bool(getattr(verified, "verification_error", None))
                        or bool(
                            getattr(
                                verified, "untrusted_instruction_detected", False
                            )
                        )
                    )
                    publish_ok = bool(publish_state.get("ok", True))
                    if not publish_ok:
                        conclusion = "failure"
                        title = "Revora Review Publish Failed"
                        summary = (
                            f"Review completed in {duration_ms/1000:.1f}s, but publishing "
                            f"to GitHub failed: {publish_state.get('error') or 'unknown error'}"
                        )
                    elif incomplete:
                        conclusion = "neutral"
                        title = "Revora Review Incomplete"
                        summary = (
                            f"Review ran in {duration_ms/1000:.1f}s but verification did not "
                            "complete; no approval was issued."
                        )
                    else:
                        conclusion = "success"
                        title = "Revora Review Complete"
                        summary = (
                            f"Review completed in {duration_ms/1000:.1f}s. "
                            f"{verified.verified_count} findings verified."
                        )
                    await GitHubClient().update_check_run(
                        installation_id=installation_id,
                        owner=owner,
                        repo=repo_name,
                        check_run_id=check_run_id,
                        status="completed",
                        output={
                            "title": title,
                            "summary": summary,
                            "conclusion": conclusion,
                        },
                    )
                except Exception as e:
                    logger.warning(f"Failed to update check run: {e}")

            return {"status": "success", "duration_ms": duration_ms, "metrics": metrics}

        except Exception as e:
            logger.error(f"Pipeline error: {e}", exc_info=True)
            safe_error = sanitize_error_message(e)
            await emitter.emit_error("pipeline", safe_error)

            # Preserve structured lifecycle reasons (e.g. load_timeout) so a
            # later best-effort readiness refresh cannot replace them.
            reason_code = getattr(e, "reason_code", None)
            if not isinstance(reason_code, str) or (
                reason_code not in _AUTHORITATIVE_KLLM_REASONS
            ):
                reason_code = None
            await self._save_failed(review_id, safe_error, reason_code=reason_code)

            if check_run_id:
                try:
                    from app.github.client import GitHubClient

                    await GitHubClient().update_check_run(
                        installation_id=installation_id,
                        owner=owner,
                        repo=repo_name,
                        check_run_id=check_run_id,
                        status="completed",
                        output={
                            "title": "Revora Review Failed",
                            "summary": f"Pipeline error: {safe_error}",
                            "conclusion": "failure",
                        },
                    )
                except Exception:
                    pass

            return {"status": "failed", "error": safe_error}

        finally:
            # Only a pipeline-owned clone is cleaned up. A local workspace
            # belongs to the developer and must never be deleted.
            if repo_path and cloned_repo:
                try:
                    await GitService.cleanup_repository(repo_path)
                except Exception as e:
                    logger.warning(f"Failed to cleanup repo: {e}")

    async def _stage_clone(
        self, emitter, clone_url, token, head_sha=None, *, pr_number=None, base_sha=None
    ):
        """Stage: Clone repository."""
        await emitter.emit("cloning_repository", "running", EventType.STAGE_START)

        if not clone_url or not token:
            await emitter.emit(
                "cloning_repository",
                "skipped",
                EventType.STAGE_SKIPPED,
                message="No clone URL provided",
            )
            return None

        try:
            repo_path = await GitService.clone_repository(
                clone_url, token, head_sha, pr_number=pr_number, base_sha=base_sha
            )
            await emitter.emit(
                "cloning_repository", "completed", EventType.STAGE_COMPLETE
            )
            return repo_path
        except Exception as e:
            logger.warning(f"Clone failed: {e}")
            await emitter.emit(
                "cloning_repository", "failed", EventType.STAGE_FAILED, message=str(e)
            )
            return None

    async def _stage_intelligence(self, emitter, repo_path):
        """Stage: Repository intelligence analysis."""
        if not repo_path:
            await emitter.emit(
                "analyzing_repository", "skipped", EventType.STAGE_SKIPPED
            )
            return {}

        await emitter.emit("analyzing_repository", "running", EventType.STAGE_START)

        try:
            intelligence = await intelligence_engine.analyze(repo_path)
            intelligence_data = intelligence.to_dict()
            await emitter.emit(
                "detecting_languages",
                "completed",
                metrics={"languages": len(intelligence.languages)},
            )
            await emitter.emit(
                "detecting_frameworks",
                "completed",
                metrics={"frameworks": len(intelligence.frameworks)},
            )
            await emitter.emit(
                "analyzing_architecture",
                "completed",
                metrics={
                    "pattern": (
                        intelligence.architecture.pattern
                        if intelligence.architecture
                        else "unknown"
                    )
                },
            )
            await emitter.emit(
                "analyzing_repository",
                "completed",
                EventType.STAGE_COMPLETE,
                metrics=intelligence_data,
            )
            return intelligence_data
        except Exception as e:
            logger.warning(f"Intelligence analysis failed: {e}")
            await emitter.emit(
                "analyzing_repository", "failed", EventType.STAGE_FAILED, message=str(e)
            )
            return {}

    async def _stage_indexing(self, emitter, repo_path, owner, repo_name, head_sha):
        """Stage: Code graph indexing with Redis L2 read-through cache."""
        if not repo_path:
            await emitter.emit(
                "indexing_repository", "skipped", EventType.STAGE_SKIPPED
            )
            return None

        await emitter.emit("indexing_repository", "running", EventType.STAGE_START)

        # Retrieve repo_id
        repo_id_str = f"{owner}/{repo_name}"

        try:
            from app.cache.graph_cache import graph_cache

            # Check cache
            cached_index = await graph_cache.get_index(repo_id_str, head_sha)
            if cached_index:
                await emitter.emit(
                    "indexing_repository",
                    "completed",
                    EventType.STAGE_COMPLETE,
                    metrics={"cache_hit": True},
                )
                return cached_index

            index = await repository_indexer.build_index(repo_path)

            # Save to cache
            await graph_cache.set_index(repo_id_str, index, head_sha)

            await emitter.emit("building_dependency_graph", "completed")
            await emitter.emit("building_call_graph", "completed")
            await emitter.emit("building_import_graph", "completed")
            await emitter.emit("building_ast", "completed")
            await emitter.emit(
                "indexing_repository",
                "completed",
                EventType.STAGE_COMPLETE,
                metrics={"cache_hit": False},
            )
            return index
        except Exception as e:
            logger.warning(f"Indexing failed: {e}")
            await emitter.emit(
                "indexing_repository", "failed", EventType.STAGE_FAILED, message=str(e)
            )
            return None

    async def _stage_knowledge(
        self,
        emitter,
        owner,
        repo_name,
        *,
        repository_id=None,
        repo_path=None,
        repository_full_name=None,
        intelligence_data=None,
        changed_files=None,
        review_metrics=None,
    ):
        """Stage: Knowledge retrieval and context-aware review skill selection."""
        await emitter.emit(
            "retrieving_repository_knowledge", "running", EventType.STAGE_START
        )

        conventions = ""
        rules = []
        repo = None
        skill_selection = None
        # Knowledge and review policy are read from the workspace being
        # reviewed, which is the clone for GitHub PRs and the developer's
        # checkout for Local Reviews.
        knowledge_path = repo_path or ""
        full_name = repository_full_name or f"{owner}/{repo_name}"

        try:
            async with AsyncSessionLocal() as db:
                if repository_id is not None:
                    repo = await db.get(Repository, repository_id)
                else:
                    repo_result = await db.execute(
                        select(Repository).where(Repository.full_name == full_name)
                    )
                    repo = repo_result.scalars().first()
                policy_rules: list[str] = []
                if repo:
                    conventions = await knowledge_store.load_or_generate_conventions(
                        repo.id, knowledge_path
                    )
                    rules = await knowledge_store.load_rules(repo.id)
                    try:
                        policy = await get_policy(db, repo.id)
                        skill_selection = select_skills_for_context(
                            intelligence_data=intelligence_data,
                            changed_files=changed_files,
                            policy=policy,
                        )
                        policy_rules = build_policy_rules(
                            policy, skill_selection=skill_selection
                        )
                    except Exception as policy_exc:
                        skill_selection = None
                        logger.warning(
                            f"Review policy could not be applied for repo {repo.id}: {policy_exc}"
                        )
                if skill_selection is None:
                    skill_selection = select_skills_for_context(
                        intelligence_data=intelligence_data,
                        changed_files=changed_files,
                        policy=None,
                    )
                    policy_rules = build_policy_rules(
                        None, skill_selection=skill_selection
                    )
                rules = list(rules or []) + policy_rules

            selection_payload = skill_selection.to_dict()
            if review_metrics is not None:
                review_metrics["review_skills"] = selection_payload
            await emitter.emit("retrieving_repository_knowledge", "completed")
            await emitter.emit(
                "loading_repository_rules",
                "completed",
                message=format_skill_selection_message(skill_selection),
                metrics=selection_payload,
            )
        except Exception as e:
            logger.warning(f"Knowledge retrieval failed: {e}")
            if skill_selection is None:
                skill_selection = select_skills_for_context(
                    intelligence_data=intelligence_data,
                    changed_files=changed_files,
                    policy=None,
                )
                rules = list(rules or []) + build_policy_rules(
                    None, skill_selection=skill_selection
                )
            if review_metrics is not None:
                review_metrics["review_skills"] = skill_selection.to_dict()
            await emitter.emit(
                "retrieving_repository_knowledge",
                "failed",
                EventType.STAGE_FAILED,
                message=str(e),
            )

        return conventions, rules, repo.id if repo else None

    async def _stage_retrieval(
        self,
        emitter,
        index,
        diff_content,
        repo_id=None,
        budget=16000,
        *,
        repo_path=None,
        changed_files=None,
    ):
        """Stage: Context retrieval."""
        await emitter.emit("finding_related_files", "running", EventType.STAGE_START)

        if not index:
            await emitter.emit(
                "finding_related_files", "skipped", EventType.STAGE_SKIPPED
            )
            return None

        try:
            import re

            if not changed_files:
                changed_files = list(
                    set(re.findall(r"diff --git a/(.*?) b/", diff_content))
                )

            config = RetrievalConfig(budget=budget)
            retrieval_engine.configure(config)

            # Read from the workspace actually under review. The GitHub path
            # used to pass "." (the process CWD); the clone path is now
            # explicit, and Local Review reads the developer's checkout.
            retrieval_result = await retrieval_engine.retrieve(
                list(changed_files), repo_path or "", index, diff_content
            )

            await emitter.emit(
                "finding_related_files",
                "completed",
                metrics={
                    "total_tokens": retrieval_result.total_tokens,
                    "fallback": retrieval_result.fallback_used,
                },
            )
            await emitter.emit("ranking_context", "completed")
            await emitter.emit("compressing_context", "completed")
            return retrieval_result
        except Exception as e:
            logger.warning(f"Context retrieval failed: {e}")
            await emitter.emit(
                "finding_related_files",
                "failed",
                EventType.STAGE_FAILED,
                message=str(e),
            )
            return None

    async def _stage_prompt(
        self,
        emitter,
        intelligence_data,
        conventions,
        rules,
        diff_content,
        retrieval_result,
        provider="gemini",
        *,
        repo_path=None,
        pr_number=0,
        pr_title="",
        pr_description="",
        base_sha="",
        head_sha="",
        diff_label="pull_request_diff",
    ):
        """Stage: Prompt building."""
        await emitter.emit("building_prompt", "running", EventType.STAGE_START)

        try:
            # The diff is repository-controlled: redact secrets, remove
            # high-confidence injection instructions, and fence it as
            # untrusted data so it cannot masquerade as instructions.
            safe_diff, removed = neutralize_untrusted(sanitize_input(diff_content))
            if removed:
                await emitter.emit(
                    "building_prompt",
                    "warning",
                    message=(
                        "Prompt-injection instructions were removed from the "
                        "change diff before review."
                    ),
                )
            safe_label = (
                "untrusted_local_diff"
                if diff_label == "local_diff"
                else "untrusted_pull_request_diff"
            )
            # A PR can contain the literal closing tag or code fences; strip
            # them so repository text cannot break out of the untrusted block.
            safe_diff = safe_diff.replace(f"</{safe_label}>", "[closing-tag-removed]")
            safe_diff = safe_diff.replace("<" + safe_label, "[opening-tag-removed]")
            repo_size = self._prompt_repo_size(intelligence_data or {})
            token_budget = self._prompt_token_budget()
            prompt = await prompt_builder.compile(
                review_type=ReviewType.PR_REVIEW,
                repo_path=repo_path or "",
                diff_content=(
                    f"<{safe_label}>\n"
                    f"{safe_diff}\n"
                    f"</{safe_label}>"
                ),
                retrieval_result=retrieval_result,
                intelligence_data=intelligence_data or {},
                conventions=conventions or "",
                rules=rules or [],
                provider=provider,
                pr_number=pr_number or 0,
                pr_title=pr_title or "",
                pr_description=pr_description or "",
                base_sha=base_sha or "",
                head_sha=head_sha or "",
                repo_size=repo_size,
                token_budget=token_budget,
            )

            await emitter.emit(
                "building_prompt", "completed", metrics={"tokens": prompt.total_tokens}
            )
            return prompt
        except Exception as e:
            logger.warning(f"Prompt building failed: {e}")
            await emitter.emit(
                "building_prompt", "failed", EventType.STAGE_FAILED, message=str(e)
            )
            raise  # This is critical - cannot proceed without prompt

    async def _resolve_review_output_limit(self, provider, model, prompt):
        """Resolve a model-aware output cap for review generation.

        The provider's default output limit may be far smaller than the model's
        real capability (for example Groq's 2048-token default), truncating a
        structured JSON review mid-finding. Use the discovered model capability
        when known, bounded by the remaining context window. Unknown capability
        stays unknown â€” no arbitrary blanket limit is invented.
        """
        try:
            from app.ai.model_registry import (
                canonical_registry,
                resolve_model_capabilities,
            )

            caps = None
            try:
                async with AsyncSessionLocal() as db:
                    caps = await resolve_model_capabilities(db, provider, model)
            except Exception:
                caps = None

            canonical = canonical_registry.resolve(provider, model)
            if canonical is None:
                # Standalone worker processes do not run app.main lifespan
                # startup, so the in-memory catalogue may be empty. Bootstrap it
                # from the bundled LiteLLM metadata before deciding the cap.
                canonical_registry.discover_models()
                canonical = canonical_registry.resolve(provider, model)
            max_output = (
                caps.max_output_tokens
                if caps is not None and caps.output_verified
                else None
            ) or getattr(canonical, "max_output_tokens", None)
            if not max_output or int(max_output) <= 0:
                return None

            window = (
                caps.input_window if caps is not None else None
            ) or getattr(canonical, "context_window", None)
            prompt_tokens = int(getattr(prompt, "total_tokens", 0) or 0)
            limit = int(max_output)
            if window:
                # Leave a margin for role framing and avoid consuming the input
                # window with the output reserve.
                available = int(window) - prompt_tokens - 512
                limit = min(limit, max(256, available))
            return max(256, limit)
        except Exception as exc:
            logger.debug("Could not resolve model output limit: %s", exc)
            return None

    async def _stage_llm(
        self,
        emitter,
        prompt,
        user_id,
        provider,
        model,
        api_key_id=None,
        config_source="user_routing",
        fallback_routes=None,
        cancel_check=None,
    ):
        """Stage: LLM call â€” primary first, then repository-approved fallbacks."""
        await emitter.emit("sending_request_to_llm", "running", EventType.STAGE_START)

        try:
            generation_cap = await self._resolve_review_output_limit(
                provider, model, prompt
            )
            llm_response = await llm_orchestrator.complete(
                prompt=prompt,
                user_id=user_id,
                config_source=config_source,
                preferred_provider=provider,
                preferred_model=model,
                api_key_id=api_key_id,
                callback=emitter.emit,
                fallback_routes=fallback_routes,
                cancel_check=cancel_check,
                feature="code_review",
                max_output_tokens=generation_cap
            )
            await emitter.emit(
                "receiving_ai_response",
                "completed",
                metrics={
                    "provider": llm_response.provider,
                    "model": llm_response.model,
                    "tokens": llm_response.input_tokens + llm_response.output_tokens,
                },
            )
            return llm_response
        except Exception as e:
            logger.error(f"LLM call failed: {e}")
            await emitter.emit(
                "sending_request_to_llm",
                "failed",
                EventType.STAGE_FAILED,
                message=str(e),
            )
            raise  # This is critical - cannot proceed without LLM response

    @staticmethod
    def _prompt_repo_size(intelligence_data: dict) -> RepositorySize:
        try:
            files = int(intelligence_data.get("file_count") or 0)
            lines = int(intelligence_data.get("total_lines") or 0)
        except (TypeError, ValueError):
            files = lines = 0
        if files >= 5000 or lines >= 500_000:
            return RepositorySize.ENTERPRISE
        if files >= 1500 or lines >= 150_000:
            return RepositorySize.MONOREPO
        if files >= 400 or lines >= 40_000:
            return RepositorySize.LARGE
        if files and files < 80 and lines < 5_000:
            return RepositorySize.SMALL
        return RepositorySize.MEDIUM

    @staticmethod
    def _prompt_token_budget() -> int:
        raw = os.environ.get("REVIEW_PROMPT_TOKEN_BUDGET", "16000")
        try:
            value = int(str(raw).strip())
        except (TypeError, ValueError):
            value = 16000
        return max(4000, min(64000, value))

    async def _stage_verification(
        self,
        emitter,
        ai_response,
        repo_path,
        diff_content,
        review_id=None,
        *,
        changed_files=None,
        llm_truncated=False,
        base_sha=None,
        untrusted_instruction_detected=False,
        untrusted_instruction_rules=None,
        diff_metadata_available=True,
        diff_metadata_status="available",
    ):
        """Stage: Verification."""
        await emitter.emit(
            "running_verification_agent", "running", EventType.STAGE_START
        )

        try:
            import re

            # Resolve the execution this verification belongs to so findings
            # are attributed to a concrete run (nullable for safety).
            execution_id = None
            try:
                import uuid as _uuid

                from app.services.review_execution_service import (
                    get_latest_execution,
                )

                rid_uuid = _uuid.UUID(str(review_id))
                async with AsyncSessionLocal() as db:
                    latest_exec = await get_latest_execution(db, rid_uuid)
                    execution_id = latest_exec.id if latest_exec else None
            except Exception as exc:
                logger.warning(
                    f"Could not resolve execution id for verification of {review_id}: {exc}"
                )

            if not changed_files:
                changed_files = list(
                    set(re.findall(r"diff --git a/(.*?) b/", diff_content))
                )
            verified = await verification_engine.verify(
                ai_response,
                repo_path,
                list(changed_files),
                context={
                    "review_id": review_id,
                    "execution_id": execution_id,
                    "diff_content": diff_content,
                    "llm_truncated": bool(llm_truncated),
                    "base_sha": base_sha,
                    "untrusted_instruction_detected": bool(
                        untrusted_instruction_detected
                    ),
                    "untrusted_instruction_rules": list(
                        untrusted_instruction_rules or []
                    ),
                    "diff_metadata_available": bool(diff_metadata_available),
                    "diff_metadata_status": diff_metadata_status,
                },
            )
            await emitter.emit("removing_hallucinations", "completed")
            await emitter.emit("deduplicating_findings", "completed")
            await emitter.emit("ranking_severity", "completed")
            await emitter.emit(
                "running_verification_agent", "completed", metrics=verified.to_dict()
            )
            return verified
        except Exception as e:
            logger.warning(f"Verification failed: {e}")
            await emitter.emit(
                "running_verification_agent",
                "failed",
                EventType.STAGE_FAILED,
                message=str(e),
            )
            # Fail closed: an exception here is NOT an empty clean review.
            from app.verification.models import VerificationResult

            return VerificationResult(
                findings=[],
                verified_count=0,
                rejected_count=0,
                parse_ok=False,
                llm_truncated=bool(llm_truncated),
                verification_error=sanitize_error_message(e),
                untrusted_instruction_detected=bool(
                    untrusted_instruction_detected
                ),
                untrusted_instruction_rules=list(
                    untrusted_instruction_rules or []
                ),
            )

    async def _publish_or_update_pr_review(
        self,
        installation_id,
        owner,
        repo,
        pr_number,
        body,
        event,
        comments=None,
        commit_id=None,
    ):
        """Publish this review for the reviewed commit.

        GitHub does not allow adding inline comments to an existing review via
        PATCH, so when there are inline comments a new commit-pinned review is
        created (the editable summary lives in the single top-level issue
        comment). With no inline comments the previous review body is updated
        in place as before to avoid stacking empty reviews.
        """
        previous_review_id = None
        try:
            existing = await github_client.list_pr_reviews(
                installation_id=installation_id,
                owner=owner,
                repo=repo,
                pull_number=pr_number,
            )
            for rv in sorted(
                existing, key=lambda r: r.get("submitted_at") or "", reverse=True
            ):
                if (rv.get("body") or "").startswith("Revora AI Review"):
                    previous_review_id = rv.get("id")
                    break
        except Exception as e:
            # A failed list request must never fall through to creating a
            # new review â€” that would stack duplicates on every transient
            # failure. Surface the error so the review is marked failed.
            logger.warning(f"Failed to list previous PR reviews: {e}")
            raise

        if previous_review_id and not comments:
            import httpx

            try:
                await github_client.update_pr_review(
                    installation_id=installation_id,
                    owner=owner,
                    repo=repo,
                    pull_number=pr_number,
                    review_id=previous_review_id,
                    body=body,
                )
                logger.info(
                    f"Updated existing PR review {previous_review_id} on PR #{pr_number}"
                )
                return previous_review_id
            except httpx.HTTPStatusError as e:
                if e.response.status_code == 404:
                    # The previous Revora review was deleted or dismissed;
                    # create a fresh one.
                    logger.info(
                        f"Previous Revora review {previous_review_id} no longer exists on PR "
                        f"#{pr_number}; creating a new review"
                    )
                else:
                    # Transient/server-side failure: do NOT create a duplicate
                    # review â€” surface the failure so the review is marked
                    # failed instead of stacking another Revora review.
                    logger.warning(
                        f"Failed to update PR review {previous_review_id} (HTTP "
                        f"{e.response.status_code}); not creating a duplicate review"
                    )
                    raise

        create_kwargs = {
            "installation_id": installation_id,
            "owner": owner,
            "repo": repo,
            "pull_number": pr_number,
            "body": body,
            "event": event,
            "comments": comments,
        }
        if commit_id:
            create_kwargs["commit_id"] = commit_id
        created = await github_client.create_pr_review(**create_kwargs)
        return created.get("id")

    async def _stage_publish(
        self,
        emitter,
        verified,
        pr_title,
        installation_id,
        owner,
        repo_name,
        pr_number,
        intelligence_data,
        llm_response,
        start,
        review_id=None,
        cancel_check=None,
        publish=True,
        head_sha=None,
        base_sha=None,
        diff_content=None,
        publish_state=None,
    ):
        """Stage: Generate and publish review.

        Publishes a SINGLE top-level Revora summary comment per pull request.
        On the first run the comment is created; on reruns it is EDITED
        (PATCH) so the PR never accumulates duplicate top-level comments.
        Inline comments are posted as PR review comments (positional).
        Returns the review summary body unconditionally once generated â€”
        publish errors degrade gracefully and never swallow the body.
        """
        await emitter.emit(
            "generating_review_summary", "running", EventType.STAGE_START
        )

        review_summary = None
        try:
            usage_stats = llm_orchestrator.get_total_usage()
            review_summary = await github_review_generator.generate(
                verified=verified,
                pr_title=pr_title,
                repo_summary=str(intelligence_data),
                usage_stats=usage_stats,
                duration_ms=(time.time() - start) * 1000,
                reviewed_commit=head_sha,
            )
            await emitter.emit("generating_review_summary", "completed")
            await emitter.emit("formatting_github_review", "completed")
        except Exception as e:
            logger.warning(f"Review generation failed: {e}")
            await emitter.emit(
                "generating_review_summary",
                "failed",
                EventType.STAGE_FAILED,
                message=str(e),
            )
            return None

        body = review_summary.body

        if publish_state is not None:
            publish_state.update({"ok": True, "inline_skipped": 0, "error": None})
        if not publish:
            # Local Review: the summary is still generated and persisted on the
            # execution, but nothing is published to GitHub.
            await emitter.emit(
                "publishing_review",
                "completed",
                EventType.STAGE_COMPLETE,
                message=(
                    "Local review â€” findings are available in Revora only. "
                    "Nothing was published to GitHub."
                ),
            )
            return body

        # Final publication guard: never publish results for a commit that is
        # no longer the PR head when this review reaches the publication stage.
        if publish and head_sha and installation_id and pr_number:
            try:
                get_pr = getattr(github_client, "get_pull_request", None)
                if callable(get_pr):
                    meta = get_pr(
                        installation_id=installation_id,
                        owner=owner,
                        repo=repo_name,
                        pull_number=pr_number,
                    )
                    if asyncio.iscoroutine(meta):
                        meta = await meta
                    if isinstance(meta, dict):
                        live_head = (meta.get("head") or {}).get("sha")
                        if (
                            isinstance(live_head, str)
                            and live_head
                            and live_head != head_sha
                        ):
                            stale_error = (
                                "Stale review: PR head moved from "
                                f"{head_sha[:12]} to {live_head[:12]}."
                            )
                            if publish_state is not None:
                                publish_state.update(
                                    {
                                        "ok": False,
                                        "stale": True,
                                        "error": stale_error,
                                    }
                                )
                            await emitter.emit(
                                "publishing_review",
                                "failed",
                                EventType.STAGE_FAILED,
                                message=stale_error,
                            )
                            await self._record_publish_timeline(
                                review_id, "failed", message=stale_error
                            )
                            return body
            except Exception as stale_exc:
                stale_error = f"PR head re-check failed before publication: {stale_exc}"
                if publish_state is not None:
                    publish_state.update(
                        {"ok": False, "stale": False, "error": stale_error}
                    )
                await emitter.emit(
                    "publishing_review",
                    "failed",
                    EventType.STAGE_FAILED,
                    message=stale_error,
                )
                await self._record_publish_timeline(
                    review_id, "failed", message=stale_error
                )
                return body

        # Anchor inline comments to lines that actually exist on the RIGHT
        # side of the reviewed diff. Invalid anchors are skipped individually
        # instead of failing the whole review publication.
        from app.services.analytics_shared import finding_fingerprint

        candidates = []
        findings_for_comments = list(getattr(verified, "findings", []))
        comments = list(review_summary.comments)
        if len(comments) != len(findings_for_comments):
            # The generator emits one comment per finding. If that ever stops
            # being true, do not pair comments with the wrong findings: fall
            # back to no fingerprints (no cross-run suppression) for the tail.
            logger.warning(
                "Comment/finding count mismatch (%s vs %s); fingerprints limited to the paired prefix",
                len(comments),
                len(findings_for_comments),
            )
        for index, c in enumerate(comments):
            finding = (
                findings_for_comments[index]
                if index < len(findings_for_comments)
                else None
            )
            candidates.append(
                {
                    "path": c.path,
                    "body": c.body,
                    "line": c.line,
                    "side": getattr(c, "side", "RIGHT") or "RIGHT",
                    "_fingerprint": (
                        finding_fingerprint(
                            c.path, finding.issue_type, finding.description
                        )
                        if finding is not None
                        else ""
                    ),
                }
            )
        kept, inline_skipped = filter_anchorable_comments(candidates, diff_content)
        github_comments = [
            {k: v for k, v in comment.items() if k != "_fingerprint"}
            for comment in kept
        ]
        comment_fingerprints = [comment["_fingerprint"] for comment in kept]
        # Reconcile against all verified findings, not only comments that
        # happened to remain anchorable in the diff. A finding that could not
        # be anchored is UNCERTAIN/unanchorable, not proof that it was fixed.
        all_finding_fingerprints = [
            finding_fingerprint(f.file_path, f.issue_type, f.description)
            for f in findings_for_comments
            if getattr(f, "is_verified", False)
        ]
        if publish_state is not None:
            publish_state["inline_skipped"] = inline_skipped

        # Cross-run reconciliation: never re-post a finding the PR already
        # carries from its most recent previous run, and report findings that
        # disappeared since then. Best-effort by design - a reconciliation
        # failure must not block publication or corrupt local state.
        resolved_note = ""
        if review_id is not None:
            try:
                reconciliation = await self._reconcile_publish_candidates(
                    review_id, all_finding_fingerprints
                )
                if reconciliation.suppressed:
                    kept_comments = []
                    kept_fingerprints = []
                    for comment, fingerprint in zip(
                        github_comments, comment_fingerprints
                    ):
                        if reconciliation.suppress(fingerprint):
                            continue
                        kept_comments.append(comment)
                        kept_fingerprints.append(fingerprint)
                    suppressed = len(github_comments) - len(kept_comments)
                    github_comments = kept_comments
                    comment_fingerprints = kept_fingerprints
                    if publish_state is not None:
                        publish_state["inline_duplicates_suppressed"] = suppressed
                if reconciliation.resolved:
                    lines = [
                        "### Resolved Since Previous Review\n",
                        (
                            "These findings were reported in the previous run and "
                            "were not reported now (fixed, or no longer detected):\n"
                        ),
                    ]
                    for item in reconciliation.resolved[:10]:
                        lines.append(
                            f"- `{item['file_path']}` - {item['severity'].upper()}: "
                            f"{item['title'] or item['description'][:120]}"
                        )
                    resolved_note = "\n".join(lines)
            except Exception as exc:
                logger.warning(
                    f"Cross-run reconciliation skipped for review {review_id}: {exc}"
                )
        if resolved_note:
            body = f"{body}\n\n{resolved_note}"

        # Publish to GitHub
        # Cancellation checkpoint before publishing begins.
        if cancel_check is not None:
            try:
                if await cancel_check():
                    await emitter.emit("publishing_review", "cancelled", EventType.STAGE_FAILED, message="Cancelled before publishing")
                    raise asyncio.CancelledError()
            except Exception:
                pass
        await emitter.emit("publishing_review", "running", EventType.STAGE_START)
        try:
            # 1. Upsert the single top-level summary comment (create-or-update).
            #    Editing a stored comment ID prevents duplicate Revora comments.
            # Cancellation checkpoint before summary comment upsert.
            if cancel_check is not None:
                try:
                    if await cancel_check():
                        await emitter.emit("publishing_review", "cancelled", EventType.STAGE_FAILED, message="Cancelled before summary comment")
                        raise asyncio.CancelledError()
                except Exception:
                    pass
            summary_comment_id = await self._upsert_summary_comment(
                installation_id=installation_id,
                owner=owner,
                repo=repo_name,
                pr_number=pr_number,
                body=body,
                review_id=review_id,
            )
            if not summary_comment_id:
                if publish_state is not None:
                    publish_state.update(
                        {
                            "ok": False,
                            "error": "Failed to publish the review summary comment.",
                        }
                    )
                await emitter.emit(
                    "publishing_review",
                    "failed",
                    EventType.STAGE_FAILED,
                    message="Failed to publish the review summary comment.",
                )
                return body

            # 2. Post the PR review (event: APPROVE/REQUEST_CHANGES/COMMENT) with
            #    any inline comments. The summary lives in the top-level comment,
            #    so the review body stays minimal to avoid duplicating it in the
            #    conversation. A review is always posted so the event signal is
            #    preserved even when a PR has no inline comments. Previous
            #    Revora PR reviews are EDITED (PATCH) so GitHub never accumulates
            #    duplicate review objects.
            review_body = "Revora AI Review â€” full summary in the comment above."
            publish_ok = True
            publish_error = ""
            try:
                if cancel_check is not None and await cancel_check():
                    await emitter.emit("publishing_review", "cancelled", EventType.STAGE_FAILED, message="Cancelled before PR review")
                    raise asyncio.CancelledError()
                await self._publish_or_update_pr_review(
                    installation_id=installation_id,
                    owner=owner,
                    repo=repo_name,
                    pr_number=pr_number,
                    body=review_body,
                    event=review_summary.event,
                    comments=github_comments or None,
                    commit_id=head_sha,
                )
            except Exception as e:
                logger.error(f"Failed to publish inline comments to GitHub: {e}")
                publish_error = str(e)
                # The fallback only helps when dropping the inline comments is
                # what unblocks publishing â€” skip it when there were none.
                if github_comments:
                    logger.info(
                        "Attempting to publish review without inline comments as fallback"
                    )
                    try:
                        await self._publish_or_update_pr_review(
                            installation_id=installation_id,
                            owner=owner,
                            repo=repo_name,
                            pr_number=pr_number,
                            body=review_body,
                            event=review_summary.event,
                            comments=None,
                            commit_id=head_sha,
                        )
                        publish_ok = True
                        publish_error = ""
                        if publish_state is not None:
                            publish_state["inline_skipped"] = len(github_comments)
                    except Exception as fallback_e:
                        logger.error(f"Fallback publish also failed: {fallback_e}")
                        publish_ok = False
                        publish_error = str(fallback_e)
                else:
                    publish_ok = False

            if publish_state is not None:
                publish_state["ok"] = publish_ok
                publish_state["error"] = publish_error or None
            await emitter.emit(
                "publishing_review",
                "completed" if publish_ok else "failed",
                EventType.STAGE_COMPLETE if publish_ok else EventType.STAGE_FAILED,
                message=publish_error or None,
            )
            await self._record_publish_timeline(
                review_id,
                "completed" if publish_ok else "failed",
                message=publish_error or None,
            )
        except Exception as e:
            if publish_state is not None:
                publish_state["ok"] = False
                publish_state["error"] = str(e)
            logger.error(f"Failed to publish review to GitHub: {e}")
            await emitter.emit(
                "publishing_review", "failed", EventType.STAGE_FAILED, message=str(e)
            )
            await self._record_publish_timeline(review_id, "failed", message=str(e))

        return body

    async def _reconcile_publish_candidates(self, review_id, fingerprints):
        """Compare this run's findings with the PR's previous run.

        Isolated in its own session so the publish path stays testable and a
        reconciliation failure can never block publication.
        """
        from app.verification.reconciliation import reconcile_previous_findings

        async with AsyncSessionLocal() as db:
            return await reconcile_previous_findings(db, review_id, fingerprints)

    async def _record_publish_timeline(self, review_id, status, message=None):
        """Record the publishing_review stage in the review timeline.

        Mirrors the behavior of execute()'s _record_timeline helper, but is a
        class method so it is callable from _stage_publish where the actual
        publish result (success/failure) is known.
        """
        try:
            from app.services.timeline_recorder import record_stage

            async with AsyncSessionLocal() as tl_db:
                await record_stage(
                    tl_db, review_id, "publishing_review", status, message=message or ""
                )
                await tl_db.commit()
        except Exception as e:
            logger.warning(f"Failed to record timeline for publishing_review: {e}")

    async def _upsert_summary_comment(
        self,
        installation_id: int,
        owner: str,
        repo: str,
        pr_number: int,
        body: str,
        review_id=None,
    ):
        """Create or update the single top-level Revora summary comment for a PR.

        Finds the most recent prior review for the same pull request that
        already stored a ``github_comment_id`` and EDITS that comment; otherwise
        creates a new one. Returns the GitHub comment id (or None on failure).
        """
        prev_comment_id = None
        try:
            if review_id:
                async with AsyncSessionLocal() as db:
                    cur_res = await db.execute(
                        select(Review).where(Review.id == review_id)
                    )
                    cur_review = cur_res.scalars().first()
                    if cur_review and cur_review.github_comment_id:
                        # Single review row per PR lifecycle: the row itself
                        # persists the comment id across reruns.
                        prev_comment_id = cur_review.github_comment_id
                    if not prev_comment_id and cur_review:
                        # Legacy fallback: a comment id stored on an older row.
                        prev_res = await db.execute(
                            select(Review)
                            .where(
                                Review.pr_id == cur_review.pr_id,
                                Review.github_comment_id.isnot(None),
                            )
                            .order_by(Review.created_at.desc())
                            .limit(1)
                        )
                        prev = prev_res.scalars().first()
                        if prev:
                            prev_comment_id = prev.github_comment_id
        except Exception as e:
            # Without a reliable previous-comment lookup, creating a new
            # comment could duplicate an existing one. Fail the publish stage.
            logger.warning(f"Failed to look up previous Revora comment: {e}")
            raise

        comment_id = None
        try:
            if prev_comment_id:
                try:
                    await github_client.update_issue_comment(
                        installation_id=installation_id,
                        owner=owner,
                        repo=repo,
                        comment_id=prev_comment_id,
                        body=body,
                    )
                    comment_id = prev_comment_id
                    logger.info(
                        f"Updated existing Revora comment {prev_comment_id} on PR #{pr_number}"
                    )
                except httpx.HTTPStatusError as e:
                    if e.response.status_code == 404:
                        # Confirmed missing: a replacement keeps exactly one
                        # current Revora summary comment on the PR.
                        logger.info(
                            "Previous Revora comment %s no longer exists; "
                            "creating a replacement",
                            prev_comment_id,
                        )
                    else:
                        # Transient, permission or rate-limit failures must not
                        # create a duplicate summary comment.
                        logger.warning(
                            "Failed to update Revora comment %s (HTTP %s); "
                            "not creating a duplicate",
                            prev_comment_id,
                            e.response.status_code,
                        )
                        raise
                except httpx.TimeoutException:
                    logger.warning(
                        "Timed out updating Revora comment %s; not creating a duplicate",
                        prev_comment_id,
                    )
                    raise
                except Exception:
                    logger.warning(
                        "Ambiguous result updating Revora comment %s; not creating a duplicate",
                        prev_comment_id,
                    )
                    raise

            if not comment_id:
                created = await github_client.create_issue_comment(
                    installation_id=installation_id,
                    owner=owner,
                    repo=repo,
                    issue_number=pr_number,
                    body=body,
                )
                comment_id = created.get("id")
                logger.info(f"Created Revora comment {comment_id} on PR #{pr_number}")

            if review_id and comment_id:
                async with AsyncSessionLocal() as db:
                    from sqlalchemy import update as sa_update

                    await db.execute(
                        sa_update(Review)
                        .where(Review.id == review_id)
                        .values(github_comment_id=comment_id)
                    )
                    await db.commit()
        except Exception as e:
            logger.error(
                f"Failed to upsert Revora summary comment on PR #{pr_number}: {e}"
            )

        return comment_id

    async def _save_completed(
        self,
        review_id,
        verified,
        llm_response,
        metrics,
        start,
        user_id=None,
        review_summary_body=None,
        api_key_id=None,
    ):
        """Save completed review to database and record usage stats."""
        # --- 1. Save review status (own session) ---
        try:
            async with AsyncSessionLocal() as db:
                started_at = await db.scalar(
                    select(Review.started_at).where(Review.id == review_id)
                )
                completed_at = datetime.now(UTC)
                # Atomic guard: a cancellation committed between the read and
                # this write makes the UPDATE affect zero rows, so a stale
                # pipeline result can never overwrite a confirmed cancellation.
                result = await db.execute(
                    update(Review)
                    .where(Review.id == review_id, Review.status != "cancelled")
                    .values(status="completed", completed_at=completed_at)
                )
                if result.rowcount == 0:
                    return
                await db.commit()

                # Mark this run's execution as completed
                try:
                    from app.services.review_execution_service import (
                        mark_execution_final,
                    )

                    duration_ms = None
                    if started_at and completed_at:
                        started = started_at
                        if started.tzinfo is None:
                            started = started.replace(tzinfo=UTC)
                        duration_ms = int(
                            (completed_at - started).total_seconds() * 1000
                        )
                    input_tok = llm_response.input_tokens or 0
                    output_tok = llm_response.output_tokens or 0
                    fallback_used = bool(getattr(llm_response, "is_fallback", False))

                    # Record inference-time fallback on the execution snapshot
                    # so the UI can distinguish a primary run from a fallback
                    # run without inventing a new status.
                    try:
                        from app.services.review_execution_service import (
                            get_latest_execution,
                        )
                        from app.services.review_selection import (
                            SELECTION_SNAPSHOT_KEY,
                        )

                        execution = await get_latest_execution(db, review_id)
                        if execution is not None and fallback_used:
                            snapshot = dict(execution.configuration_snapshot or {})
                            selection = dict(
                                snapshot.get(SELECTION_SNAPSHOT_KEY) or {}
                            )
                            selection["fallback_used"] = True
                            selection["fallback_provider"] = selection.get(
                                "selected_provider"
                            )
                            selection["fallback_model"] = selection.get(
                                "selected_model"
                            )
                            selection["fallback_reason"] = "primary_inference_failed"
                            snapshot[SELECTION_SNAPSHOT_KEY] = selection
                            execution.configuration_snapshot = snapshot
                            db.add(execution)
                    except Exception as snap_e:
                        logger.warning(
                            f"Failed to record fallback metadata for review {review_id}: {snap_e}"
                        )

                    await mark_execution_final(
                        db,
                        review_id,
                        "completed",
                        duration_ms=duration_ms,
                        model=llm_response.model,
                        provider=llm_response.provider,
                        tokens={
                            "input": input_tok,
                            "output": output_tok,
                            "total": input_tok + output_tok,
                        },
                        summary=review_summary_body,
                        stats={
                            "provider": llm_response.provider,
                            "model": llm_response.model,
                            "fallback_used": fallback_used,
                            "fallback_reason": (
                                "primary_inference_failed" if fallback_used else None
                            ),
                            "verified_findings": verified.verified_count,
                            "rejected_findings": verified.rejected_count,
                            **metrics,
                        }
                    )
                    await db.commit()
                except Exception as e:
                    logger.warning(
                        f"Failed to mark execution completed for review {review_id}: {e}"
                    )

        except Exception as e:
            logger.error(f"Failed to save review status: {e}")

        # --- 2. Record usage in a FRESH session ---
        if await platform_settings_service.is_usage_analytics_enabled():
            try:
                import uuid as _uuid

                from app.services.cost_estimator import cost_estimator
                from app.services.token_manager import token_manager

                input_tok = llm_response.input_tokens or 0
                output_tok = llm_response.output_tokens or 0

                logger.info(
                    f"[usage] Logging for review {review_id}: provider={llm_response.provider} "
                    f"input={input_tok} output={output_tok} user_id={user_id}"
                )

                input_cost = round(
                    cost_estimator.estimate(llm_response.provider, input_tok, 0), 8
                )
                output_cost = round(
                    cost_estimator.estimate(llm_response.provider, 0, output_tok), 8
                )

                parsed_user_id = None
                if user_id:
                    try:
                        parsed_user_id = (
                            _uuid.UUID(user_id) if isinstance(user_id, str) else user_id
                        )
                    except Exception:
                        pass

                if parsed_user_id:
                    async with AsyncSessionLocal() as usage_db:
                        legacy_record = await token_manager.record_usage(
                            db=usage_db,
                            user_id=parsed_user_id,
                            provider=llm_response.provider,
                            model=llm_response.model,
                            input_tokens=input_tok,
                            output_tokens=output_tok,
                            input_cost_usd=input_cost,
                            output_cost_usd=output_cost,
                            feature="code_review",
                            latency_ms=llm_response.latency_ms or 0.0,
                            is_fallback=llm_response.is_fallback,
                            review_id=review_id,
                            api_key_id=api_key_id,
                        )
                        logger.info(
                            "[usage] token_manager.record_usage %s for review %s",
                            "committed" if legacy_record is not None else "skipped",
                            review_id,
                        )

                    latency_ms = llm_response.latency_ms or 0.0
                    await record_if_enabled(
                        UsageRecord(
                            request_id=str(_uuid.uuid4()),
                            user_id=parsed_user_id,
                            provider=llm_response.provider,
                            model=llm_response.model,
                            # Server-assigned: this is the reviews pipeline,
                            # not a value supplied by the caller.
                            feature="code_review",
                            surface=SURFACE_REVIEW,
                            evidence=(
                                EVIDENCE_PROVIDER
                                if getattr(llm_response, "usage_reported", False)
                                else EVIDENCE_ESTIMATED
                            ),
                            started_at=datetime.now(UTC)
                            - timedelta(milliseconds=latency_ms),
                            latency_ms=latency_ms,
                            input_tokens=input_tok,
                            output_tokens=output_tok,
                            status=STATUS_SUCCESS,
                            was_fallback=llm_response.is_fallback,
                            api_key_id=api_key_id,
                            review_id=review_id,
                        )
                    )
                    logger.info(
                        f"[usage] usage_recorder.record committed for review {review_id}"
                    )
                else:
                    logger.warning(
                        f"[usage] No valid user_id for review {review_id}, skipping usage log"
                    )
            except Exception as ue:
                logger.error(
                    f"[usage] Failed to record usage stats: {ue}", exc_info=True
                )
        else:
            logger.debug(
                "[usage] USAGE_ANALYTICS_ENABLED=False, skipping usage recording"
            )

    async def _save_failed(
        self, review_id, error_message, *, reason_code: str | None = None
    ):
        """Save failed review to database, preserving authoritative reasons."""
        error_message = sanitize_error_message(error_message)
        try:
            async with AsyncSessionLocal() as db:
                # Atomic guard: never overwrite a confirmed cancellation with
                # a failure projection from a stale pipeline result.
                result = await db.execute(
                    update(Review)
                    .where(Review.id == review_id, Review.status != "cancelled")
                    .values(status="failed", completed_at=datetime.now(UTC))
                )
                if result.rowcount == 0:
                    return
                await db.commit()
                try:
                    from app.services.review_execution_service import (
                        get_latest_execution,
                        mark_execution_final,
                    )

                    if reason_code:
                        execution = await get_latest_execution(db, review_id)
                        if execution is not None:
                            snapshot = dict(
                                execution.configuration_snapshot or {}
                            )
                            snapshot[KLLM_READINESS_KEY] = {
                                "model": execution.model or "",
                                "state": "unavailable",
                                "reason_code": reason_code,
                                "checked_at": datetime.now(UTC).isoformat(),
                            }
                            execution.configuration_snapshot = snapshot
                            db.add(execution)

                    await mark_execution_final(db, review_id, "failed", error_message=error_message)
                    await db.commit()
                except Exception as e:
                    logger.warning(
                        f"Failed to mark execution failed for review {review_id}: {e}"
                    )
        except Exception as e:
            logger.error(f"Failed to save failed review: {e}")


review_pipeline = ReviewPipeline()
