r"""Structured git diff (Feature 5). No raw unified diff; no frontend parsing.

Read-only. Bounded `_run_git`. No local path exposure (repo-relative file
paths only). Binary + >500KB diffs -> placeholder. `\ No newline at end of file`, CRLF, renames handled.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

DIFF_MAX_BYTES = 500 * 1024

LineType = Literal["context", "added", "removed", "empty"]
FileStatus = Literal[
    "added", "modified", "deleted", "renamed", "copied", "untracked", "binary", "unchanged"
]


class DiffLine(BaseModel):
    type: LineType
    content: str
    old_line_number: int | None = None
    new_line_number: int | None = None


class DiffHunk(BaseModel):
    header: str
    old_start: int
    old_count: int
    new_start: int
    new_count: int
    lines: list[DiffLine] = Field(default_factory=list)
    collapsed: bool = False


class DiffFile(BaseModel):
    path: str | None = None
    old_path: str | None = None
    new_path: str | None = None
    status: FileStatus = "modified"
    insertions: int = 0
    deletions: int = 0
    binary: bool = False
    too_large: bool = False
    language: str | None = None
    hunks: list[DiffHunk] = Field(default_factory=list)


class StructuredDiff(BaseModel):
    files: list[DiffFile] = Field(default_factory=list)
    too_large: bool = False
    truncated: bool = False
    is_binary_only: bool = False
