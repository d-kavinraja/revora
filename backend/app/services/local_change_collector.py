"""Collect the local Git change set for a Local Review.

Read-only by construction: the collector only runs "git diff", "git
merge-base", "git rev-parse", "git ls-files" and "git symbolic-ref" through the
hardened runner in app.services.local_repo_git. It never runs "git add" (not
even -N), "reset", "stash", "checkout", "restore", "commit", "clean" or
"update-index", so the working tree and the index are left exactly as the
developer had them.

The output is a normalized, size-bounded change set that the existing Review
Pipeline consumes exactly like a GitHub pull-request diff. No prompts, no model
selection, no review orchestration lives here.

Limits (initial defaults, each one explicit in the result when hit):
    * total diff: 500 KiB
    * per file (untracked read): 1 MiB
    * changed files: 300
    * untracked files: 200
    * captured current content: 1 MiB per file, 8 MiB total
    * git command timeout: 5 s

The current working-tree content of every changed file is captured here, at
collection time, so a Local Review execution can rebuild an isolated analysis
workspace that no longer depends on the live checkout (see
app.services.local_review_workspace). Files that cannot be captured (binary,
too large, symlink, outside the workspace) are recorded in
``content_omitted`` rather than silently dropped.
"""

from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from app.services.local_repo_git import (
    GIT_TIMEOUT_SECONDS,
    _run_git_result,
    is_safe_git_path,
    is_safe_git_ref,
    validate_git_sha,
)

DIFF_MAX_BYTES = 500 * 1024
PER_FILE_MAX_BYTES = 1024 * 1024
MAX_CHANGED_FILES = 300
MAX_UNTRACKED_FILES = 200
CONTENT_MAX_FILE_BYTES = 1024 * 1024
CONTENT_MAX_TOTAL_BYTES = 8 * 1024 * 1024

#: Change categories, in the order they are concatenated into one diff.
SOURCE_COMMITTED = "committed"
SOURCE_STAGED = "staged"
SOURCE_UNSTAGED = "unstaged"
SOURCE_UNTRACKED = "untracked"

_SOURCE_ORDER = (SOURCE_COMMITTED, SOURCE_STAGED, SOURCE_UNSTAGED, SOURCE_UNTRACKED)

_DIFF_FLAGS = ("--no-color", "--no-ext-diff", "--no-textconv", "--find-renames=50%")


class LocalChangeError(Exception):
    """Actionable collection failure with a stable machine-readable code."""

    def __init__(self, message: str, code: str):
        super().__init__(message)
        self.message = message
        self.code = code


@dataclass(frozen=True)
class ChangeLimits:
    """Bounded-work limits for one collection."""

    max_diff_bytes: int = DIFF_MAX_BYTES
    max_file_bytes: int = PER_FILE_MAX_BYTES
    max_files: int = MAX_CHANGED_FILES
    max_untracked_files: int = MAX_UNTRACKED_FILES
    max_content_file_bytes: int = CONTENT_MAX_FILE_BYTES
    max_content_bytes: int = CONTENT_MAX_TOTAL_BYTES
    timeout_seconds: float = GIT_TIMEOUT_SECONDS


@dataclass
class LocalChangeSet:
    """Immutable-in-practice snapshot of the local change set."""

    base_ref: str
    base_sha: str
    head_ref: str
    head_sha: str
    merge_base_sha: str | None
    detached: bool
    diff_text: str
    files: list[dict[str, Any]] = field(default_factory=list)
    by_source: dict[str, int] = field(default_factory=dict)
    additions: int = 0
    deletions: int = 0
    truncated: bool = False
    truncation_reasons: list[str] = field(default_factory=list)
    collected_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    #: path -> captured working-tree text for every changed file (None when the
    #: file is deleted, binary, too large or outside the workspace).
    file_contents: dict[str, str | None] = field(default_factory=dict)
    #: path -> reason the content was not captured (honest, not silent).
    content_omitted: dict[str, str] = field(default_factory=dict)

    @property
    def digest(self) -> str:
        return hashlib.sha256(self.diff_text.encode("utf-8")).hexdigest()

    @property
    def changed_files(self) -> list[str]:
        return [str(item["path"]) for item in self.files]

    def to_snapshot_fields(self) -> dict[str, Any]:
        """Column values for LocalReviewSnapshot (never the host path)."""
        return {
            "base_ref": self.base_ref,
            "base_sha": self.base_sha,
            "head_ref": self.head_ref,
            "head_sha": self.head_sha,
            "merge_base_sha": self.merge_base_sha,
            "detached": self.detached,
            "diff_digest": self.digest,
            "diff_text": self.diff_text,
            "diff_bytes": len(self.diff_text.encode("utf-8")),
            "files": self.files,
            "by_source": self.by_source,
            "additions": self.additions,
            "deletions": self.deletions,
            "changed_files": len(self.files),
            "truncated": self.truncated,
            "truncation": self.truncation_reasons,
            "collected_at": self.collected_at,
            "content_omitted": self.content_omitted,
        }

    def contents_payload(self) -> dict[str, str | None]:
        """Captured working-tree content of every changed file."""
        return dict(self.file_contents)

    def summary(self) -> dict[str, Any]:
        """Client-facing change summary (no diff body, no host path)."""
        return {
            "base_ref": self.base_ref,
            "head_ref": self.head_ref,
            "head_sha": self.head_sha,
            "detached": self.detached,
            "changed_files": len(self.files),
            "additions": self.additions,
            "deletions": self.deletions,
            "by_source": self.by_source,
            "truncated": self.truncated,
            "truncation_reasons": list(self.truncation_reasons),
            "content_captured": len(
                [v for v in self.file_contents.values() if v is not None]
            ),
            "content_omitted": dict(self.content_omitted),
            "files": [
                {
                    "path": item["path"],
                    "old_path": item.get("old_path"),
                    "status": item.get("status", "modified"),
                    "additions": item.get("additions", 0),
                    "deletions": item.get("deletions", 0),
                    "binary": bool(item.get("binary")),
                    "sources": list(item.get("sources") or []),
                }
                for item in self.files
            ],
        }


def _parse_numstat_z(text: str) -> list[dict[str, Any]]:
    """Parse "git diff --numstat -z" (rename records span three fields)."""
    parts = text.split("\x00")
    rows: list[dict[str, Any]] = []
    index = 0
    while index < len(parts):
        record = parts[index]
        if not record:
            index += 1
            continue
        fields = record.split("\t")
        if len(fields) < 3:
            index += 1
            continue
        added, deleted, path = fields[0], fields[1], fields[2]
        old_path = None
        if path == "":
            old_path = parts[index + 1] if index + 1 < len(parts) else ""
            path = parts[index + 2] if index + 2 < len(parts) else ""
            index += 3
        else:
            index += 1
        rows.append(
            {
                "path": path,
                "old_path": old_path,
                "binary": added == "-" or deleted == "-",
                "additions": int(added) if added.isdigit() else 0,
                "deletions": int(deleted) if deleted.isdigit() else 0,
            }
        )
    return rows


_STATUS_LABELS = {
    "A": "added",
    "D": "deleted",
    "R": "renamed",
    "C": "copied",
    "T": "type_changed",
    "M": "modified",
}


def _parse_name_status_z(text: str) -> dict[str, dict[str, Any]]:
    """Parse "git diff --name-status -z -M" keyed by the post-change path."""
    parts = text.split("\x00")
    rows: dict[str, dict[str, Any]] = {}
    index = 0
    while index < len(parts):
        code = parts[index]
        if not code:
            index += 1
            continue
        letter = code[0]
        if letter in ("R", "C"):
            old_path = parts[index + 1] if index + 1 < len(parts) else ""
            new_path = parts[index + 2] if index + 2 < len(parts) else ""
            index += 3
        else:
            old_path = None
            new_path = parts[index + 1] if index + 1 < len(parts) else ""
            index += 2
        if not new_path and not old_path:
            continue
        rows[new_path or str(old_path)] = {
            "path": new_path or str(old_path),
            "old_path": old_path,
            "status": _STATUS_LABELS.get(letter, "modified"),
        }
    return rows


def _merge_files(
    merged: dict[str, dict[str, Any]],
    stats: list[dict[str, Any]],
    statuses: dict[str, dict[str, Any]],
    source: str,
    limits: ChangeLimits,
) -> None:
    for row in stats:
        path = str(row.get("path") or "")
        if not path:
            continue
        if len(merged) >= limits.max_files and path not in merged:
            continue
        entry = merged.get(path)
        if entry is None:
            status_row = statuses.get(path, {})
            entry = {
                "path": path,
                "old_path": status_row.get("old_path") or row.get("old_path"),
                "status": status_row.get("status", "modified"),
                "additions": 0,
                "deletions": 0,
                "binary": False,
                "sources": [],
            }
            merged[path] = entry
        entry["additions"] = int(entry["additions"]) + int(row.get("additions") or 0)
        entry["deletions"] = int(entry["deletions"]) + int(row.get("deletions") or 0)
        entry["binary"] = bool(entry["binary"] or row.get("binary"))
        if source not in entry["sources"]:
            entry["sources"].append(source)


async def _git(
    args: list[str], workspace: str, *, max_bytes: int = 8 * 1024 * 1024
) -> tuple[int, str]:
    return await _run_git_result(args, workspace, max_bytes=max_bytes)


async def _resolve_base_ref(workspace: str, base_ref: str | None) -> str:
    """Resolve a user-supplied (or inferred) base reference to a commit-ish."""
    if base_ref is not None:
        candidate = base_ref.strip()
        if not is_safe_git_ref(candidate):
            raise LocalChangeError(
                "Base branch name is not a valid Git reference.",
                "invalid_base_ref",
            )
        candidates = [
            candidate,
            f"origin/{candidate}",
            f"refs/heads/{candidate}",
            f"refs/remotes/origin/{candidate}",
        ]
    else:
        default_branch = None
        code, out = await _git(
            ["symbolic-ref", "--quiet", "refs/remotes/origin/HEAD"], workspace
        )
        if code == 0 and out.strip().startswith("refs/remotes/origin/"):
            default_branch = out.strip().rsplit("/", 1)[-1]
        candidates = []
        for name in [default_branch, "main", "master", "develop"]:
            if name and is_safe_git_ref(name):
                candidates.extend([name, f"origin/{name}"])

    for candidate in candidates:
        if not is_safe_git_ref(candidate):
            continue
        code, out = await _git(
            ["rev-parse", "--verify", "--quiet", f"{candidate}^{{commit}}"], workspace
        )
        sha = validate_git_sha(out.strip()) if code == 0 else None
        if sha:
            return candidate
    if base_ref is None:
        raise LocalChangeError(
            "Could not infer a base branch for this repository. Choose a base "
            "branch explicitly (for example main or develop).",
            "base_ref_required",
        )
    raise LocalChangeError(
        f"Base branch '{base_ref}' was not found in this repository.",
        "base_ref_not_found",
    )


async def _untracked_paths(workspace: str) -> list[str]:
    code, out = await _git(
        ["ls-files", "--others", "--exclude-standard", "-z"], workspace
    )
    if code != 0:
        return []
    return [item for item in out.split("\x00") if item]


def _read_untracked(
    workspace: str, relative_path: str, limits: ChangeLimits
) -> dict[str, Any] | None:
    """Read one untracked file as a bounded, synthetic added-file block.

    The file is never staged: its content becomes a unified-diff block in
    memory. Symlinks, oversized files and paths that escape the workspace are
    excluded rather than followed.
    """
    if not is_safe_git_path(relative_path):
        return None
    root = os.path.realpath(workspace)
    absolute = os.path.realpath(os.path.join(root, relative_path))
    if absolute != root and not absolute.startswith(root + os.sep):
        return None
    if os.path.islink(os.path.join(root, relative_path)) or not os.path.isfile(absolute):
        return None
    header = (
        f"diff --git a/{relative_path} b/{relative_path}\n"
        "new file mode 100644\n"
        "--- /dev/null\n"
        f"+++ b/{relative_path}\n"
    )
    try:
        if os.path.getsize(absolute) > limits.max_file_bytes:
            return {
                "path": relative_path,
                "binary": False,
                "too_large": True,
                "additions": 0,
                "deletions": 0,
                "block": header
                + "Binary files /dev/null and "
                + f"b/{relative_path} differ\n",
            }
        with open(absolute, "rb") as handle:
            payload = handle.read(limits.max_file_bytes + 1)
    except OSError:
        return None
    if len(payload) > limits.max_file_bytes:
        return None
    if b"\x00" in payload[:8000]:
        return {
            "path": relative_path,
            "binary": True,
            "too_large": False,
            "additions": 0,
            "deletions": 0,
            "block": header
            + "Binary files /dev/null and "
            + f"b/{relative_path} differ\n",
        }
    text = payload.decode("utf-8", errors="replace")
    lines = text.splitlines()
    additions = len(lines)
    body = "\n".join(f"+{line}" for line in lines)
    block = (
        header
        + f"@@ -0,0 +1,{max(additions, 1)} @@\n"
        + f"{body}\n"
    )
    return {
        "path": relative_path,
        "binary": False,
        "too_large": False,
        "additions": additions,
        "deletions": 0,
        "block": block,
    }


def _read_changed_content(
    workspace: str, relative_path: str, limits: ChangeLimits
) -> tuple[str | None, str | None]:
    """Capture the current working-tree text of one changed file.

    Returns (content, reason_withheld). Content is None for deleted, binary,
    oversized, symlinked or out-of-workspace paths, and the reason says why so
    the review can disclose exactly what it could not see.
    """
    if not is_safe_git_path(relative_path):
        return None, "unsafe_path"
    root = os.path.realpath(workspace)
    candidate = os.path.join(root, relative_path)
    if os.path.islink(candidate):
        return None, "symlink"
    absolute = os.path.realpath(candidate)
    if absolute != root and not absolute.startswith(root + os.sep):
        return None, "outside_workspace"
    if not os.path.isfile(absolute):
        return None, "deleted_or_missing"
    try:
        size = os.path.getsize(absolute)
        if size > limits.max_content_file_bytes:
            return None, "file_too_large"
        with open(absolute, "rb") as handle:
            payload = handle.read(limits.max_content_file_bytes + 1)
    except OSError:
        return None, "unreadable"
    if len(payload) > limits.max_content_file_bytes:
        return None, "file_too_large"
    if b"\x00" in payload[:8000]:
        return None, "binary"
    return payload.decode("utf-8", errors="replace"), None


async def collect_changes(
    workspace: str,
    base_ref: str | None = None,
    *,
    limits: ChangeLimits | None = None,
) -> LocalChangeSet:
    """Collect committed, staged, unstaged and untracked changes.

    Raises LocalChangeError with an actionable message and a stable code for
    every failure mode. Never raises a bare Git error.
    """
    limits = limits or ChangeLimits()

    code, out = await _git(["rev-parse", "--verify", "--quiet", "HEAD"], workspace)
    head_sha = validate_git_sha(out.strip()) if code == 0 else None
    if head_sha is None:
        raise LocalChangeError(
            "This repository has no commits yet, so there is nothing to review.",
            "invalid_repository_state",
        )

    code, out = await _git(["rev-parse", "--abbrev-ref", "HEAD"], workspace)
    head_ref = out.strip() if code == 0 and out.strip() else "HEAD"
    detached = head_ref == "HEAD"

    resolved_base = await _resolve_base_ref(workspace, base_ref)
    code, out = await _git(
        ["rev-parse", "--verify", "--quiet", f"{resolved_base}^{{commit}}"], workspace
    )
    base_sha = validate_git_sha(out.strip()) if code == 0 else None
    if base_sha is None:
        raise LocalChangeError(
            "Base branch could not be resolved to a commit.",
            "invalid_base_ref",
        )

    code, out = await _git(["merge-base", base_sha, head_sha], workspace)
    merge_base_sha = validate_git_sha(out.strip()) if code == 0 else None
    if merge_base_sha is None:
        raise LocalChangeError(
            f"'{resolved_base}' and the current branch share no common history.",
            "no_merge_base",
        )

    ranges: dict[str, list[str]] = {
        SOURCE_COMMITTED: [merge_base_sha, head_sha],
        SOURCE_STAGED: ["--cached", head_sha],
        SOURCE_UNSTAGED: [],
    }

    merged: dict[str, dict[str, Any]] = {}
    blocks: list[tuple[str, str, dict[str, Any] | None]] = []
    by_source: dict[str, int] = {}

    for source in (SOURCE_COMMITTED, SOURCE_STAGED, SOURCE_UNSTAGED):
        extra = ranges[source]
        code_diff, diff_text = await _git(["diff", *_DIFF_FLAGS, *extra], workspace)
        if code_diff != 0:
            raise LocalChangeError(
                "Git failed while reading local changes. Check that the "
                "repository is not locked or corrupted.",
                "git_failed",
            )
        code_stats, stats_text = await _git(
            ["diff", "--numstat", "-z", *extra], workspace
        )
        code_status, status_text = await _git(
            ["diff", "--name-status", "-z", "-M", *extra], workspace
        )
        if code_stats != 0 or code_status != 0:
            raise LocalChangeError(
                "Git failed while listing changed files.",
                "git_failed",
            )
        stats = _parse_numstat_z(stats_text)
        statuses = _parse_name_status_z(status_text)
        _merge_files(merged, stats, statuses, source, limits)
        by_source[source] = len(stats)
        if diff_text.strip():
            blocks.append((source, diff_text, None))

    untracked = await _untracked_paths(workspace)
    untracked_blocks: list[tuple[str, str, dict[str, Any]]] = []
    for relative_path in untracked:
        if len(untracked_blocks) >= limits.max_untracked_files:
            break
        if len(merged) >= limits.max_files:
            break
        item = _read_untracked(workspace, relative_path, limits)
        if item is None:
            continue
        entry = merged.setdefault(
            relative_path,
            {
                "path": relative_path,
                "old_path": None,
                "status": "added",
                "additions": 0,
                "deletions": 0,
                "binary": False,
                "sources": [],
            },
        )
        entry["additions"] = int(entry["additions"]) + int(item["additions"])
        entry["binary"] = bool(entry["binary"] or item.get("binary"))
        if SOURCE_UNTRACKED not in entry["sources"]:
            entry["sources"].append(SOURCE_UNTRACKED)
        untracked_blocks.append((SOURCE_UNTRACKED, item["block"], item))
    by_source[SOURCE_UNTRACKED] = len(untracked_blocks)
    blocks.extend(untracked_blocks)

    truncation: list[str] = []
    parts: list[str] = []
    used = 0
    marker = "\n[diff truncated: size limit reached]\n"
    for _source, block, _meta in blocks:
        payload = block if block.endswith("\n") else block + "\n"
        encoded = len(payload.encode("utf-8"))
        if used + encoded > limits.max_diff_bytes:
            truncation.append(f"diff_truncated_at_{limits.max_diff_bytes}_bytes")
            if not parts:
                # A single change is already larger than the budget. Keep a
                # bounded prefix (never an empty "no changes" result) and say
                # so explicitly instead of silently dropping the review.
                budget = max(limits.max_diff_bytes - len(marker), 0)
                prefix = payload.encode("utf-8")[:budget].decode(
                    "utf-8", errors="ignore"
                )
                parts.append(prefix + marker)
                truncation.append("diff_truncated_mid_file")
            break
        parts.append(payload)
        used += encoded
    if len(merged) > limits.max_files:
        truncation.append(f"changed_files_truncated_at_{limits.max_files}")
    if len(untracked) > limits.max_untracked_files:
        truncation.append(f"untracked_files_truncated_at_{limits.max_untracked_files}")

    diff_text = "\n".join(parts).strip()
    if not diff_text:
        raise LocalChangeError(
            "No local changes to review. Commit, stage or edit files, then try again.",
            "empty_change_set",
        )

    files = list(merged.values())[: limits.max_files]
    files.sort(key=lambda item: str(item["path"]))
    additions = sum(int(item["additions"]) for item in files)
    deletions = sum(int(item["deletions"]) for item in files)

    # Capture the current content of every changed file so the execution can
    # rebuild an isolated workspace instead of reading the live checkout.
    file_contents: dict[str, str | None] = {}
    content_omitted: dict[str, str] = {}
    captured_bytes = 0
    for item in files:
        path = str(item["path"])
        if item.get("status") == "deleted":
            file_contents[path] = None
            continue
        text, reason = _read_changed_content(workspace, path, limits)
        if reason is not None:
            file_contents[path] = None
            content_omitted[path] = reason
            continue
        encoded = len((text or "").encode("utf-8"))
        if captured_bytes + encoded > limits.max_content_bytes:
            file_contents[path] = None
            content_omitted[path] = "content_budget_exceeded"
            truncation.append(
                f"file_contents_truncated_at_{limits.max_content_bytes}_bytes"
            )
            continue
        captured_bytes += encoded
        file_contents[path] = text

    return LocalChangeSet(
        base_ref=resolved_base,
        base_sha=base_sha,
        head_ref=head_ref,
        head_sha=head_sha,
        merge_base_sha=merge_base_sha,
        detached=detached,
        diff_text=diff_text,
        files=files,
        by_source=by_source,
        additions=additions,
        deletions=deletions,
        truncated=bool(truncation),
        truncation_reasons=truncation,
        file_contents=file_contents,
        content_omitted=content_omitted,
    )
