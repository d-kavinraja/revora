"""Tests for the operator CLI that handles the two jobs the portal must not:
rolling a file back and rotating an internal key."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import env_manager


@pytest.fixture()
def files(tmp_path, monkeypatch):
    backend = tmp_path / "backend" / ".env"
    frontend = tmp_path / "frontend" / ".env.local"
    backend.parent.mkdir()
    frontend.parent.mkdir()
    backend.write_text(
        "# Revora\nSECRET_KEY=old-secret\nJWT_SECRET_KEY=old-jwt\n"
        "ENCRYPTION_KEY=old-encryption\n\n# Providers\nOPENAI_API_KEY=\n",
        encoding="utf-8",
    )
    frontend.write_text("NEXT_PUBLIC_APP_NAME=Revora\n", encoding="utf-8")

    monkeypatch.setattr(
        env_manager, "TARGETS", {"backend": backend, "frontend": frontend}
    )
    backups = tmp_path / "backups"
    backups.mkdir()
    monkeypatch.setattr(env_manager, "backup_dir", lambda target: backups / target)
    return {"backend": backend, "frontend": frontend, "backups": backups}


def test_show_reports_presence_but_never_values(files, capsys):
    assert env_manager.main(["show", "--target", "backend"]) == 0
    out = capsys.readouterr().out
    assert "SECRET_KEY: set" in out
    assert "OPENAI_API_KEY" not in out
    assert "old-secret" not in out
    assert "old-jwt" not in out


def test_rotate_jwt_replaces_only_that_line_and_backs_up(files):
    before = files["backend"].read_text(encoding="utf-8")
    assert env_manager.main(["rotate-key", "--key", "JWT_SECRET_KEY", "--yes"]) == 0
    after = files["backend"].read_text(encoding="utf-8")
    assert "SECRET_KEY=old-secret" in after
    assert "JWT_SECRET_KEY=old-jwt" not in after
    assert "# Providers" in after
    backups = list((files["backups"] / "backend").glob("*.bak"))
    assert len(backups) == 1
    assert backups[0].read_text(encoding="utf-8") == before


def test_rotate_requires_confirmation(files):
    assert env_manager.main(["rotate-key", "--key", "SECRET_KEY"]) == 2
    assert "SECRET_KEY=old-secret" in files["backend"].read_text(encoding="utf-8")


def test_encryption_key_rotation_needs_explicit_loss_flag(files):
    assert env_manager.main(["rotate-key", "--key", "ENCRYPTION_KEY", "--yes"]) == 2
    text = files["backend"].read_text(encoding="utf-8")
    assert "ENCRYPTION_KEY=old-encryption" in text


def test_restore_needs_yes_then_restores_newest_backup(files):
    original = files["backend"].read_text(encoding="utf-8")
    assert env_manager.main(["rotate-key", "--key", "SECRET_KEY", "--yes"]) == 0
    rotated = files["backend"].read_text(encoding="utf-8")
    assert rotated != original

    assert env_manager.main(["restore", "--target", "backend"]) == 2
    assert files["backend"].read_text(encoding="utf-8") == rotated

    assert env_manager.main(["restore", "--target", "backend", "--yes"]) == 0
    assert files["backend"].read_text(encoding="utf-8") == original
    # The rolled-back state is itself backed up, so restore is reversible.
    assert len(list((files["backups"] / "backend").glob("*.bak"))) == 2


def test_restore_without_backups_changes_nothing(files):
    assert env_manager.main(["restore", "--target", "frontend", "--yes"]) == 2
    assert files["frontend"].read_text(encoding="utf-8") == "NEXT_PUBLIC_APP_NAME=Revora\n"


def test_backups_lists_files(files, capsys):
    env_manager.main(["rotate-key", "--key", "SECRET_KEY", "--yes"])
    capsys.readouterr()
    assert env_manager.main(["backups", "--target", "backend"]) == 0
    out = capsys.readouterr().out
    assert ".bak" in out


def test_check_reports_json_shape(files, capsys):
    assert env_manager.main(["check"]) == 0
    import json

    report = json.loads(capsys.readouterr().out)
    assert report["backend"]["exists"] is True
    assert report["backend"]["has_internal_keys"] is True
    assert report["frontend"]["exists"] is True


def test_doctor_delegates_to_the_bootstrap_repair_flow(monkeypatch):
    import bootstrap_env

    calls: list[list[str] | None] = []

    def fake_main(argv=None):
        calls.append(argv)
        return 2

    monkeypatch.setattr(bootstrap_env, "main", fake_main)
    assert env_manager.main(["doctor"]) == 2
    assert calls == [["--repair"]]
