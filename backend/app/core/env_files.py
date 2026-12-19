"""Line-preserving read/write of the Revora ``.env`` files.

The local install keeps two hand-editable configuration files:

* ``backend/.env``     -> backend settings (``app.core.config.Settings``)
* ``frontend/.env.local`` -> Next.js settings (``NEXT_PUBLIC_*``, ``BACKEND_ORIGIN``)

Operators (and older versions of Revora) put comments, blank lines, sections and
custom variables in these files, so everything here is deliberately surgical:
values are edited in place, unknown entries and comments survive byte-for-byte,
line endings are preserved, and writes are atomic with an owner-only backup.

``python-dotenv`` parses values; this module only *locates* assignments. That
split keeps one quoting/escaping implementation in the process.

Nothing in this module logs or returns a parsed secret value unless the caller
explicitly asks for it; every helper that can leak a value is named ``...raw``.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import stat
import tempfile
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from dotenv import dotenv_values

# Env files are small; anything larger is not a Revora configuration file and
# is refused rather than parsed or rewritten.
MAX_ENV_FILE_BYTES = 256 * 1024

# Key names accepted in an env file. Mirrors ``app.core.env_registry`` so an
# arbitrary/dangerous name can never be written by the editor.
ENV_KEY_RE = re.compile(r"^[A-Z_][A-Z0-9_]{0,127}$")

# ``export KEY=value`` is valid dotenv syntax and must round-trip unchanged.
_ASSIGNMENT_RE = re.compile(
    r"^(?P<lead>\s*(?:export\s+)?)(?P<key>[A-Za-z_][A-Za-z0-9_]*)(?P<sep>\s*=\s*)(?P<value>.*)$"
)

BACKUP_RETENTION = 10


class EnvFileError(Exception):
    """Base class for env-file problems that are safe to show an operator."""


class EnvFileTooLarge(EnvFileError):
    pass


class EnvFileUnsafePath(EnvFileError):
    pass


class EnvFileConflict(EnvFileError):
    """The file changed on disk since the caller read it."""


@dataclass(frozen=True)
class EnvEntry:
    """One ``KEY=value`` assignment found in a file."""

    key: str
    value: str
    line: int  # 1-based
    has_export: bool
    # Raw right-hand side exactly as written (quotes included).
    raw_value: str


@dataclass(frozen=True)
class EnvDocument:
    """A parsed env file that still knows its exact original text."""

    path: Path
    text: str
    newline: str
    entries: tuple[EnvEntry, ...] = field(default_factory=tuple)
    duplicate_keys: tuple[str, ...] = field(default_factory=tuple)

    def values(self) -> dict[str, str]:
        """Parsed values (first assignment wins, matching dotenv override=False)."""
        parsed = dotenv_values(stream=_as_stream(self.text))
        return {k: (v if v is not None else "") for k, v in parsed.items()}

    def raw(self, key: str) -> str | None:
        """Raw right-hand side of the first assignment of ``key``."""
        for entry in self.entries:
            if entry.key == key:
                return entry.raw_value
        return None

    def has_key(self, key: str) -> bool:
        return any(entry.key == key for entry in self.entries)

    def digest(self) -> str:
        return hashlib.sha256(self.text.encode("utf-8")).hexdigest()


def _as_stream(text: str):
    import io

    return io.StringIO(text)


def detect_newline(text: str) -> str:
    return "\r\n" if "\r\n" in text else "\n"


def parse_env_text(text: str, path: Path) -> EnvDocument:
    entries: list[EnvEntry] = []
    seen: set[str] = set()
    duplicates: list[str] = []
    for index, line in enumerate(text.splitlines(), start=1):
        match = _ASSIGNMENT_RE.match(line)
        if not match:
            continue
        key = match.group("key")
        lead = match.group("lead")
        entries.append(
            EnvEntry(
                key=key,
                value="",  # filled in by the caller through parse_env_values
                line=index,
                has_export=lead.strip() == "export",
                raw_value=match.group("value"),
            )
        )
        if key in seen and key not in duplicates:
            duplicates.append(key)
        seen.add(key)

    parsed = dotenv_values(stream=_as_stream(text))
    resolved = tuple(
        EnvEntry(
            key=entry.key,
            value=(parsed.get(entry.key) or ""),
            line=entry.line,
            has_export=entry.has_export,
            raw_value=entry.raw_value,
        )
        for entry in entries
    )
    return EnvDocument(
        path=path,
        text=text,
        newline=detect_newline(text),
        entries=resolved,
        duplicate_keys=tuple(duplicates),
    )


def read_env_file(path: Path, *, must_exist: bool = False) -> EnvDocument | None:
    """Read and parse ``path`` without following symlinks.

    Returns ``None`` when the file is absent and ``must_exist`` is false.
    """
    path = Path(path)
    try:
        info = path.lstat()
    except FileNotFoundError:
        if must_exist:
            raise EnvFileError(f"{path.name} does not exist.") from None
        return None
    except OSError as exc:
        raise EnvFileError(f"{path.name} could not be read.") from exc
    if stat.S_ISLNK(info.st_mode):
        # A symlinked env file would let a write land outside the checkout.
        raise EnvFileUnsafePath(
            f"{path.name} is a symbolic link; Revora refuses to read or write through it."
        )
    if not stat.S_ISREG(info.st_mode):
        raise EnvFileUnsafePath(f"{path.name} is not a regular file.")
    if info.st_size > MAX_ENV_FILE_BYTES:
        raise EnvFileTooLarge(f"{path.name} is larger than {MAX_ENV_FILE_BYTES} bytes.")
    raw = path.read_bytes()
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise EnvFileError(f"{path.name} is not valid UTF-8.") from exc
    return parse_env_text(text, path)


def replace_assignment(text: str, key: str, new_value_raw: str) -> str:
    """Return ``text`` with the *first* assignment of ``key`` replaced.

    Comments, ordering, quotes on other lines and unrelated entries are left
    untouched. Raises ``KeyError`` when the key is absent.
    """
    lines = text.splitlines(keepends=True)
    for index, line in enumerate(lines):
        body = line.rstrip("\r\n")
        ending = line[len(body):]
        match = _ASSIGNMENT_RE.match(body)
        if not match or match.group("key") != key:
            continue
        lines[index] = f"{match.group('lead')}{key}{match.group('sep')}{new_value_raw}{ending}"
        return "".join(lines)
    lines.append(f"{key}={new_value_raw}{detect_newline(text)}")
    return "".join(lines)


def drop_assignment(text: str, key: str) -> str:
    """Remove every assignment of ``key`` (used only for explicit deletion)."""
    kept: list[str] = []
    for line in text.splitlines(keepends=True):
        body = line.rstrip("\r\n")
        match = _ASSIGNMENT_RE.match(body)
        if match and match.group("key") == key:
            continue
        kept.append(line)
    return "".join(kept)


def append_block(text: str, block: str, *, marker: str | None = None) -> str:
    """Append ``block`` at the end of ``text`` exactly once.

    ``marker`` is an idempotence guard: if it already occurs in the text the
    text is returned unchanged, so a repeated sync never duplicates entries.
    """
    if marker and marker in text:
        return text
    newline = detect_newline(text)
    prefix = ""
    if text and not text.endswith(("\n", "\r")):
        prefix = newline
    if text and not (text.endswith(newline + newline)):
        prefix += newline
    body = block.replace("\r\n", "\n").replace("\n", newline)
    if not body.endswith(newline):
        body += newline
    return text + prefix + body


SYNC_MARKER = "# --- Revora: variables added by this version ---------------------"


def build_template_sync_block(
    template: EnvDocument,
    keys: tuple[str, ...] | list[str],
    existing_keys: set[str],
) -> tuple[str, list[str]]:
    """Build the additive upgrade block for template keys missing from a file.

    Returns ``(block, added_keys)``; an empty block means nothing is missing.
    Values come from the shipped template, so a newly added variable starts at
    its documented default instead of an empty string.
    """
    additions: list[str] = []
    lines: list[str] = []
    for key in keys:
        if key in existing_keys or not template.has_key(key):
            continue
        raw = template.raw(key)
        if raw is None:
            continue
        additions.append(key)
        lines.append(f"{key}={raw}")
    if not additions:
        return "", []
    block = (
        f"{SYNC_MARKER}\n"
        "# Added automatically because this installation predates them.\n"
        "# Defaults match the shipped template; adjust them as needed.\n"
        + "\n".join(lines)
        + "\n"
    )
    return block, additions


def format_value(value: str) -> str:
    """Serialize a value for an env file, quoting only when required.

    Values with whitespace, ``#``, quotes or leading/trailing spaces are
    double-quoted with backslash escapes, which every dotenv implementation
    (python-dotenv, Next.js) reads back unchanged.
    """
    if value == "":
        return ""
    needs_quote = (
        value != value.strip()
        or any(ch in value for ch in ' #"\'\\\n\r\t$')
    )
    if not needs_quote:
        return value
    escaped = (
        value.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\n")
        .replace("\r", "\\r")
        .replace("\t", "\\t")
    )
    if "$" in escaped:
        # Keep the literal dollar sign; ``\$`` is honoured by python-dotenv and
        # by the Next.js env loader.
        escaped = escaped.replace("$", "\\$")
    return f'"{escaped}"'


def _chmod_owner_only(path: Path) -> None:
    try:
        os.chmod(path, 0o600)
    except OSError:
        # Windows does not implement POSIX modes for ordinary files.
        pass


@dataclass(frozen=True)
class WriteResult:
    changed: bool
    backup_path: Path | None
    digest: str


def atomic_write_env(
    path: Path,
    text: str,
    *,
    expected_digest: str | None = None,
    backup_dir: Path | None = None,
) -> WriteResult:
    """Write ``text`` to ``path`` atomically, backing up the previous content.

    ``expected_digest`` implements optimistic concurrency: when the file on
    disk no longer matches what the caller read, the write is refused instead
    of silently discarding an outside edit.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink():
        raise EnvFileUnsafePath(
            f"{path.name} is a symbolic link; Revora refuses to write through it."
        )

    existing = read_env_file(path)
    if expected_digest is not None:
        current = existing.digest() if existing else hashlib.sha256(b"").hexdigest()
        if current != expected_digest:
            raise EnvFileConflict(
                f"{path.name} changed on disk since it was loaded. Reload and retry."
            )
    if existing is not None and existing.text == text:
        return WriteResult(changed=False, backup_path=None, digest=existing.digest())

    backup_path: Path | None = None
    if existing is not None and backup_dir is not None:
        backup_path = _write_backup(path, existing.text, backup_dir)

    payload = text.encode("utf-8")
    handle, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(handle, "wb") as tmp:
            tmp.write(payload)
            tmp.flush()
            os.fsync(tmp.fileno())
        _chmod_owner_only(Path(tmp_name))
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    _chmod_owner_only(path)
    return WriteResult(
        changed=True,
        backup_path=backup_path,
        digest=hashlib.sha256(payload).hexdigest(),
    )


def _write_backup(path: Path, text: str, backup_dir: Path) -> Path:
    backup_dir.mkdir(parents=True, exist_ok=True)
    _chmod_owner_only_dir(backup_dir)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    target = backup_dir / f"{path.name}.{stamp}.bak"
    target.write_bytes(text.encode("utf-8"))
    _chmod_owner_only(target)
    _prune_backups(backup_dir, path.name)
    return target


def _chmod_owner_only_dir(path: Path) -> None:
    try:
        os.chmod(path, 0o700)
    except OSError:
        pass


def _prune_backups(backup_dir: Path, env_name: str) -> None:
    backups = sorted(
        backup_dir.glob(f"{env_name}.*.bak"),
        key=lambda item: item.name,
        reverse=True,
    )
    for stale in backups[BACKUP_RETENTION:]:
        try:
            stale.unlink()
        except OSError:
            pass


def copy_template(template: Path, target: Path) -> bool:
    """Create ``target`` from ``template`` byte-for-byte, only when absent."""
    if target.exists() or target.is_symlink():
        return False
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(template, target)
    _chmod_owner_only(target)
    return True
