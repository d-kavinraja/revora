import logging
import os
import re
from pathlib import PurePosixPath

from app.core.constants import filter_skip_dirs, is_vendored_path
from app.retrieval.models import RetrievalConfig, RetrievalResult, RetrievedContext
from app.retrieval.retrievers.base_retriever import BaseRetriever
from app.retrieval.retrievers.file_reader import rank_key, read_repo_file, safe_relative

logger = logging.getLogger(__name__)

#: Path segments that mean security. Matching is per *segment* and per stem, so
#: ``app/models/audit.py`` still matches ``audit`` while ``authors.py`` no
#: longer matches ``auth`` - the substring scan it replaces did both.
SECURITY_PATTERNS = [
    "auth",
    "authentication",
    "authorization",
    "login",
    "password",
    "token",
    "jwt",
    "oauth",
    "permission",
    "role",
    "rbac",
    "acl",
    "session",
    "cors",
    "csrf",
    "xss",
    "injection",
    "sanitize",
    "encrypt",
    "decrypt",
    "hash",
    "secret",
    "credential",
    "ssl",
    "tls",
    "https",
    "certificate",
    "rate_limit",
    "throttle",
    "firewall",
    "audit",
    "validator",
    "middleware",
    "guard",
    "security",
]

#: Segments that describe plumbing, not risk. A file under one of these is
#: reported only when the rest of its path is genuinely security-bearing.
_GENERIC_SEGMENTS: frozenset[str] = frozenset(
    {"tests", "test", "docs", "doc", "migrations", "fixtures", "examples"}
)

#: Score for an exact security-stem match versus a security *directory*.
_STEM_SCORE = 0.65
_DIRECTORY_SCORE = 0.45


#: Patterns short enough to appear inside unrelated words. These must match a
#: whole path segment or a whole name token, so ``authors.py`` is not ``auth``
#: while ``auth.py``, ``auth/jwt.py`` and ``admin_acl.py`` still are.
_SHORT_PATTERN_MAX = 5


def _tokens(stem: str) -> set[str]:
    """Name tokens of a file stem, split on separators and camel-case."""
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", stem)
    return {token for token in re.split(r"[^a-z0-9]+", spaced.lower()) if token}


def _matches(pattern: str, stem: str, segment: str) -> bool:
    """Whether one security pattern names this file or directory."""
    tokens = _tokens(stem)
    if len(pattern) <= _SHORT_PATTERN_MAX:
        return pattern == stem or pattern in tokens or pattern == segment
    return pattern in stem


def security_path_rank(path: str) -> int:
    """0 when the path names a security concept, 1 otherwise.

    Segment-level, deterministic, and independent of file order, so a file is
    classified the same way whichever retriever or capability asks. Both files
    this repository considers security-bearing and files that merely contain the
    letters are decided here.
    """
    posix = PurePosixPath(safe_relative(path))
    parts = [part.lower() for part in posix.parts]
    if not parts:
        return 1
    stem = posix.stem.lower()
    if any(_matches(pattern, stem, "") for pattern in SECURITY_PATTERNS):
        return 0
    for segment in parts[:-1]:
        if segment in _GENERIC_SEGMENTS:
            continue
        if any(_matches(pattern, segment, segment) for pattern in SECURITY_PATTERNS):
            return 0
    return 1


class SecurityRetriever(BaseRetriever):
    """Files whose path says they carry authentication, secrets or hardening.

    This is a *path* signal, never a finding: nothing here reads a line of
    code looking for a vulnerability, and the metadata says so.
    """

    @property
    def name(self) -> str:
        return "security_retriever"

    async def retrieve(
        self,
        config: RetrievalConfig,
        result: RetrievalResult,
    ) -> list[RetrievedContext]:
        repo_path = getattr(result, "_repo_path", ".")
        changed_files = [
            safe_relative(str(path))
            for path in (getattr(result, "_changed_file_paths", []) or [])
        ]
        seed_set = set(changed_files)

        changed_are_security = any(security_path_rank(cf) == 0 for cf in changed_files)
        if not changed_are_security and not config.enable_security_context:
            return []

        candidates = {
            safe_relative(path, repo_path)
            for path in (getattr(result, "_all_files", []) or self._find_files(repo_path))
        }

        scored: list[tuple[int, str]] = []
        for rel in candidates:
            if not rel or rel in seed_set:
                continue
            rank = security_path_rank(rel)
            if rank != 0:
                continue
            scored.append((rank, rel))
        scored.sort(key=lambda item: rank_key(item[1], 0))

        limit = max(0, int(config.max_related_files))
        contexts: list[RetrievedContext] = []
        for _, rel in scored[:limit]:
            content = read_repo_file(repo_path, rel, max_lines=200)
            if not content:
                continue
            score = (
                _STEM_SCORE
                if any(p in PurePosixPath(rel).stem.lower() for p in SECURITY_PATTERNS)
                else _DIRECTORY_SCORE
            )
            contexts.append(
                RetrievedContext(
                    file_path=rel,
                    content=content,
                    relevance_score=score,
                    source="security",
                    metadata={
                        "security_file": True,
                        "signal": "path",
                        "vendored": is_vendored_path(rel),
                    },
                )
            )
        return contexts

    def _find_files(self, repo_path: str) -> list[str]:
        """Every candidate file under ``repo_path``, minus excluded trees.

        Directory exclusion is the shared policy
        (:func:`app.core.constants.filter_skip_dirs`), not a local set: the
        eight code-graph builders and the repository walker already use it, so
        a file this scanner reads is a file the index also knows about.
        Batch 2C.1 replaced a four-name local set that let
        ``.venv/**/site-packages``, ``vendor/`` and ``build/`` through - each
        of which then consumed a ``max_related_files`` slot ahead of first-party
        source.
        """
        files = []
        try:
            for root, dirs, names in os.walk(repo_path):
                dirs[:] = filter_skip_dirs(dirs)
                for name in names:
                    files.append(os.path.join(root, name))
        except OSError:
            pass
        return files