import os
import posixpath
from typing import Any

import aiofiles

MAX_FILE_READ_BYTES = 1024 * 1024  # 1MB limit


class EvidenceEngine:
    """Generates evidence for verified findings."""

    def _find_actual_file(self, repo_path: str, file_path: str) -> str | None:
        if not isinstance(file_path, str) or not file_path:
            return None

        base_dir = os.path.realpath(repo_path)
        target = file_path.replace("\\", "/").strip("/")
        target = posixpath.normpath(target)
        if target in ("", ".", "..") or target.startswith("../"):
            return None

        target_basename = posixpath.basename(target)
        for root, dirs, files in os.walk(base_dir):
            dirs[:] = [name for name in dirs if not os.path.islink(os.path.join(root, name))]
            for name in files:
                candidate = os.path.realpath(os.path.join(root, name))
                try:
                    if os.path.commonpath((base_dir, candidate)) != base_dir:
                        continue
                except ValueError:
                    continue

                relative = os.path.relpath(candidate, base_dir).replace(os.sep, "/")
                if target == relative or target_basename == name:
                    return candidate
        return None

    async def generate(
        self, finding: dict[str, Any], repo_path: str
    ) -> dict[str, Any] | None:
        file_path = finding.get("file_path", "")
        line_number = finding.get("line_number")

        if not file_path:
            return None

        full_path = self._find_actual_file(repo_path, file_path)
        if full_path is None:
            return None
        if not os.path.exists(full_path):
            return None

        if not line_number:
            return {
                "evidence_type": "FILE_EXISTS",
                "content": f"File {file_path} exists.",
                "metadata": {},
            }

        try:
            # Prevent reading massive files which would cause OOM and latency
            file_size = os.path.getsize(full_path)
            if file_size > MAX_FILE_READ_BYTES:
                return {
                    "evidence_type": "FILE_EXISTS",
                    "content": f"File {file_path} exists but is too large (>{MAX_FILE_READ_BYTES} bytes) to extract snippets.",
                    "metadata": {"file_size": file_size},
                }

            # Extract snippet around the line number (e.g., +/- 2 lines)
            # Python lists are 0-indexed, so line_number 87 is lines[86].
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

            return {
                "evidence_type": "SNIPPET",
                "content": f"{file_path}:{line_number}\n\n{snippet}",
                "metadata": {"start_line": start + 1, "end_line": end},
            }
        except Exception:
            return None
