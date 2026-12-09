"""Structured diff parsing for Feature 5 (pure function; reuses _run_git output)."""

from __future__ import annotations

import re

from app.schemas.git_diff import DiffFile, DiffHunk, DiffLine, StructuredDiff

DIFF_MAX_BYTES = 500 * 1024

_HUNK_RE = re.compile(r"@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def _ext_to_language(path: str | None) -> str | None:
    if not path:
        return None
    name = path.rsplit("/", 1)[-1].lower()
    table = {
        ".py": "python", ".ts": "typescript", ".tsx": "typescript", ".js": "javascript",
        ".jsx": "javascript", ".json": "json", ".md": "markdown", ".yml": "yaml", ".yaml": "yaml",
        ".toml": "toml", ".ini": "ini", ".cfg": "ini", ".env": "ini", ".html": "html", ".css": "css",
        ".scss": "scss", ".sh": "shell", ".bash": "shell", ".sql": "sql", ".rs": "rust", ".go": "go",
        ".java": "java", ".rb": "ruby", ".php": "php", ".c": "c", ".cpp": "cpp", ".h": "c", ".hpp": "cpp",
        ".cs": "csharp", ".swift": "swift", ".kt": "kotlin", ".vue": "vue", ".xml": "xml",
    }
    for ext, lang in table.items():
        if name.endswith(ext):
            return lang
    return None


def parse_unified_diff(text: str, *, max_bytes: int = DIFF_MAX_BYTES) -> StructuredDiff:
    """Parse `git diff`/`git show` unified diff into structured hunks.

    Never fabricates hunks. Binary / oversized files -> placeholders. No
    local absolute paths are produced (only repo-relative paths from git).
    """
    if not text:
        return StructuredDiff(files=[])
    truncated = False
    if len(text.encode("utf-8", errors="replace")) > max_bytes:
        # oversized diff placeholder
        return StructuredDiff(
            files=[],
            too_large=True,
            truncated=True,
        )

    files: list[DiffFile] = []
    current: DiffFile | None = None
    current_hunk: DiffHunk | None = None
    old_lineno = new_lineno = 0
    is_binary_only = True

    def _push_hunk() -> None:
        nonlocal current_hunk
        if current is not None and current_hunk is not None:
            current.hunks.append(current_hunk)
        current_hunk = None

    def _push_file() -> None:
        nonlocal current, current_hunk
        _push_hunk()
        if current is not None:
            files.append(current)
        current = None

    lines = text.split("\n")
    i = 0
    while i < len(lines):
        line = lines[i]
        if line.startswith("diff --git "):
            _push_file()
            current = DiffFile()
            # extract a/ b/ paths
            m = re.search(r"diff --git a/(.*) b/(.*)$", line)
            if m:
                current.old_path = m.group(1)
                current.new_path = m.group(2)
                current.path = current.new_path
            is_binary_only = False
        elif line.startswith("rename from ") and current is not None:
            current.old_path = line[len("rename from "):].strip()
            current.status = "renamed"
        elif line.startswith("rename to ") and current is not None:
            current.new_path = line[len("rename to "):].strip()
            current.path = current.new_path
            current.status = "renamed"
        elif line.startswith("new file mode") and current is not None:
            current.status = "added"
        elif line.startswith("deleted file mode") and current is not None:
            current.status = "deleted"
        elif line.startswith("Binary files") and current is not None:
            current.binary = True
            current.status = "binary"
            is_binary_only = True
        elif line.startswith("GIT binary patch"):
            if current is not None:
                current.binary = True
                current.status = "binary"
            is_binary_only = True
        elif line.startswith("--- a/") and current is not None:
            current.old_path = line[len("--- a/"):].strip() or current.old_path
        elif line.startswith("+++ b/") and current is not None:
            current.new_path = line[len("+++ b/"):].strip() or current.new_path
            current.path = current.new_path
            current.language = _ext_to_language(current.new_path)
        elif line.startswith("@@ ") and current is not None:
            _push_hunk()
            m = _HUNK_RE.search(line)
            if m:
                old_start = int(m.group(1)); old_count = int(m.group(2) or "1")
                new_start = int(m.group(3)); new_count = int(m.group(4) or "1")
            else:
                old_start = new_start = 0; old_count = new_count = 0
            current_hunk = DiffHunk(
                header=line.strip(),
                old_start=old_start, old_count=old_count,
                new_start=new_start, new_count=new_count,
            )
            old_lineno = old_start
            new_lineno = new_start
            is_binary_only = False
        elif current is not None and current_hunk is not None:
            if line.startswith("+"):
                current_hunk.lines.append(DiffLine(type="added", content=line[1:], old_line_number=None, new_line_number=new_lineno))
                new_lineno += 1
                current.insertions += 1
                is_binary_only = False
            elif line.startswith("-"):
                current_hunk.lines.append(DiffLine(type="removed", content=line[1:], old_line_number=old_lineno, new_line_number=None))
                old_lineno += 1
                current.deletions += 1
                is_binary_only = False
            elif line.startswith("\\ No newline at end of file"):
                current_hunk.lines.append(DiffLine(type="empty", content="", old_line_number=None, new_line_number=None))
            elif line.startswith(" "):
                current_hunk.lines.append(DiffLine(type="context", content=line[1:], old_line_number=old_lineno, new_line_number=new_lineno))
                old_lineno += 1
                new_lineno += 1
                is_binary_only = False
            elif line == "":
                # empty context line in diff
                current_hunk.lines.append(DiffLine(type="context", content="", old_line_number=old_lineno, new_line_number=new_lineno))
                old_lineno += 1
                new_lineno += 1
        i += 1

    _push_file()
    return StructuredDiff(files=files, too_large=False, truncated=truncated, is_binary_only=is_binary_only and bool(files))
