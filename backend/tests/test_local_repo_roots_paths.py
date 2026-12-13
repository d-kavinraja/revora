"""LOCAL_REPO_ROOTS shorthand + multi-directory behaviour.

Covers the environment-registry validation (the Admin Portal save path),
the runtime root resolution in ``local_paths``, and serialization
compatibility with the established comma-separated storage format.
"""

from __future__ import annotations

import os

import pytest

from app.core import env_registry
from app.core.config import settings
from app.core.env_registry import EnvValueError
from app.repositories import local_paths

IS_WINDOWS = os.name == "nt"


def _spec():
    return env_registry.backend_specs()["LOCAL_REPO_ROOTS"]


def _var_entry(monkeypatch, tmp_path, name="REVORA_TEST_ROOT"):
    """A platform-correct env-var reference to a tmp subdirectory."""
    monkeypatch.setenv(name, str(tmp_path))
    if IS_WINDOWS:
        return f"%{name}%\\projects"
    return f"${name}/projects"


# ---------------------------------------------------------------------------
# Registry validation (what the Environment Manager accepts on save)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "value",
    [
        "~",
        "~/Projects",
        "~/.revora",
        "~\\Projects" if IS_WINDOWS else "~/Projects",
        "/srv/repos",
        "D:\\Projects" if IS_WINDOWS else "/mnt/d/Projects",
        "~/one,~/two",
        "~/one,/srv/two",
    ],
)
def test_shorthand_and_absolute_entries_are_accepted(value):
    assert env_registry.validate_value(_spec(), value) == value.strip()


def test_env_var_entry_is_accepted(monkeypatch, tmp_path):
    entry = _var_entry(monkeypatch, tmp_path)
    assert env_registry.validate_value(_spec(), entry) == entry


def test_relative_path_is_rejected():
    with pytest.raises(EnvValueError, match="not an absolute path"):
        env_registry.validate_value(_spec(), "projects/local")


def test_unresolved_environment_variable_is_rejected(monkeypatch):
    monkeypatch.delenv("REVORA_DEFINITELY_UNSET_VAR", raising=False)
    entry = "%REVORA_DEFINITELY_UNSET_VAR%\\projects" if IS_WINDOWS else "$REVORA_DEFINITELY_UNSET_VAR/projects"
    with pytest.raises(EnvValueError, match="not set"):
        env_registry.validate_value(_spec(), entry)


def test_duplicate_equivalent_directories_are_rejected(monkeypatch, tmp_path):
    entry = _var_entry(monkeypatch, tmp_path)
    with pytest.raises(EnvValueError, match="duplicates"):
        env_registry.validate_value(_spec(), f"{entry},{tmp_path / 'projects'}")


def test_exact_duplicate_is_rejected():
    with pytest.raises(EnvValueError, match="duplicates"):
        env_registry.validate_value(_spec(), "~/Projects,~/Projects")


def test_template_default_tilde_passes_validation():
    # backend/.env.example ships LOCAL_REPO_ROOTS=~ ; saving the template
    # default must not be rejected by our own validator.
    assert env_registry.validate_value(_spec(), "~") == "~"


def test_serialization_preserves_entries_as_typed():
    value = "~/Projects, /srv/repos"
    saved = env_registry.validate_value(_spec(), value)
    assert settings.local_repo_root_list.__doc__  # sanity: helper exists
    monkey = settings.LOCAL_REPO_ROOTS
    try:
        object.__setattr__(settings, "LOCAL_REPO_ROOTS", saved)
        assert settings.local_repo_root_list() == ["~/Projects", "/srv/repos"]
    finally:
        object.__setattr__(settings, "LOCAL_REPO_ROOTS", monkey)


# ---------------------------------------------------------------------------
# Runtime resolution (local_paths)
# ---------------------------------------------------------------------------


def _make_checkout(parent):
    repo = parent / "checkout"
    repo.mkdir(parents=True)
    (repo / "app.py").write_text("print(1)\n", encoding="utf-8")
    return repo


def _point_home(monkeypatch, home):
    if IS_WINDOWS:
        monkeypatch.setenv("USERPROFILE", str(home))
    else:
        monkeypatch.setenv("HOME", str(home))


def test_tilde_root_resolves_at_runtime(tmp_path, monkeypatch):
    home = tmp_path / "home"
    repo = _make_checkout(home / "Projects")
    _point_home(monkeypatch, home)
    monkeypatch.setattr(settings, "LOCAL_REPO_ROOTS", "~")

    resolved = local_paths.resolve_local_repository("~/Projects/checkout")
    assert resolved.path == repo.resolve()
    assert resolved.root == home.resolve()


def test_env_var_root_resolves_at_runtime(tmp_path, monkeypatch):
    repo = _make_checkout(tmp_path / "projects")
    entry = _var_entry(monkeypatch, tmp_path)
    resolved = local_paths.resolve_local_repository(
        str(repo), configured_roots=[entry]
    )
    assert resolved.path == repo.resolve()


def test_unresolved_var_root_fails_closed(tmp_path, monkeypatch):
    monkeypatch.delenv("REVORA_DEFINITELY_UNSET_VAR", raising=False)
    entry = "%REVORA_DEFINITELY_UNSET_VAR%\\projects" if IS_WINDOWS else "$REVORA_DEFINITELY_UNSET_VAR/projects"
    with pytest.raises(local_paths.LocalRepositoryError):
        local_paths.resolve_local_repository(
            str(tmp_path), configured_roots=[entry]
        )


def test_browse_lists_tilde_root(tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / "Projects").mkdir(parents=True)
    _point_home(monkeypatch, home)

    overview = local_paths.browse_local_directory(None, configured_roots=["~"])
    assert overview.current_path is None
    assert [entry.name for entry in overview.entries] == [home.resolve().name]


def test_multiple_roots_each_usable(tmp_path, monkeypatch):
    first = _make_checkout(tmp_path / "one")
    second = _make_checkout(tmp_path / "two")
    roots = [str(tmp_path / "one"), str(tmp_path / "two")]
    assert local_paths.resolve_local_repository(str(first), configured_roots=roots).path == first.resolve()
    assert local_paths.resolve_local_repository(str(second), configured_roots=roots).path == second.resolve()
