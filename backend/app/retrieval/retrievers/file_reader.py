import os

from app.core.constants import is_vendored_path

#: Trailing marker each retriever appends after truncating a file. It is a
#: budget disclosure, never file content, so downstream code can tell that an
#: excerpt was cut without parsing it back out of the text.
TRUNCATION_MARKER = "\n... ["


def read_repo_file(
    repo_path: str,
    file_path: str,
    max_lines: int = 300,
) -> str | None:
    """Read one repository-relative text file, bounded by ``max_lines``.

    Returns ``None`` for anything that cannot be read so a retriever can skip
    it. Paths outside the workspace are rejected: an absolute path or a
    ``..`` escape must never be turned into evidence.
    """
    relative = str(file_path or "").replace("\\", "/").strip()
    if not relative or relative.startswith("/") or ":" in relative:
        return None
    parts = relative.split("/")
    if ".." in parts:
        return None

    if not repo_path:
        return None
    base = os.path.abspath(repo_path)
    full_path = os.path.abspath(os.path.join(base, *parts))
    try:
        if os.path.commonpath([base, full_path]) != base:
            return None
    except ValueError:
        return None

    try:
        with open(full_path, "r", encoding="utf-8", errors="ignore") as handle:
            lines = handle.readlines()
    except OSError:
        return None
    if max_lines > 0 and len(lines) > max_lines:
        return (
            "".join(lines[:max_lines])
            + TRUNCATION_MARKER
            + f"{len(lines) - max_lines} more lines]"
        )
    return "".join(lines)


def is_truncated(content: str | None) -> bool:
    """Whether :func:`read_repo_file` cut this excerpt."""
    return bool(content) and TRUNCATION_MARKER in content


def safe_relative(path: str | None, repo_path: str | None = None) -> str:
    """Repository-relative POSIX path for a graph node id or absolute path.

    Graph nodes already hold relative paths; the repository walkers hand out
    absolute ones. Both are mapped to the same repo-relative form so a retriever
    never mixes them, which is what previously leaked
    ``C:/repo/app/models/audit.py`` into prompt evidence.
    """
    text = str(path or "").replace("\\", "/").strip().removeprefix("file:")
    if repo_path:
        base = str(repo_path).replace("\\", "/").rstrip("/")
        while text.startswith("./"):
            text = text[2:]
        if base and text.lower().startswith(base.lower() + "/"):
            text = text[len(base) + 1 :]
    while text.startswith("./"):
        text = text[2:]
    return text.lstrip("/")


def rank_key(path: str, degree: int = 0) -> tuple[int, int, str]:
    """First-party before vendored, then degree, then path.

    Retrieval ranks a repository's own code above vendored dependencies, so
    excerpts read from the change set stay relevant to the review.
    """
    return (
        1 if is_vendored_path(path) else 0,
        -int(degree or 0),
        path,
    )


__all__ = [
    "TRUNCATION_MARKER",
    "is_truncated",
    "rank_key",
    "read_repo_file",
    "safe_relative",
]