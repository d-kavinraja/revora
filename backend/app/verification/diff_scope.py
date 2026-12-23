"""Map unified diff hunks to reviewable file/line sets.

Used by verification and publication so findings and inline comments are tied
to lines that actually exist in the reviewed diff, while findings on added
lines can be marked as introduced by the pull request.

The parser is deliberately small and dependency-free: it understands the
unified diff format returned by the GitHub pull-request diff media type
(``diff --git`` headers, ``---``/``+++`` file headers, and ``@@`` hunks).
"""

from __future__ import annotations

import re

_HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
_DIFF_GIT_RE = re.compile(r"^diff --git a/(.*?) b/(.*?)\s*$")


class DiffScope:
    """Line sets for a unified diff, keyed by new-file (head) path."""

    def __init__(self) -> None:
        # Lines present on the RIGHT side of any hunk (added + context).
        self.right_lines: dict[str, set[int]] = {}
        # Lines added by the diff (``+`` lines), i.e. introduced by the change.
        self.added_lines: dict[str, set[int]] = {}
        self.files: set[str] = set()

    def has_line(self, path: str, line: int | None) -> bool:
        number = _as_line(line)
        if number is None:
            return False
        return number in self.right_lines.get(_norm_path(path), set())

    def has_added_line(self, path: str, line: int | None) -> bool:
        number = _as_line(line)
        if number is None:
            return False
        return number in self.added_lines.get(_norm_path(path), set())

    def is_introduced(self, path: str, line: int | None) -> bool | None:
        """True when the finding line is an added line in the diff.

        False when the line is in a diff hunk but was not added (context line
        or unchanged file region), None when the path/line is outside the diff
        or no line number was supplied.
        """
        norm = _norm_path(path)
        number = _as_line(line)
        if number is None or norm not in self.right_lines:
            return None
        if number in self.added_lines.get(norm, set()):
            return True
        if number in self.right_lines.get(norm, set()):
            return False
        return None

    def files_with_changes(self) -> set[str]:
        return {path for path, lines in self.added_lines.items() if lines}


def _as_line(value: object) -> int | None:
    """Coerce a model-supplied line number to a positive int, else None.

    Never raises: malformed line numbers degrade to "no anchor" instead of
    terminating the review.
    """
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    if isinstance(value, float):
        return int(value) if value.is_integer() and value > 0 else None
    if isinstance(value, str) and value.strip().isdigit():
        number = int(value.strip())
        return number if number > 0 else None
    return None


def _norm_path(path: str | None) -> str:
    value = str(path or "").strip().replace("\\", "/")
    while value.startswith("./"):
        value = value[2:]
    return value.lstrip("/")


def _path_from_header(header: str, prefix: str) -> str | None:
    value = header[len(prefix) :].split("\t", 1)[0].strip()
    if value.startswith('"') and value.endswith('"') and len(value) >= 2:
        value = value[1:-1]
    if value == "/dev/null":
        return None
    if value.startswith(("a/", "b/")):
        value = value[2:]
    return _norm_path(value)


def parse_diff_scope(diff_text: str | None) -> DiffScope:
    """Return the reviewable line map for ``diff_text``.

    A malformed or empty diff yields an empty scope; callers must decide
    whether an empty scope means "no anchoring information" or "nothing to
    review" (see ``inline_anchor_allowed``).
    """
    scope = DiffScope()
    if not isinstance(diff_text, str) or not diff_text:
        return scope

    current_path: str | None = None
    pending_new_path: str | None = None
    new_line = 0
    in_hunk = False
    # Remaining old/new lines declared by the current hunk header. While either
    # is positive every line is hunk content, so an added line whose content
    # starts with "++ " (rendered as "+++ ...") can never be mistaken for a
    # file header, and a removed line starting with "-- " ("--- ...") is not
    # dropped as one.
    old_remaining = 0
    new_remaining = 0

    for raw_line in diff_text.splitlines():
        if raw_line.startswith("diff --git "):
            match = _DIFF_GIT_RE.match(raw_line)
            pending_new_path = _norm_path(match.group(2)) if match else None
            current_path = pending_new_path
            in_hunk = False
            old_remaining = new_remaining = 0
            if current_path:
                scope.files.add(current_path)
            continue
        if in_hunk:
            if raw_line.startswith("\\"):
                # "\ No newline at end of file" is metadata, not content.
                continue
            if raw_line.startswith("+"):
                scope.right_lines.setdefault(current_path, set()).add(new_line)
                scope.added_lines.setdefault(current_path, set()).add(new_line)
                new_line += 1
                new_remaining -= 1
            elif raw_line.startswith("-"):
                # Deletion has no RIGHT-side line number.
                old_remaining -= 1
            else:
                # Context line (including an empty context line " ").
                scope.right_lines.setdefault(current_path, set()).add(new_line)
                new_line += 1
                old_remaining -= 1
                new_remaining -= 1
            if old_remaining <= 0 and new_remaining <= 0:
                in_hunk = False
            continue
        if raw_line.startswith("+++ "):
            parsed = _path_from_header(raw_line, "+++ ")
            if parsed is not None:
                current_path = parsed
                scope.files.add(parsed)
            else:
                # Deleted file: no right-side lines to anchor to.
                current_path = None
            continue
        if raw_line.startswith("--- "):
            continue
        if raw_line.startswith("@@ "):
            match = _HUNK_RE.match(raw_line)
            if match and current_path:
                old_remaining = int(match.group(2)) if match.group(2) is not None else 1
                new_line = int(match.group(3))
                new_remaining = int(match.group(4)) if match.group(4) is not None else 1
                in_hunk = True
            else:
                in_hunk = False
            continue

    return scope


def inline_anchor_allowed(
    scope: DiffScope, path: str, line: int | None, diff_available: bool
) -> bool:
    """Whether an inline review comment can be anchored to this path/line.

    When no diff text was available (local/test callers may pass none), keep
    the previous behavior of only requiring a truthy line number. When diff is
    available, the line must exist on the RIGHT side of a hunk for that file.
    """
    if not _as_line(line):
        return False
    if not diff_available:
        return True
    return scope.has_line(path, line)


def resolve_scope_path(scope: DiffScope, path: str | None) -> str:
    """Map a finding path onto a diff path when the match is unambiguous.

    Exact normalised path wins. Otherwise a unique basename match is used so a
    model that cites ``app.py`` for ``backend/app/app.py`` is still classified
    against the right hunk. Ambiguous basenames are returned unchanged (the
    caller then gets ``None`` origin instead of a guess).
    """
    norm = _norm_path(path)
    if norm in scope.files:
        return norm
    basename = norm.rsplit("/", 1)[-1]
    matches = [candidate for candidate in scope.files if candidate.rsplit("/", 1)[-1] == basename]
    return matches[0] if len(matches) == 1 else norm


def filter_anchorable_comments(
    comments: list[dict], diff_text: str | None
) -> tuple[list[dict], int]:
    """Split comments into anchorable ones and a skipped count.

    Shared by the production publisher and the offline evaluation so the
    benchmark exercises the same filtering code as the pipeline instead of a
    reimplementation.
    """
    scope = parse_diff_scope(diff_text if isinstance(diff_text, str) else None)
    diff_available = isinstance(diff_text, str) and bool(diff_text.strip())
    kept: list[dict] = []
    skipped = 0
    for comment in comments:
        if not inline_anchor_allowed(
            scope, str(comment.get("path") or ""), comment.get("line"), diff_available
        ):
            skipped += 1
            continue
        kept.append(comment)
    return kept, skipped
