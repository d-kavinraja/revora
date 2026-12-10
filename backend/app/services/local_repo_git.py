"""Read-only Git introspection for connected local repositories.

All Git access is read-only (remote/status/log queries) and bounded by a
short timeout. Repository code is never executed. The local path is used
only to resolve the workspace; it is never included in returned payloads.
"""

from __future__ import annotations

import asyncio
import os
import re
import time
from typing import Any

import httpx

GIT_TIMEOUT_SECONDS = 5.0
GITHUB_AVATAR_TIMEOUT_SECONDS = 5.0

#: Commit ids are hex only. Anything else (a flag, a ref expression, a path)
#: never reaches git as an argument.
_SHA_RE = re.compile(r"^[0-9a-fA-F]{4,40}$")

#: One legal ref component: starts alphanumeric/underscore, then git's
#: punctuation set. This is stricter than git check-ref-format where it
#: matters (no leading dot, no "..", no ".lock", no "@{").
_REF_COMPONENT_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9._-]*$")

_SPECIAL_REFS = frozenset(
    {
        "HEAD",
        "FETCH_HEAD",
        "ORIG_HEAD",
        "MERGE_HEAD",
        "CHERRY_PICK_HEAD",
        "REVERT_HEAD",
        "BISECT_HEAD",
    }
)

_REF_FORBIDDEN_CHARS = frozenset(" ~^:?*[\\\x00\n\r\t")

#: Options that can execute code, write files, or read another repository.
#: A caller-supplied value must never be able to become one of these.
_FORBIDDEN_GIT_OPTIONS = frozenset(
    {
        "-c",
        "-o",
        "--output",
        "--exec",
        "--upload-pack",
        "--receive-pack",
        "--git-dir",
        "--work-tree",
        "--config-env",
        "--namespace",
        "--open-files-in-pager",
        "--no-index",
    }
)


def validate_git_sha(value: Any) -> str | None:
    """Return the commit id when it is 4-40 hex chars, else None."""
    if not isinstance(value, str):
        return None
    if any(ch in value for ch in "\x00\n\r\t "):
        return None
    candidate = value.strip()
    return candidate if _SHA_RE.fullmatch(candidate) else None


def is_safe_git_ref(value: Any) -> bool:
    """Accept a short ref (main, origin/main) or a full refs/... name.

    Rejects flag-shaped values, revision expressions (.., @{, ~, ^),
    control characters, empty components, dot-files and .lock.
    """
    if not isinstance(value, str):
        return False
    if any(ch in value for ch in "\x00\n\r\t"):
        return False
    candidate = value.strip()
    if not candidate or len(candidate) > 255:
        return False
    if candidate in _SPECIAL_REFS:
        return True
    if candidate.startswith(("-", "/")) or candidate.endswith(("/", ".")):
        return False
    if ".." in candidate or "@{" in candidate or "//" in candidate:
        return False
    if any(ch in _REF_FORBIDDEN_CHARS for ch in candidate):
        return False
    for component in candidate.split("/"):
        if not component or component.startswith(".") or component.endswith(".lock"):
            return False
        if not _REF_COMPONENT_RE.fullmatch(component):
            return False
    return True


def is_safe_git_path(value: Any) -> bool:
    """Accept a repo-relative path that can safely follow "--"."""
    if not isinstance(value, str):
        return False
    if not value or len(value) > 4096:
        return False
    if any(ch in value for ch in "\x00\n\r"):
        return False
    normalised = value.replace("\\", "/").strip()
    if not normalised or normalised.startswith(("/", "-")):
        return False
    if re.match(r"^[A-Za-z]:", normalised):
        return False
    return all(part not in ("", ".", "..") for part in normalised.split("/"))


_GITHUB_REMOTE_PATTERNS = (
    re.compile(r"^https?://github\.com/([^/]+)/([^/]+?)(?:\.git)?/?$"),
    re.compile(r"^git@github\.com:([^/]+)/([^/]+?)(?:\.git)?/?$"),
    re.compile(r"^ssh://git@github\.com/([^/]+)/([^/]+?)(?:\.git)?/?$"),
)

#: Identity lookups cached per (owner, repo, authenticated) for a short window.
#: Failures are deliberately *not* cached so a transient error cannot pin a
#: repository to "unknown" for the life of the process.
_GITHUB_IDENTITY_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
GITHUB_IDENTITY_CACHE_SECONDS = 900.0


def parse_github_remote(url: str | None) -> tuple[str, str] | None:
    """Extract (owner, repository) from supported GitHub remote URLs."""
    if not url:
        return None
    candidate = url.strip()
    for pattern in _GITHUB_REMOTE_PATTERNS:
        match = pattern.match(candidate)
        if match:
            return (match.group(1), match.group(2))
    return None


#: GitHub's noreply addresses embed the account login. Deriving the avatar URL
#: from the commit metadata avoids a GitHub API call per commit (and works
#: offline); anything else falls back to initials in the UI.
_GITHUB_NOREPLY_RE = re.compile(
    r"^(?:\d+\+)?([A-Za-z0-9](?:[A-Za-z0-9-]{0,38}))(?:\[bot\])?@users\.noreply\.github\.com$",
    re.IGNORECASE,
)


def github_avatar_for_email(email: str | None) -> str | None:
    """Return a stable GitHub avatar URL for a noreply address, else None."""
    if not email:
        return None
    match = _GITHUB_NOREPLY_RE.match(email.strip())
    if not match:
        return None
    login = match.group(1)
    if login.startswith("-") or login.endswith("-") or "--" in login:
        return None
    return f"https://github.com/{login}.png?size=80"


_LANGUAGE_BY_EXTENSION = {
    "ts": "TypeScript",
    "tsx": "TypeScript",
    "mts": "TypeScript",
    "cts": "TypeScript",
    "js": "JavaScript",
    "jsx": "JavaScript",
    "mjs": "JavaScript",
    "cjs": "JavaScript",
    "py": "Python",
    "rb": "Ruby",
    "php": "PHP",
    "go": "Go",
    "rs": "Rust",
    "java": "Java",
    "kt": "Kotlin",
    "kts": "Kotlin",
    "swift": "Swift",
    "scala": "Scala",
    "cs": "C#",
    "c": "C",
    "h": "C",
    "cc": "C++",
    "cpp": "C++",
    "hpp": "C++",
    "sh": "Shell",
    "bash": "Shell",
    "zsh": "Shell",
    "ps1": "PowerShell",
    "json": "JSON",
    "yml": "YAML",
    "yaml": "YAML",
    "xml": "XML",
    "html": "HTML",
    "htm": "HTML",
    "css": "CSS",
    "scss": "SCSS",
    "less": "Less",
    "sql": "SQL",
    "gql": "GraphQL",
    "graphql": "GraphQL",
    "md": "Markdown",
    "markdown": "Markdown",
    "ini": "INI",
    "toml": "TOML",
}

_SPECIAL_FILE_LANGUAGES = {
    "dockerfile": "Dockerfile",
    "makefile": "Makefile",
    "gemfile": "Ruby",
    "rakefile": "Ruby",
}


def _detect_primary_language(tracked_files: str) -> str | None:
    """Most common language among tracked files, by file count.

    Uses `git ls-files` output only — no file contents are read and no extra
    process is spawned per file.
    """
    counts: dict[str, int] = {}
    for raw_line in tracked_files.splitlines():
        name = raw_line.strip().rsplit("/", 1)[-1]
        if not name:
            continue
        lowered = name.lower()
        if lowered in _SPECIAL_FILE_LANGUAGES:
            language = _SPECIAL_FILE_LANGUAGES[lowered]
        elif "." in name:
            extension = lowered.rsplit(".", 1)[-1]
            language = _LANGUAGE_BY_EXTENSION.get(extension)
        else:
            language = None
        if language:
            counts[language] = counts.get(language, 0) + 1
    if not counts:
        return None
    return max(counts.items(), key=lambda item: item[1])[0]



#: Config overrides applied to every git invocation. Repository-controlled
#: configuration must never be able to run an external diff/textconv driver, a
#: filesystem monitor, or a pager. Values are inert (empty/disabled).
#:
#: Deliberately NOT overridden: core.autocrlf / core.safecrlf. Those are
#: environment settings, not a code-execution surface. Forcing autocrlf=false
#: while the user's config normalizes line endings on add makes git report
#: spurious differences between an unchanged index entry and its worktree file.
_HARDENED_GIT_CONFIG: tuple[str, ...] = (
    "-c", "core.quotepath=false",
    "-c", "core.pager=cat",
    "-c", "core.fsmonitor=false",
    "-c", "diff.noprefix=false",
    "-c", "diff.mnemonicPrefix=false",
    "-c", "diff.renames=true",
    "-c", "log.showSignature=false",
    "-c", "color.ui=false",
)

#: Environment overrides that keep git non-interactive and read-only:
#: no pager, no terminal prompts, and no opportunistic index writes.
_HARDENED_GIT_ENV: dict[str, str] = {
    "GIT_PAGER": "cat",
    "GIT_TERMINAL_PROMPT": "0",
    "GIT_OPTIONAL_LOCKS": "0",
    "LC_ALL": "C",
}


def _git_env() -> dict[str, str]:
    env = dict(os.environ)
    env.update(_HARDENED_GIT_ENV)
    # A user's diff driver must never run: GIT_EXTERNAL_DIFF (unlike a git
    # config value) cannot be overridden with "-c diff.external=", because an
    # empty value still makes git try to spawn "" and fail every diff.
    env.pop("GIT_EXTERNAL_DIFF", None)
    env.pop("GIT_DIFF_OPTS", None)
    return env


def _reject_unsafe_args(args: list[str]) -> bool:
    """Return True when any argument could execute code or write a file."""
    for arg in args:
        if not isinstance(arg, str) or not arg:
            return True
        if "\x00" in arg or "\n" in arg or "\r" in arg:
            return True
        if arg.startswith("-") and arg.split("=", 1)[0].lower() in _FORBIDDEN_GIT_OPTIONS:
            return True
    return False


async def _run_git_result(
    args: list[str], cwd: str, *, max_bytes: int = 1_000_000
) -> tuple[int, str]:
    """Run a read-only git command and return `(returncode, stdout)`.

    Single git execution path: no shell, bounded timeout, kill on timeout,
    output byte cap, hardened config/environment, stderr discarded. Callers
    only invoke read-only subcommands. No repository code is executed.

    `returncode` is -1 when git could not run at all (missing binary, refused
    arguments, timeout). Callers that only need success can use `_run_git`;
    callers that must distinguish "command failed" from "no output" (for
    example the Local Review collector, which reports actionable errors) use
    this function.
    """
    if _reject_unsafe_args(args):
        return -1, ""
    try:
        proc = await asyncio.create_subprocess_exec(
            "git",
            *_HARDENED_GIT_CONFIG,
            *args,
            cwd=cwd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            env=_git_env(),
        )
    except (FileNotFoundError, NotImplementedError, OSError):
        return -1, ""
    try:
        stdout, _ = await asyncio.wait_for(
            proc.communicate(), timeout=GIT_TIMEOUT_SECONDS
        )
    except TimeoutError:
        proc.kill()
        try:
            await proc.communicate()
        except Exception:
            pass
        return -1, ""
    if len(stdout) > max_bytes:
        stdout = stdout[:max_bytes]
    return proc.returncode, stdout.decode("utf-8", errors="replace")


async def _run_git_bytes(
    args: list[str], cwd: str, *, max_bytes: int = 1_000_000, timeout: float | None = None
) -> tuple[int, bytes]:
    """Run a read-only git command and return raw `(returncode, stdout)` bytes.

    Same hardening and refusal rules as :func:`_run_git_result`, but stdout is
    not decoded: ``git archive --format=tar`` emits a binary stream that the
    Local Review snapshot workspace extracts in memory.
    """
    if _reject_unsafe_args(args):
        return -1, b""
    try:
        proc = await asyncio.create_subprocess_exec(
            "git",
            *_HARDENED_GIT_CONFIG,
            *args,
            cwd=cwd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            env=_git_env(),
        )
    except (FileNotFoundError, NotImplementedError, OSError):
        return -1, b""
    try:
        stdout, _ = await asyncio.wait_for(
            proc.communicate(), timeout=timeout or GIT_TIMEOUT_SECONDS
        )
    except TimeoutError:
        proc.kill()
        try:
            await proc.communicate()
        except Exception:
            pass
        return -1, b""
    if len(stdout) > max_bytes:
        return -1, b""
    return proc.returncode, stdout


async def _run_git(args: list[str], cwd: str, *, max_bytes: int = 1_000_000) -> str | None:
    """Run a read-only git command and return trimmed stdout, or None on failure."""
    returncode, stdout = await _run_git_result(args, cwd, max_bytes=max_bytes)
    if returncode != 0:
        return None
    return stdout.strip()


async def get_local_git_info(path: str) -> dict[str, Any]:
    """Collect read-only git metadata for a local checkout."""
    origin = await _run_git(["remote", "get-url", "origin"], path)
    branch = await _run_git(["rev-parse", "--abbrev-ref", "HEAD"], path)
    latest_commit = await _run_git(["log", "-1", "--pretty=%H"], path)
    status_output = await _run_git(["status", "--porcelain"], path)
    status = "unknown"
    if status_output is not None:
        status = "dirty" if status_output else "clean"
    return {
        "origin": origin,
        "branch": branch or None,
        "latest_commit": latest_commit or None,
        "status": status,
        "has_remote": bool(origin),
    }


async def fetch_github_identity(
    owner: str, repo: str, *, token: str | None = None
) -> dict[str, Any] | None:
    """Fetch GitHub identity metadata (owner, repo, avatar_url, visibility).

    When ``token`` is given the call is authenticated, which both allows
    private/internal repositories to resolve and moves the request onto the
    token's own rate limit instead of the 60 requests/hour anonymous budget.
    """
    cache_key = f"{owner}/{repo}|{'auth' if token else 'anon'}"
    cached = _GITHUB_IDENTITY_CACHE.get(cache_key)
    if cached is not None:
        cached_at, cached_identity = cached
        if time.monotonic() - cached_at < GITHUB_IDENTITY_CACHE_SECONDS:
            return dict(cached_identity)
    identity: dict[str, Any] | None = None
    headers = {"Accept": "application/vnd.github+json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    try:
        async with httpx.AsyncClient(
            timeout=GITHUB_AVATAR_TIMEOUT_SECONDS,
            follow_redirects=False,
        ) as client:
            response = await client.get(
                f"https://api.github.com/repos/{owner}/{repo}",
                headers=headers,
            )
            if response.status_code == 200:
                data = response.json()
                # GitHub carries the avatar on the owner object, not at the
                # repository top level; reading the top level silently
                # yielded None and every surface fell back to initials.
                owner_payload = data.get("owner")
                if isinstance(owner_payload, dict):
                    avatar_url = owner_payload.get("avatar_url")
                else:
                    avatar_url = data.get("avatar_url")
                raw_visibility = data.get("visibility")
                raw_private = data.get("private")
                if isinstance(raw_visibility, str) and raw_visibility in ("public", "private", "internal"):
                    visibility = raw_visibility
                elif isinstance(raw_private, bool):
                    visibility = "private" if raw_private else "public"
                else:
                    visibility = "unknown"
                identity = {
                    "owner": owner,
                    "repo": repo,
                    "avatar_url": avatar_url if isinstance(avatar_url, str) else None,
                    "visibility": visibility,
                    "is_private": raw_private if isinstance(raw_private, bool) else None,
                }
            elif response.status_code == 404 and not token:
                # GitHub answers 404 to anonymous callers for repositories
                # they may not see. The remote came from a local checkout, so
                # the repository exists: it is simply not public. (A renamed
                # or deleted remote also 404s; visibility_source records that
                # this value was inferred rather than returned by the API.)
                # With a token, 404 means "no access", which stays unknown.
                identity = {
                    "owner": owner,
                    "repo": repo,
                    "avatar_url": None,
                    "visibility": "private",
                    "is_private": True,
                    "visibility_source": "anonymous_not_found",
                }
    except Exception:
        identity = None
    if identity is not None:
        _GITHUB_IDENTITY_CACHE[cache_key] = (time.monotonic(), dict(identity))
    return identity


def is_safe_health_url(url: str | None) -> bool:
    """Conservative SSRF guard for user-configured health check URLs."""
    if not url or not isinstance(url, str):
        return False
    from urllib.parse import urlsplit

    try:
        parts = urlsplit(url.strip())
    except ValueError:
        return False
    if parts.scheme not in ("http", "https"):
        return False
    if not parts.hostname:
        return False
    if parts.username or parts.password:
        return False
    return not parts.fragment


async def verify_health_endpoint(url: str) -> dict[str, Any]:
    """Perform one bounded GET. Never follows redirects."""
    started = time.monotonic()
    try:
        async with httpx.AsyncClient(
            timeout=5.0,
            follow_redirects=False,
        ) as client:
            response = await client.get(url, headers={"Accept": "application/json"})
    except httpx.HTTPError as exc:
        return {
            "ok": False,
            "status_code": None,
            "error_type": type(exc).__name__,
            "latency_ms": round((time.monotonic() - started) * 1000.0, 1),
        }
    return {
        "ok": response.status_code < 500,
        "status_code": response.status_code,
        "error_type": None,
        "latency_ms": round((time.monotonic() - started) * 1000.0, 1),
    }


# ───────────────── Feature 4/5: read-only git explorer (reuses _run_git) ─────────────────

async def list_branches(path: str) -> dict[str, Any]:
    """Read-only branch list. Reuses `_run_git`; no mutation. No local paths in output."""
    fmt = "%(refname)\x1f%(refname:short)\x1f%(objectname:short)\x1f%(subject)\x1f%(authorname)\x1f%(committerdate:iso8601)\x1f%(upstream:short)\x1f%(upstream)\x1f%(HEAD)"
    raw = await _run_git(["for-each-ref", f"--format={fmt}", "refs/heads", "refs/remotes"], path)
    current_raw = await _run_git(["rev-parse", "--abbrev-ref", "HEAD"], path)
    current = current_raw or "HEAD"
    branches: list[dict[str, Any]] = []
    if raw:
        for line in raw.splitlines():
            parts = line.split("\x1f")
            if len(parts) < 9:
                continue
            refname, short, sha, subject, author, date, upstream, _upstream_full, head_flag = parts[:9]
            kind = "remote" if refname.startswith("refs/remotes/") else "local"
            ahead = behind = None
            if upstream and is_safe_git_ref(upstream) and is_safe_git_ref(refname):
                counts = await _run_git(["rev-list", "--left-right", "--count", f"{upstream}...{refname}"], path)
                if counts:
                    segs = counts.split()
                    if len(segs) == 2 and segs[0].isdigit() and segs[1].isdigit():
                        behind = int(segs[0])
                        ahead = int(segs[1])
            branches.append({
                "name": short,
                "ref": refname,
                "kind": kind,
                "is_remote": kind == "remote",
                "is_current": head_flag == "*" or short == current,
                "short_sha": sha or None,
                "last_commit_message": subject or None,
                "last_commit_author": author or None,
                "last_commit_date": date or None,
                "upstream": upstream or None,
                "ahead": ahead,
                "behind": behind,
            })
    return {"current_branch": current, "branch_count": len(branches), "branches": branches}


def _numstat_block(block: str) -> tuple[int, int, int]:
    """Parse trailing `git show --numstat` lines for one commit."""
    files = insertions = deletions = 0
    for line in block.splitlines():
        parts = line.split("\t")
        if len(parts) >= 3 and parts[0].isdigit() and parts[1].isdigit():
            files += 1
            insertions += int(parts[0])
            deletions += int(parts[1])
    return files, insertions, deletions


async def list_commits(path: str, *, branch: str = "HEAD", limit: int = 50, skip: int = 0) -> dict[str, Any]:
    """Paginated read-only commit list. No local paths."""
    safe_branch = branch if is_safe_git_ref(branch) else "HEAD"
    total_raw = await _run_git(["rev-list", "--count", safe_branch], path)
    total = int(total_raw) if total_raw and total_raw.isdigit() else None
    sep = "\x1e"
    fmt = sep + "%H\x1f%h\x1f%s\x1f%an\x1f%ae\x1f%aI\x1f%cn\x1f%ce\x1f%cI\x1f%P\x1f%D"
    raw = await _run_git(
        [
            "log", safe_branch, f"--max-count={int(limit)}", f"--skip={int(skip)}",
            f"--pretty=format:{fmt}", "--numstat",
        ],
        path,
    )
    commits: list[dict[str, Any]] = []
    if raw:
        for chunk in raw.split(sep):
            chunk = chunk.strip("\n")
            if not chunk:
                continue
            lines = chunk.splitlines()
            header = lines[0].split("\x1f")
            if len(header) < 11:
                continue
            sha, short, subject, author, author_email, author_date, committer, committer_email, committer_date, parents, refs = header[:11]
            files, ins, dels = _numstat_block("\n".join(lines[1:]))
            commits.append({
                "sha": sha or None,
                "short_sha": short or (sha[:7] if sha else None),
                "subject": subject or None,
                "author_name": author or None,
                "author_email": author_email or None,
                "author_avatar": github_avatar_for_email(author_email),
                "author_date": author_date or None,
                "committer_name": committer or None,
                "committer_email": committer_email or None,
                "committer_date": committer_date or None,
                "parents": [p for p in parents.split() if p] if parents else [],
                "refs": [r.strip() for r in refs.split(",") if r.strip()] if refs else [],
                "files_changed": files,
                "insertions": ins,
                "deletions": dels,
            })
    return {"branch": safe_branch, "total": total, "limit": int(limit), "skip": int(skip), "commits": commits}


async def commit_detail(path: str, sha: str) -> dict[str, Any] | None:
    """Read-only single commit detail. No local paths; no raw diff bytes here."""
    safe = validate_git_sha(sha)
    if not safe:
        return None
    meta_fmt = "%H\x1f%h\x1f%s\x1f%an\x1f%ae\x1f%aI\x1f%cn\x1f%ce\x1f%cI\x1f%P\x1f%B"
    meta_raw = await _run_git(["show", "--no-patch", f"--pretty=format:{meta_fmt}", safe], path)
    if not meta_raw:
        return None
    meta_lines = meta_raw.splitlines()
    header = meta_lines[0].split("\x1f")
    if len(header) < 11:
        return None
    sha_full, short, subject, author, author_email, author_date, committer, committer_email, committer_date, parents, body_full = header[:11]
    # `%B` can span lines; only the first line lands in the header split. Join
    # the remainder back so long and multi-line messages stay complete.
    full_message = "\n".join([body_full, *meta_lines[1:]]).strip()
    body = "\n".join(meta_lines[1:]).strip() if len(meta_lines) > 1 else ""
    full_message = full_message or subject
    namestatus_raw = await _run_git(["show", "--name-status", "-M", "--format=", safe], path)
    files: list[dict[str, Any]] = []
    status_map = {"A": "added", "M": "modified", "D": "deleted", "R": "renamed", "C": "copied", "T": "modified", "U": "modified"}
    if namestatus_raw:
        for line in namestatus_raw.splitlines():
            parts = line.split("\t")
            if len(parts) >= 2 and parts[0]:
                status = parts[0][0]
                files.append({
                    "status": status_map.get(status, "modified"),
                    "path": parts[1] or None,
                    "old_path": parts[1] if status == "R" and len(parts) >= 3 else None,
                    "new_path": parts[2] if status == "R" and len(parts) >= 3 else None,
                })
    numstat_raw = await _run_git(["show", "--numstat", "--format=", safe], path)
    ins_map: dict[str, tuple[int, int]] = {}
    if numstat_raw:
        for line in numstat_raw.splitlines():
            parts = line.split("\t")
            if len(parts) >= 3 and parts[0].isdigit() and parts[1].isdigit():
                key = parts[2] or parts[-1]
                ins_map[key] = (int(parts[0]), int(parts[1]))
    for f in files:
        key = f.get("new_path") or f.get("path") or ""
        ins, dels = ins_map.get(key, ins_map.get(f.get("old_path") or "", (0, 0)))
        f["insertions"] = ins
        f["deletions"] = dels
    return {
        "sha": sha_full or None,
        "short_sha": short or None,
        "subject": subject or None,
        "author_name": author or None,
        "author_email": author_email or None,
        "author_avatar": github_avatar_for_email(author_email),
        "author_date": author_date or None,
        "committer_name": committer or None,
        "committer_email": committer_email or None,
        "committer_date": committer_date or None,
        "parents": [p for p in parents.split() if p] if parents else [],
        "message": full_message or subject or None,
        "body": body or None,
        "files": files,
        "files_changed": len(files),
    }


async def repo_about(path: str) -> dict[str, Any]:
    """Read-only 'about' metadata. No local path exposure; remote sanitized."""
    remote_raw = await _run_git(["config", "--get", "remote.origin.url"], path)
    branch = await _run_git(["rev-parse", "--abbrev-ref", "HEAD"], path)
    total_commits_raw = await _run_git(["rev-list", "--count", "HEAD"], path)
    total_commits = int(total_commits_raw) if total_commits_raw and total_commits_raw.isdigit() else None
    first_raw = await _run_git(["rev-list", "--max-parents=0", "HEAD"], path)
    first_commit = first_raw.splitlines()[0] if first_raw else None
    first_date = await _run_git(["show", "-s", "--format=%aI", first_commit], path) if first_commit else None
    latest_date = await _run_git(["log", "-1", "--format=%aI"], path)
    contributors_raw = await _run_git(["shortlog", "-sne", "HEAD"], path)
    contributors = len([line for line in contributors_raw.splitlines() if line.strip()]) if contributors_raw else 0
    remote_url = remote_raw or None
    if remote_url and "://" in remote_url:
        scheme, rest = remote_url.split("://", 1)
        if "@" in rest:
            rest = rest.split("@", 1)[1]
        remote_url = f"{scheme}://{rest}"
    total_branches_raw = await _run_git(["for-each-ref", "--format=%(refname)", "refs/heads", "refs/remotes"], path)
    total_branches = len([line for line in total_branches_raw.splitlines() if line.strip()]) if total_branches_raw else 0
    tracked_files = await _run_git(["ls-files"], path)
    primary_language = _detect_primary_language(tracked_files or "")
    return {
        "name": None,
        "description": None,
        "current_branch": branch or None,
        "total_commits": total_commits,
        "total_branches": total_branches,
        "total_contributors": contributors,
        "first_commit_date": first_date,
        "latest_commit_date": latest_date,
        "remote_url": remote_url,
        "primary_language": primary_language,
    }
