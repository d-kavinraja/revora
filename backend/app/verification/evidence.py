import os
import posixpath
import time
from typing import Any

import aiofiles

MAX_FILE_READ_BYTES = 1024 * 1024  # 1MB limit


class EvidenceEngine:
    """Generates evidence for verified findings.

    Evidence is layered and deliberately conservative:

    1. **File identity** - the cited path must resolve to a real file that is
       inside the reviewed workspace. Exact repository-relative paths win. A
       path is only accepted through a suffix match when exactly one file in
       the repository matches that suffix; a bare basename is never accepted
       when several files share it (the old behavior could attach evidence
       from an unrelated ``settings.py``).
    2. **Line range** - the cited line must exist in *that* file.
    3. **Snippet** - the lines around the finding are extracted and returned
       with the resolved path so downstream validation can compare them with
       the claim.

    Evidence proves *where* a finding is, never that it is correct; semantic
    verification stays a separate, explicitly-scored layer.
    """

    _INDEX_TTL_SECONDS = 5.0
    _MAX_CACHED_WORKSPACES = 8

    def __init__(self) -> None:
        # repo real path -> {repository-relative path: real absolute path}
        self._file_index: dict[str, dict[str, str]] = {}
        self._file_index_loaded: dict[str, float] = {}

    def _index(self, repo_path: str) -> dict[str, str]:
        """Map workspace-relative paths to real files, once per workspace.

        The index comes from a trusted walk of the workspace: symlinked
        directories are not descended, and any entry resolving outside the
        workspace is dropped. A cited path can only *select* an entry here, so
        user-provided text is never joined into a filesystem path.
        """
        base_dir = os.path.realpath(repo_path)
        cached = self._file_index.get(base_dir)
        loaded_at = self._file_index_loaded.get(base_dir, 0.0)
        if (
            cached is not None
            and time.monotonic() - loaded_at <= self._INDEX_TTL_SECONDS
        ):
            return cached
        if len(self._file_index) >= self._MAX_CACHED_WORKSPACES:
            # Bounded process-lifetime cache: evict the oldest workspace.
            oldest = min(
                self._file_index_loaded,
                key=self._file_index_loaded.get,
                default=base_dir,
            )
            self._file_index.pop(oldest, None)
            self._file_index_loaded.pop(oldest, None)
        files: dict[str, str] = {}
        for root, dirs, names in os.walk(base_dir):
            dirs[:] = [
                name for name in dirs if not os.path.islink(os.path.join(root, name))
            ]
            for name in names:
                candidate = os.path.realpath(os.path.join(root, name))
                try:
                    if os.path.commonpath((base_dir, candidate)) != base_dir:
                        continue
                except ValueError:
                    continue
                relative = os.path.relpath(candidate, base_dir).replace(os.sep, "/")
                files.setdefault(relative, candidate)
        self._file_index[base_dir] = files
        self._file_index_loaded[base_dir] = time.monotonic()
        return files

    def _resolve_file(self, repo_path: str, file_path: str) -> str | None:
        if not isinstance(file_path, str) or not file_path:
            return None
        target = file_path.replace("\\", "/").strip("/")
        target = posixpath.normpath(target)
        if target in ("", ".", "..") or target.startswith("../"):
            return None

        files = self._index(repo_path)

        # 1. Exact repository-relative path.
        exact = files.get(target)
        if exact is not None:
            return exact

        # 2. Unique suffix match (handles a leading directory component the
        #    model omitted). Ambiguous basenames are rejected, never guessed.
        suffix = "/" + target
        matches = [
            path for relative, path in files.items() if relative.endswith(suffix)
        ]
        if len(matches) == 1:
            return matches[0]
        return None

    async def generate(
        self, finding: dict[str, Any], repo_path: str
    ) -> dict[str, Any] | None:
        file_path = finding.get("file_path", "")
        line_number = finding.get("line_number")

        if not file_path:
            return None

        full_path = self._resolve_file(repo_path, file_path)
        if full_path is None:
            return None
        if not os.path.exists(full_path):
            return None

        resolved_relative = os.path.relpath(
            full_path, os.path.realpath(repo_path)
        ).replace(os.sep, "/")
        metadata: dict[str, Any] = {"resolved_path": resolved_relative}

        if not isinstance(line_number, int) or line_number <= 0:
            return {
                "evidence_type": "FILE_EXISTS",
                "content": f"File {resolved_relative} exists.",
                "metadata": metadata,
            }

        try:
            # Prevent reading massive files which would cause OOM and latency
            file_size = os.path.getsize(full_path)
            if file_size > MAX_FILE_READ_BYTES:
                metadata["file_size"] = file_size
                return {
                    "evidence_type": "FILE_EXISTS",
                    "content": (
                        f"File {resolved_relative} exists but is too large "
                        f"(>{MAX_FILE_READ_BYTES} bytes) to extract snippets."
                    ),
                    "metadata": metadata,
                }

            # Extract snippet around the line number (+/- 2 lines).
            async with aiofiles.open(
                full_path, "r", encoding="utf-8", errors="ignore"
            ) as f:
                lines = await f.readlines()

            zero_based_line = line_number - 1
            if zero_based_line < 0 or zero_based_line >= len(lines):
                return None

            start = max(0, zero_based_line - 2)
            end = min(len(lines), zero_based_line + 3)

            snippet = "".join(lines[start:end])
            metadata.update({"start_line": start + 1, "end_line": end})

            return {
                "evidence_type": "SNIPPET",
                "content": f"{resolved_relative}:{line_number}\n\n{snippet}",
                "metadata": metadata,
            }
        except Exception:
            return None
