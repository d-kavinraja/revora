"""Centralized constants for the Revora codebase.

All shared constants (skip directories, file patterns, limits) are defined here
to avoid duplication across modules.
"""

# Directories to skip during filesystem traversal.
#
# This is the single directory-exclusion policy for the whole codebase: the
# intelligence walker (``app.intelligence.repo_walker``), every code-graph
# builder (``app.indexing.*``) and metadata generation all consult it through
# :func:`should_skip_dir`, so an inventory and the graphs built from it can
# never disagree about which directories exist.
#
# Entries are matched case-insensitively (see :func:`should_skip_dir`).
SKIP_DIRS: frozenset[str] = frozenset(
    {
        # Version control
        ".git",
        ".hg",
        ".svn",
        # Python bytecode / virtual environments / installed packages
        "__pycache__",
        "venv",
        ".venv",
        "virtualenv",
        ".virtualenv",
        "env",
        ".env",
        "site-packages",
        "dist-packages",
        "__pypackages__",
        "pypackages",
        ".pypackages",
        ".eggs",
        "eggs",
        "develop-eggs",
        ".nox",
        ".direnv",
        "pip-wheel-metadata",
        # JavaScript / TypeScript dependencies and build output
        "node_modules",
        "bower_components",
        "jspm_packages",
        ".yarn",
        ".pnpm-store",
        ".next",
        ".nuxt",
        ".svelte-kit",
        ".turbo",
        ".parcel-cache",
        ".sass-cache",
        # Generic build output and vendored trees
        "build",
        "dist",
        "target",
        "vendor",
        "third_party",
        "third-party",
        "thirdparty",
        "parts",
        "downloads",
        "sdist",
        "wheels",
        # Tool caches and scratch space
        ".idea",
        ".vscode",
        "coverage",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        ".hypothesis",
        ".tox",
        ".cache",
        "tmp",
        "temp",
    }
)

#: Directory-name suffixes that are always dependency metadata, never source.
#: Matched as a plain ``str.endswith`` after lower-casing, which is how
#: ``….egg-info`` directories are recognised (they cannot be listed literally
#: because the name varies per project).
SKIP_DIR_SUFFIXES: tuple[str, ...] = ("egg-info",)

_SKIP_DIRS_LOWER: frozenset[str] = frozenset(name.lower() for name in SKIP_DIRS)


def should_skip_dir(name: str) -> bool:
    """True when a directory name must not be traversed by any scanner.

    The single predicate shared by the repository walker, the eight code-graph
    builders and metadata generation. Matching is case-insensitive so a
    Windows checkout of the same repository yields the same inventory as a
    POSIX one, and ``*.egg-info`` is handled as a suffix because its name is
    project-specific.

    Only the *directory name* is inspected, never the path, so a first-party
    directory is never excluded for the contents of its parents alone.
    """
    if not name:
        return True
    lowered = name.lower()
    if lowered in _SKIP_DIRS_LOWER:
        return True
    return any(lowered.endswith(suffix) for suffix in SKIP_DIR_SUFFIXES)


def filter_skip_dirs(dir_names: list[str]) -> list[str]:
    """Filter an ``os.walk`` ``dirs`` list in place-safe fashion.

    Used as ``dirs[:] = filter_skip_dirs(dirs)`` so every traversal applies the
    identical policy. Keeping the call identical in each builder is what makes
    the inventory and the graphs agree.
    """
    return [name for name in dir_names if not should_skip_dir(name)]


def is_vendored_path(path: str | None) -> bool:
    """True when a relative path lives inside a conventional vendor tree.

    Used to rank first-party evidence ahead of vendored evidence without
    discarding it, so a report can still say what was found. Purely
    path-based: no file is read and no import is resolved.
    """
    if not path:
        return False
    segments = str(path).replace("\\", "/").split("/")
    # Only directory segments are inspected: a first-party file that happens to
    # be named like an excluded directory (".env") is not vendored code.
    directories = [segment for segment in segments[:-1] if segment]
    return any(should_skip_dir(segment) for segment in directories)


# File extensions to skip (binary, compiled, etc.)
SKIP_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".pyc",
        ".pyo",
        ".pyd",
        ".so",
        ".dll",
        ".exe",
        ".bin",
        ".dat",
        ".db",
        ".sqlite",
        ".sqlite3",
        ".jpg",
        ".jpeg",
        ".png",
        ".gif",
        ".bmp",
        ".ico",
        ".svg",
        ".webp",
        ".mp3",
        ".mp4",
        ".avi",
        ".mov",
        ".wmv",
        ".flv",
        ".webm",
        ".zip",
        ".tar",
        ".gz",
        ".bz2",
        ".xz",
        ".7z",
        ".rar",
        ".pdf",
        ".doc",
        ".docx",
        ".xls",
        ".xlsx",
        ".ppt",
        ".pptx",
        ".woff",
        ".woff2",
        ".ttf",
        ".eot",
        ".lock",
        ".min.js",
        ".min.css",
        ".map",
    }
)

# Maximum file size to read (in characters)
MAX_FILE_READ_CHARS: int = 10000

# Maximum number of files to scan per detector
MAX_FILES_PER_DETECTOR: int = 200

# Token estimation: characters per token (rough approximation)
CHARS_PER_TOKEN: int = 4

# Default token budget for context retrieval
DEFAULT_TOKEN_BUDGET: int = 10000

# Maximum review limit for API queries
MAX_REVIEW_LIMIT: int = 100

# SSE stream maximum connection lifetime (in seconds)
SSE_MAX_CONNECTION_LIFETIME: int = 300

# SSE heartbeat interval (in seconds)
SSE_HEARTBEAT_INTERVAL: int = 30

# LLM call timeout (in seconds) - 300s (5 minutes) allows deep PR reviews for complex/slow models
LLM_DEFAULT_TIMEOUT: int = 300

# GitHub API timeout (in seconds)
GITHUB_API_TIMEOUT: int = 30

# Database connection pool settings
DB_POOL_SIZE: int = 20
DB_MAX_OVERFLOW: int = 10
DB_POOL_TIMEOUT: int = 30
DB_POOL_RECYCLE: int = 3600

# Rate limiting defaults
RATE_LIMIT_LOGIN: int = 5  # per minute per IP
RATE_LIMIT_REGISTER: int = 3  # per minute per IP
RATE_LIMIT_GITHUB_AUTH: int = 10  # per minute per IP

# JWT token expiry (in minutes)
JWT_ACCESS_TOKEN_EXPIRE_MINUTES: int = 60 * 24  # 1 day

# Provider fallback configuration
PROVIDER_MAX_RETRIES: int = 3
PROVIDER_BACKOFF_MAX_SECONDS: int = 8

# Usage history maximum size
USAGE_HISTORY_MAX_SIZE: int = 1000

# Repository health score weights
HEALTH_WEIGHT_LANGUAGE: float = 0.15
HEALTH_WEIGHT_FRAMEWORK: float = 0.15
HEALTH_WEIGHT_ARCHITECTURE: float = 0.15
HEALTH_WEIGHT_TESTING: float = 0.20
HEALTH_WEIGHT_SECURITY: float = 0.20
HEALTH_WEIGHT_DOCUMENTATION: float = 0.15
