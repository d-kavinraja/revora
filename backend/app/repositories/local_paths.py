"""Safe resolution of local filesystem repository paths.

Local repository access is a host capability, not a property of the remote
backend. A path is accepted only when it is absolute, lives under an
operator-configured root, contains no traversal or device path, and stays
inside that root after symlink/junction resolution. Nothing here executes
repository code or writes to the source tree.
"""

from __future__ import annotations

import hashlib
import os
import re
import stat
from dataclasses import dataclass
from pathlib import Path

from app.core.config import settings

_WINDOWS_RESERVED = {
    "con", "prn", "aux", "nul",
    "com1", "com2", "com3", "com4", "com5", "com6", "com7", "com8", "com9",
    "lpt1", "lpt2", "lpt3", "lpt4", "lpt5", "lpt6", "lpt7", "lpt8", "lpt9",
}
_URL_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*://")
_DRIVE_RE = re.compile(r"^[a-zA-Z]:[\\/]")


class LocalRepositoryError(ValueError):
    """A local path is not a safe, analysable repository root."""

    def __init__(self, message: str, code: str = "invalid_local_path"):
        super().__init__(message)
        self.message = message
        self.code = code


@dataclass(frozen=True)
class ResolvedLocalRepository:
    path: Path
    root: Path
    root_label: str
    path_hash: str
    display_name: str
    is_git: bool
    file_count: int
    total_bytes: int


def _expand(raw: str) -> Path:
    """Expand ``%VAR%``/``$VAR`` references and ``~`` home shorthand.

    Used for configured roots and for candidate paths alike. An undefined
    variable survives expansion unchanged, so it can never silently become
    a relative path: roots then fail ``resolve(strict=True)`` and
    candidates fail the absolute-path check — both fail closed.
    """
    return Path(os.path.expandvars(raw)).expanduser()


def _roots(configured_roots: list[str] | None = None) -> list[Path]:
    raw_roots = configured_roots if configured_roots is not None else settings.local_repo_root_list()
    resolved: list[Path] = []
    for raw in raw_roots:
        try:
            root = _expand(raw).resolve(strict=True)
        except (OSError, RuntimeError) as exc:
            raise LocalRepositoryError(
                "A configured local repository root is unavailable.",
                code="local_root_unavailable",
            ) from exc
        if not root.is_dir():
            raise LocalRepositoryError(
                "A configured local repository root is not a directory.",
                code="local_root_unavailable",
            )
        resolved.append(root)
    return resolved


def _normalized(path: Path) -> str:
    return os.path.normcase(os.path.abspath(str(path)))


def _is_within(candidate: Path, root: Path) -> bool:
    try:
        return os.path.commonpath([_normalized(candidate), _normalized(root)]) == _normalized(root)
    except ValueError:
        return False


def _reject_device_or_unc(raw: str) -> None:
    stripped = raw.strip()
    if stripped.startswith(("\\\\?\\", "\\\\.\\")):
        raise LocalRepositoryError("Windows device paths are not allowed.", code="device_path")
    if stripped.startswith(("\\\\", "//")):
        if not settings.LOCAL_REPO_ALLOW_UNC:
            raise LocalRepositoryError(
                "UNC paths are disabled. Set LOCAL_REPO_ALLOW_UNC=true to use a network share.",
                code="unc_not_allowed",
            )


def _check_no_links(path: Path, root: Path) -> None:
    """Reject symlink/junction components between an allowed root and the path."""
    try:
        relative = path.relative_to(root)
    except ValueError as exc:
        raise LocalRepositoryError("Local repository is outside its allowed root.") from exc
    current = root
    for part in relative.parts:
        current = current / part
        is_link = current.is_symlink()
        is_junction = getattr(current, "is_junction", lambda: False)()
        if is_link or is_junction:
            raise LocalRepositoryError(
                "Symlinks and junctions are disabled inside local repositories.",
                code="symlink_not_allowed",
            )


def _scan_limits(path: Path, max_files: int, max_bytes: int, max_depth: int) -> tuple[int, int]:
    files = 0
    total = 0
    try:
        for current_root, dirs, names in os.walk(path, followlinks=False):
            current = Path(current_root)
            try:
                relative_depth = len(current.relative_to(path).parts)
            except ValueError:
                relative_depth = 0
            if relative_depth > max_depth:
                dirs[:] = []
                continue
            dirs[:] = [d for d in dirs if d != ".git"]
            for name in names:
                file_path = current / name
                try:
                    info = file_path.stat(follow_symlinks=False)
                except OSError:
                    continue
                if not stat.S_ISREG(info.st_mode):
                    continue
                files += 1
                total += max(0, int(info.st_size))
                if files > max_files:
                    raise LocalRepositoryError(
                        f"Local repository exceeds the {max_files}-file analysis limit.",
                        code="local_repo_too_many_files",
                    )
                if total > max_bytes:
                    raise LocalRepositoryError(
                        "Local repository exceeds the configured byte limit.",
                        code="local_repo_too_large",
                    )
    except LocalRepositoryError:
        raise
    except OSError as exc:
        raise LocalRepositoryError(
            "Local repository contents could not be read.",
            code="local_repo_unreadable",
        ) from exc
    return files, total


def resolve_local_repository(
    raw_path: str,
    *,
    configured_roots: list[str] | None = None,
    max_files: int | None = None,
    max_bytes: int | None = None,
    max_depth: int | None = None,
) -> ResolvedLocalRepository:
    """Resolve and validate an operator-approved local repository path."""
    raw = (raw_path or "").strip()
    if not raw:
        raise LocalRepositoryError("Local repository path is required.")
    if "\x00" in raw:
        raise LocalRepositoryError("Local repository path contains a NUL byte.")
    if _URL_RE.match(raw):
        raise LocalRepositoryError(
            "Local repository path must be a filesystem path, not a URL.",
            code="not_a_local_path",
        )
    _reject_device_or_unc(raw)

    candidate = _expand(raw)
    if not candidate.is_absolute():
        raise LocalRepositoryError("Local repository path must be absolute.", code="path_not_absolute")
    if any(part == ".." for part in candidate.parts):
        raise LocalRepositoryError("Path traversal is not allowed.", code="path_traversal")
    for part in candidate.parts:
        stem = part.split(".", 1)[0].lower()
        if os.name == "nt" and stem in _WINDOWS_RESERVED:
            raise LocalRepositoryError("Windows reserved device names are not allowed.", code="device_path")

    roots = _roots(configured_roots)
    if not roots:
        raise LocalRepositoryError(
            "Local repositories are disabled until LOCAL_REPO_ROOTS is configured.",
            code="local_roots_not_configured",
        )

    try:
        resolved = candidate.resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise LocalRepositoryError("Local repository path does not exist.", code="path_not_found") from exc
    if not resolved.is_dir():
        raise LocalRepositoryError("Local repository path must be a directory.", code="not_a_directory")
    if not os.access(resolved, os.R_OK | os.X_OK):
        raise LocalRepositoryError("Local repository path is not readable.", code="path_not_readable")

    chosen_root = next((root for root in roots if _is_within(resolved, root)), None)
    if chosen_root is None:
        raise LocalRepositoryError(
            "Local repository path is outside every allowed root.",
            code="outside_allowed_roots",
        )
    if not settings.LOCAL_REPO_FOLLOW_SYMLINKS:
        _check_no_links(candidate, chosen_root)
    if not _is_within(resolved, chosen_root):
        raise LocalRepositoryError(
            "Local repository resolves outside every allowed root.",
            code="outside_allowed_roots",
        )

    # Rebuild the path from the validated root and its relative part so every
    # later filesystem access uses a path proven to live under that root; the
    # raw user string is never used again after validation.
    try:
        safe_path = resolved.relative_to(chosen_root)
        safe_path = chosen_root.joinpath(safe_path).resolve(strict=True)
    except (OSError, RuntimeError, ValueError) as exc:
        raise LocalRepositoryError(
            "Local repository path could not be confined to its allowed root.",
            code="outside_allowed_roots",
        ) from exc
    if not _is_within(safe_path, chosen_root):
        raise LocalRepositoryError(
            "Local repository resolves outside every allowed root.",
            code="outside_allowed_roots",
        )

    files, total = _scan_limits(
        safe_path,
        max_files if max_files is not None else settings.LOCAL_REPO_MAX_FILES,
        max_bytes if max_bytes is not None else settings.LOCAL_REPO_MAX_BYTES,
        max_depth if max_depth is not None else settings.LOCAL_REPO_MAX_PATH_DEPTH,
    )
    if files == 0:
        raise LocalRepositoryError("Local repository contains no analysable files.", code="empty_repository")
    path_hash = hashlib.sha256(_normalized(safe_path).encode("utf-8")).hexdigest()
    return ResolvedLocalRepository(
        path=safe_path,
        root=chosen_root,
        root_label=(chosen_root.name or str(chosen_root))[:100],
        path_hash=path_hash,
        display_name=(safe_path.name or chosen_root.name or "local-repo")[:255],
        is_git=(safe_path / ".git").exists(),
        file_count=files,
        total_bytes=total,
    )


def local_repository_roots() -> list[str]:
    """Return validated root paths for capability reporting (paths stay internal)."""
    return [str(root) for root in _roots()]


# ---------------------------------------------------------------------------
# Read-only directory browsing
#
# The browser cannot read a host's absolute paths, so the Connect experience
# offers a server-side folder picker. Everything below is strictly read-only,
# resolves symlinks before deciding, and can only ever *list* directories that
# live inside an operator-configured root.
# ---------------------------------------------------------------------------

#: Directory names that are never worth browsing into (dependency caches,
#: language build output, VCS internals). Hidden dot-folders are skipped too.
BROWSE_SKIP_DIRS = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        ".venv",
        "venv",
        "node_modules",
        "__pycache__",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        ".next",
        ".nuxt",
        ".turbo",
        "dist",
        "build",
        "target",
        ".idea",
        ".vscode",
        ".tox",
        "site-packages",
    }
)

#: Hard ceiling so a pathological directory cannot flood the picker.
BROWSE_MAX_ENTRIES = 500


@dataclass(frozen=True)
class BrowsableEntry:
    name: str
    path: str
    is_git_repo: bool
    path_hash: str


@dataclass(frozen=True)
class BrowsableDirectory:
    current_path: str | None
    parent_path: str | None
    is_git_repo: bool
    can_select: bool
    entries: tuple[BrowsableEntry, ...]
    roots: tuple[tuple[str, str], ...]


def _available_roots(configured_roots: list[str] | None = None) -> list[Path]:
    """Roots that currently exist. A missing root is skipped, not fatal."""
    raw_roots = (
        configured_roots
        if configured_roots is not None
        else settings.local_repo_root_list()
    )
    resolved: list[Path] = []
    seen: set[str] = set()
    for raw in raw_roots:
        try:
            root = _expand(raw).resolve(strict=True)
        except (OSError, RuntimeError):
            continue
        if not root.is_dir():
            continue
        key = _normalized(root)
        if key in seen:
            continue
        seen.add(key)
        resolved.append(root)
    return resolved


def _path_hash(path: Path) -> str:
    return hashlib.sha256(_normalized(path).encode("utf-8")).hexdigest()


def _entry_for(path: Path) -> BrowsableEntry:
    return BrowsableEntry(
        name=path.name or str(path),
        path=str(path),
        is_git_repo=(path / ".git").exists(),
        path_hash=_path_hash(path),
    )


def _sort_entries(entries: list[BrowsableEntry]) -> list[BrowsableEntry]:
    """Git repositories first, then case-insensitive alphabetical."""
    return sorted(entries, key=lambda entry: (not entry.is_git_repo, entry.name.lower()))


def require_local_roots_configured() -> None:
    if not settings.local_repo_root_list():
        raise LocalRepositoryError(
            "Local repositories are disabled until LOCAL_REPO_ROOTS is configured.",
            code="local_roots_not_configured",
        )


def browse_local_directory(
    raw_path: str | None = None,
    *,
    configured_roots: list[str] | None = None,
) -> BrowsableDirectory:
    """List one directory inside an allowed root, or the configured roots.

    ``raw_path`` empty returns the roots overview. Any path outside the roots,
    any symlink/junction component, any traversal segment and any device or UNC
    path is rejected with :class:`LocalRepositoryError`. Read-only: nothing is
    created, executed or written.
    """
    roots = _available_roots(configured_roots)
    if not roots:
        raise LocalRepositoryError(
            "No allowed local repository root is currently available.",
            code="local_roots_unavailable",
        )
    root_labels = tuple(
        ((root.name or str(root))[:100], str(root)) for root in roots
    )

    raw = (raw_path or "").strip()
    if not raw:
        # Roots overview: the roots themselves are the browsable entries.
        entries = [_entry_for(root) for root in roots]
        return BrowsableDirectory(
            current_path=None,
            parent_path=None,
            is_git_repo=False,
            can_select=False,
            entries=tuple(_sort_entries(entries)),
            roots=root_labels,
        )

    if "\x00" in raw:
        raise LocalRepositoryError("Directory path contains a NUL byte.", code="invalid_local_path")
    if _URL_RE.match(raw):
        raise LocalRepositoryError(
            "Directory path must be a filesystem path, not a URL.",
            code="not_a_local_path",
        )
    _reject_device_or_unc(raw)

    candidate = _expand(raw)
    if not candidate.is_absolute():
        raise LocalRepositoryError("Directory path must be absolute.", code="path_not_absolute")
    if any(part == ".." for part in candidate.parts):
        raise LocalRepositoryError("Path traversal is not allowed.", code="path_traversal")

    try:
        resolved = candidate.resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise LocalRepositoryError("Directory does not exist.", code="path_not_found") from exc
    if not resolved.is_dir():
        raise LocalRepositoryError("Path is not a directory.", code="not_a_directory")

    chosen_root = next((root for root in roots if _is_within(resolved, root)), None)
    if chosen_root is None:
        raise LocalRepositoryError(
            "Directory is outside every allowed root.",
            code="outside_allowed_roots",
        )
    if not settings.LOCAL_REPO_FOLLOW_SYMLINKS:
        _check_no_links(candidate, chosen_root)
    # Re-check after resolution so a symlinked segment cannot escape.
    if not _is_within(resolved, chosen_root):
        raise LocalRepositoryError(
            "Directory resolves outside every allowed root.",
            code="outside_allowed_roots",
        )
    if not os.access(resolved, os.R_OK | os.X_OK):
        raise LocalRepositoryError("Directory is not readable.", code="path_not_readable")

    entries: list[BrowsableEntry] = []
    seen_children: set[str] = set()
    try:
        with os.scandir(resolved) as scan:
            for item in scan:
                if len(entries) >= BROWSE_MAX_ENTRIES:
                    break
                name = item.name
                if name.startswith(".") or name.lower() in BROWSE_SKIP_DIRS:
                    continue
                raw_child = Path(item.path)
                try:
                    if not item.is_dir(follow_symlinks=False):
                        continue
                    child = raw_child.resolve(strict=True)
                except (OSError, RuntimeError):
                    continue
                if not child.is_dir() or not _is_within(child, chosen_root):
                    # Symlink pointing out of the sandbox: never listed.
                    continue
                # When links are disabled, opening the entry would be rejected,
                # so it must not be offered at all.
                if not settings.LOCAL_REPO_FOLLOW_SYMLINKS and (
                    raw_child.is_symlink()
                    or getattr(raw_child, "is_junction", lambda: False)()
                ):
                    continue
                # Two names can point at one directory (a junction, a case
                # alias). Listing it twice would duplicate the row and the
                # React key, so the first name wins.
                key = _normalized(child)
                if key in seen_children:
                    continue
                seen_children.add(key)
                entries.append(_entry_for(child))
    except OSError as exc:
        raise LocalRepositoryError(
            "Directory contents could not be read.",
            code="path_not_readable",
        ) from exc

    parent = resolved.parent
    parent_path = str(parent) if _is_within(parent, chosen_root) and parent != resolved else None

    return BrowsableDirectory(
        current_path=str(resolved),
        parent_path=parent_path,
        is_git_repo=(resolved / ".git").exists(),
        # Any directory inside an allowed root is connectable; the picker still
        # highlights Git checkouts because they unlock review features.
        can_select=True,
        entries=tuple(_sort_entries(entries)),
        roots=root_labels,
    )
