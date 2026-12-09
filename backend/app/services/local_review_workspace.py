"""Materialize an isolated, immutable analysis workspace for a Local Review.

The Review Engine reads file contents from a directory: indexing walks it,
retrieval loads changed files from it, and knowledge/convention detection
reads it. A Local Review that pointed those stages at the developer's live
checkout would analyse whatever the repository looks like *now*, which may
differ from the change set that was collected and snapshotted moments
earlier.

This module closes that gap without touching the developer's repository:

1. ``git archive <head_sha>`` streams the captured commit's tree (read-only
   object access; no working tree, index, hook or filter is consulted),
2. the captured working-tree contents of every changed file are overlaid,
3. files recorded as deleted are removed from the copy,
4. the pipeline runs against that directory and it is always removed.

Extraction never trusts the archive: members with absolute paths, drive
letters or ``..`` components are dropped, and ``tarfile``'s data filter is
applied when available.

When the commit cannot be archived (no ``git``, unreadable object store, or a
tree larger than the byte bound) this returns None. Callers then keep using
the live workspace and must report that the execution read live content —
this module never pretends a review was isolated when it was not.
"""

from __future__ import annotations

import io
import logging
import os
import re
import shutil
import tarfile
import tempfile
from dataclasses import dataclass, field
from typing import Any

from app.services.local_repo_git import _run_git_bytes, validate_git_sha

logger = logging.getLogger(__name__)

#: Upper bound for the archived commit tree. A larger repository falls back to
#: the live workspace and says so instead of filling the disk.
ARCHIVE_MAX_BYTES = 256 * 1024 * 1024
#: ``git archive`` of a large tree takes longer than the 5 s interactive git
#: budget, so this call gets its own bounded timeout.
ARCHIVE_TIMEOUT_SECONDS = 120.0

_DRIVE_RE = re.compile(r"^[A-Za-z]:")


@dataclass
class MaterializedWorkspace:
    """A throwaway checkout of the captured review state."""

    path: str
    files_written: int = 0
    notes: list[str] = field(default_factory=list)

    def cleanup(self) -> None:
        shutil.rmtree(self.path, ignore_errors=True)


def is_safe_archive_member(name: str) -> bool:
    """Reject absolute, traversing and drive-letter archive members."""
    if not name or name.startswith(("/", "\\\\")) or _DRIVE_RE.match(name):
        return False
    normalized = name.replace("\\\\", "/")
    parts = [part for part in normalized.split("/") if part not in ("", ".")]
    return bool(parts) and ".." not in parts


def write_captured_files(
    root: str,
    files: list[dict[str, Any]],
    contents: dict[str, Any],
) -> int:
    """Overlay captured working-tree content onto the extracted commit tree."""
    written = 0
    for item in files:
        if not isinstance(item, dict):
            continue
        path = str(item.get("path") or "")
        if not is_safe_archive_member(path):
            continue
        target = os.path.join(root, *path.split("/"))
        if item.get("status") == "deleted":
            try:
                if os.path.isfile(target):
                    os.unlink(target)
            except OSError:
                pass
            continue
        text = contents.get(path)
        if text is None:
            # Binary, oversized or unavailable: keep whatever the commit has.
            continue
        parent = os.path.dirname(target)
        try:
            if parent:
                os.makedirs(parent, exist_ok=True)
            with open(target, "w", encoding="utf-8", newline="") as handle:
                handle.write(str(text))
            written += 1
        except OSError as exc:
            logger.debug("Could not write captured file %s: %s", path, exc)
    return written


async def materialize(
    source_workspace: str,
    head_sha: str,
    files: list[dict[str, Any]],
    contents: dict[str, Any],
) -> MaterializedWorkspace | None:
    """Build a temporary checkout of the captured commit plus captured edits.

    Returns None when isolation is impossible; the caller must then disclose
    that the execution read the live workspace.
    """
    sha = validate_git_sha(head_sha)
    if sha is None:
        return None

    code, payload = await _run_git_bytes(
        ["archive", "--format=tar", sha],
        source_workspace,
        max_bytes=ARCHIVE_MAX_BYTES,
        timeout=ARCHIVE_TIMEOUT_SECONDS,
    )
    if code != 0 or not payload:
        logger.warning("git archive failed for %s (code %s)", sha, code)
        return None

    root = tempfile.mkdtemp(prefix="revora-local-review-")
    try:
        with tarfile.open(fileobj=io.BytesIO(payload), mode="r:") as archive:
            members = [
                member
                for member in archive.getmembers()
                if is_safe_archive_member(member.name)
            ]
            try:
                archive.extractall(root, members=members, filter="data")
            except TypeError:  # pragma: no cover - Python < 3.12
                archive.extractall(root, members=members)
        written = write_captured_files(root, files, contents)
        return MaterializedWorkspace(path=root, files_written=written)
    except Exception as exc:
        logger.warning("Could not materialize the snapshot workspace: %s", exc)
        shutil.rmtree(root, ignore_errors=True)
        return None
