"""Launcher bootstrap: template creation, key generation and additive upgrades.

The scripts are exercised against a throwaway checkout so a developer's real
``backend/.env`` / ``frontend/.env.local`` are never written.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import bootstrap_env

BARE_TEMPLATE = """\
# Revora template
APP_NAME=Revora
SECRET_KEY=
JWT_SECRET_KEY=
ENCRYPTION_KEY=
DATABASE_URL=
LOG_LEVEL=info
"""


@pytest.fixture()
def checkout(tmp_path, monkeypatch):
    backend = tmp_path / "backend"
    frontend = tmp_path / "frontend"
    backend.mkdir()
    frontend.mkdir()
    (backend / ".env.example").write_text(BARE_TEMPLATE, encoding="utf-8")
    (frontend / ".env.example").write_text(
        "# Web\nNEXT_PUBLIC_APP_NAME=Revora\nBACKEND_ORIGIN=\n", encoding="utf-8"
    )
    monkeypatch.setattr(bootstrap_env, "BACKEND_DIR", backend)
    monkeypatch.setattr(bootstrap_env, "FRONTEND_DIR", frontend)
    monkeypatch.setattr(
        bootstrap_env, "BACKEND_TEMPLATE_KEYS", tuple(bootstrap_env.parse_env_text(BARE_TEMPLATE, Path("t")).values())
    )
    monkeypatch.setattr(
        bootstrap_env, "FRONTEND_TEMPLATE_KEYS", ("NEXT_PUBLIC_APP_NAME", "BACKEND_ORIGIN")
    )
    monkeypatch.setenv("REVORA_LOCAL_DATA_DIR", str(tmp_path / "data"))
    # The suite imports the app, which loads the developer's real backend/.env
    # into the process environment (a third-party import calls load_dotenv).
    # The launchers run this script standalone, where that never happens, so
    # clear the keys here or every fixture file would be shadowed by them.
    for name in (
        "SECRET_KEY",
        "JWT_SECRET_KEY",
        "ENCRYPTION_KEY",
        "DATABASE_URL",
    ):
        monkeypatch.delenv(name, raising=False)
    return {"backend": backend, "frontend": frontend}


def _keys(path: Path) -> list[str]:
    keys = []
    for line in path.read_text(encoding="utf-8").splitlines():
        body = line.strip()
        if not body or body.startswith("#") or "=" not in body:
            continue
        keys.append(body.split("=", 1)[0])
    return keys


def test_fresh_checkout_creates_both_files_without_duplicates(checkout):
    report = bootstrap_env.run(write=True)
    assert report["ok"] is True

    backend_env = checkout["backend"] / ".env"
    frontend_env = checkout["frontend"] / ".env.local"
    assert backend_env.exists() and frontend_env.exists()

    keys = _keys(backend_env)
    assert len(keys) == len(set(keys)), f"duplicate keys written: {keys}"
    values = bootstrap_env.read_env_file(backend_env).values()
    assert len(values["SECRET_KEY"]) >= 32
    assert len(values["JWT_SECRET_KEY"]) >= 32
    from cryptography.fernet import Fernet

    Fernet(values["ENCRYPTION_KEY"].encode("ascii"))  # raises if the key is invalid
    assert len(values["ENCRYPTION_KEY"]) == 44
    assert values["LOG_LEVEL"] == "info"
    assert "# Revora template" in backend_env.read_text(encoding="utf-8")
    assert report["backend"]["created"] is True
    assert sorted(report["backend"]["generated_keys"]) == [
        "ENCRYPTION_KEY",
        "JWT_SECRET_KEY",
        "SECRET_KEY",
    ]
    assert report["backend"]["added_keys"] == []


def _seed_encrypted_workspace(tmp_path, fernet_key: str) -> Path:
    """A local workspace whose database holds one Fernet-encrypted value."""
    import sqlite3

    from cryptography.fernet import Fernet

    workspace = tmp_path / "data"
    workspace.mkdir(parents=True, exist_ok=True)
    (workspace / "storage_state.json").write_text(
        '{"active_backend": "json"}', encoding="utf-8"
    )
    connection = sqlite3.connect(workspace / "revora.db")
    try:
        connection.execute(
            "create table api_keys (id text primary key, encrypted_key text)"
        )
        connection.execute(
            "insert into api_keys (id, encrypted_key) values (?, ?)",
            ("k1", Fernet(fernet_key.encode()).encrypt(b"sk-secret").decode()),
        )
        connection.commit()
    finally:
        connection.close()
    return workspace


def _missing_key_env(checkout):
    env = checkout["backend"] / ".env"
    env.write_text(
        "SECRET_KEY=keep-secret-value-0123456789abcdef0123456789\n"
        "JWT_SECRET_KEY=keep-jwt-secret-value-0123456789abcdef0123456789\n"
        "LOG_LEVEL=debug\nCUSTOM_VAR=keep-me\n",
        encoding="utf-8",
    )
    return env


def test_interactive_recovery_restores_verified_original_key(checkout, tmp_path, monkeypatch, capsys):
    from cryptography.fernet import Fernet

    original_key = Fernet.generate_key().decode()
    wrong_key = Fernet.generate_key().decode()
    _seed_encrypted_workspace(tmp_path, original_key)
    env = _missing_key_env(checkout)
    monkeypatch.delenv("ENCRYPTION_KEY", raising=False)

    answers = iter([])  # no plain-input prompts before the hidden value
    hidden = iter([wrong_key, original_key])
    seen_prompts = []

    def fake_getpass(prompt=""):
        seen_prompts.append(prompt)
        return next(hidden)

    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))
    monkeypatch.setattr(bootstrap_env.getpass, "getpass", fake_getpass)

    report = bootstrap_env.run(write=True, interactive=True)
    out = capsys.readouterr().out
    assert report["ok"] is True, report
    # Every hidden prompt names the variable it is asking for.
    assert seen_prompts == ["Enter ENCRYPTION_KEY (input hidden): "] * 2
    assert report["backend"]["restored_keys"] == ["ENCRYPTION_KEY"]
    assert "ENCRYPTION_KEY" not in report["backend"]["generated_keys"]
    values = bootstrap_env.read_env_file(env).values()
    assert values["ENCRYPTION_KEY"] == original_key
    assert values["CUSTOM_VAR"] == "keep-me"
    assert values["SECRET_KEY"].startswith("keep-secret")
    # The key itself is never printed.
    assert original_key not in out
    assert wrong_key not in out


def test_interactive_recovery_from_backup_env_file(checkout, tmp_path, monkeypatch):
    from cryptography.fernet import Fernet

    original_key = Fernet.generate_key().decode()
    _seed_encrypted_workspace(tmp_path, original_key)
    env = _missing_key_env(checkout)
    monkeypatch.delenv("ENCRYPTION_KEY", raising=False)
    backup = tmp_path / "old.env"
    backup.write_text(f"ENCRYPTION_KEY={original_key}\nOTHER=1\n", encoding="utf-8")

    hidden = iter(["backup"])
    answers = iter([str(backup)])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))
    monkeypatch.setattr(
        bootstrap_env.getpass, "getpass", lambda prompt="": next(hidden)
    )

    report = bootstrap_env.run(write=True, interactive=True)
    assert report["ok"] is True, report
    assert report["backend"]["restored_keys"] == ["ENCRYPTION_KEY"]
    values = bootstrap_env.read_env_file(env).values()
    assert values["ENCRYPTION_KEY"] == original_key
    assert "OTHER" not in values


def test_interactive_recovery_abort_never_generates_a_key(checkout, tmp_path, monkeypatch):
    from cryptography.fernet import Fernet

    _seed_encrypted_workspace(tmp_path, Fernet.generate_key().decode())
    env = _missing_key_env(checkout)
    monkeypatch.delenv("ENCRYPTION_KEY", raising=False)
    # Pressing Enter at the hidden prompt aborts safely.
    monkeypatch.setattr(bootstrap_env.getpass, "getpass", lambda prompt="": "")
    monkeypatch.setattr("builtins.input", lambda prompt="": "")

    report = bootstrap_env.run(write=True, interactive=True)
    assert report["ok"] is False
    assert "ENCRYPTION_KEY" not in report["backend"]["generated_keys"]
    values = bootstrap_env.read_env_file(env).values()
    assert not values.get("ENCRYPTION_KEY")
    assert any(
        "permanently lost" in problem for problem in report["backend"]["problems"]
    )


def test_noninteractive_bootstrap_still_refuses_to_generate(checkout, tmp_path, monkeypatch):
    from cryptography.fernet import Fernet

    _seed_encrypted_workspace(tmp_path, Fernet.generate_key().decode())
    env = _missing_key_env(checkout)
    monkeypatch.delenv("ENCRYPTION_KEY", raising=False)

    report = bootstrap_env.run(write=True, interactive=False)
    assert report["ok"] is False
    assert "ENCRYPTION_KEY" not in report["backend"]["generated_keys"]
    assert not bootstrap_env.read_env_file(env).values().get("ENCRYPTION_KEY")


def test_fresh_workspace_generates_keys_without_prompting(checkout, tmp_path, monkeypatch):
    monkeypatch.delenv("ENCRYPTION_KEY", raising=False)
    # No workspace data: the guard must not trigger at all.
    report = bootstrap_env.run(write=True, interactive=True)
    assert report["ok"] is True, report
    assert "ENCRYPTION_KEY" in report["backend"]["generated_keys"]


def test_existing_workspace_blocks_silent_encryption_key_rotation(checkout, tmp_path, monkeypatch):
    # An existing local install (state or database present) must never get a
    # freshly generated key: old ciphertext would become unreadable. The
    # process environment can legitimately supply the key, so remove it here.
    monkeypatch.delenv("ENCRYPTION_KEY", raising=False)
    # An existing local install (state or database present) must never get a
    # freshly generated key: old ciphertext would become unreadable.
    workspace = tmp_path / "data"
    workspace.mkdir()
    (workspace / "storage_state.json").write_text('{"active_backend": "json"}', encoding="utf-8")
    (checkout["backend"] / ".env").write_text(
        "SECRET_KEY=keep\nJWT_SECRET_KEY=keep-jwt\n", encoding="utf-8"
    )

    report = bootstrap_env.run(write=True)
    assert report["ok"] is False
    assert "ENCRYPTION_KEY" not in report["backend"]["generated_keys"]
    assert any("already has local Revora data" in problem for problem in report["backend"]["problems"])
    values = bootstrap_env.read_env_file(checkout["backend"] / ".env").values()
    assert not values.get("ENCRYPTION_KEY")


def test_second_run_is_idempotent_and_keeps_values(checkout):
    bootstrap_env.run(write=True)
    first = (checkout["backend"] / ".env").read_text(encoding="utf-8")
    first_values = bootstrap_env.read_env_file(checkout["backend"] / ".env").values()

    report = bootstrap_env.run(write=True)
    assert (checkout["backend"] / ".env").read_text(encoding="utf-8") == first
    assert report["backend"]["changed"] is False
    assert report["backend"]["generated_keys"] == []
    assert bootstrap_env.read_env_file(checkout["backend"] / ".env").values() == first_values


def test_existing_values_and_custom_variables_survive(checkout):
    from cryptography.fernet import Fernet

    fernet = Fernet.generate_key().decode()
    env = checkout["backend"] / ".env"
    env.write_text(
        "# mine\nSECRET_KEY=my-own-secret\n"
        "JWT_SECRET_KEY=my-own-jwt-secret-value-0123456789abcdef\n"
        f"ENCRYPTION_KEY={fernet}\n"
        "LOG_LEVEL=debug\nCUSTOM_VAR=keep-me\n",
        encoding="utf-8",
    )
    report = bootstrap_env.run(write=True)
    text = env.read_text(encoding="utf-8")
    values = bootstrap_env.read_env_file(env).values()
    assert values["SECRET_KEY"] == "my-own-secret"
    assert values["JWT_SECRET_KEY"] == "my-own-jwt-secret-value-0123456789abcdef"
    assert values["ENCRYPTION_KEY"] == fernet
    assert values["LOG_LEVEL"] == "debug"
    assert values["CUSTOM_VAR"] == "keep-me"
    assert "# mine" in text
    # APP_NAME/DATABASE_URL were absent; they are appended with template defaults.
    assert report["backend"]["added_keys"] == ["APP_NAME", "DATABASE_URL"]
    assert values["APP_NAME"] == "Revora"
    assert values["DATABASE_URL"] == ""


def test_blank_keys_on_a_configured_install_are_not_generated_silently(checkout):
    env = checkout["backend"] / ".env"
    env.write_text(
        "SECRET_KEY=\nJWT_SECRET_KEY=keep-this\nENCRYPTION_KEY=\n", encoding="utf-8"
    )
    report = bootstrap_env.run(write=True, interactive=False)
    # A configured JWT_SECRET_KEY is evidence of a previous install, so blank
    # SECRET_KEY/ENCRYPTION_KEY are recovery decisions, not a first run.
    assert report["ok"] is False
    assert report["install"] == "existing"
    assert sorted(report["recovery_required"]) == ["ENCRYPTION_KEY", "SECRET_KEY"]
    assert report["backend"]["generated_keys"] == []
    values = bootstrap_env.read_env_file(env).values()
    assert values["JWT_SECRET_KEY"] == "keep-this"
    assert not values.get("SECRET_KEY")
    assert not values.get("ENCRYPTION_KEY")


def test_check_mode_writes_nothing(checkout):
    report = bootstrap_env.run(write=False)
    assert report["ok"] is True
    assert not (checkout["backend"] / ".env").exists()
    assert not (checkout["frontend"] / ".env.local").exists()
    assert report["backend"]["generated_keys"]


def test_invalid_existing_encryption_key_is_reported_not_rotated(checkout):
    env = checkout["backend"] / ".env"
    env.write_text(
        "SECRET_KEY=x\nJWT_SECRET_KEY=y\nENCRYPTION_KEY=not-a-fernet-key\n",
        encoding="utf-8",
    )
    report = bootstrap_env.run(write=True)
    assert report["ok"] is False
    assert report["backend"]["problems"]
    assert bootstrap_env.read_env_file(env).values()["ENCRYPTION_KEY"] == "not-a-fernet-key"


def _valid_env_without(*missing: str) -> str:
    """A complete backend/.env minus the named keys."""
    from cryptography.fernet import Fernet

    values = {
        "SECRET_KEY": "ambient-secret-value-0123456789abcdef0123456789",
        "JWT_SECRET_KEY": "ambient-jwt-value-0123456789abcdef0123456789",
        "ENCRYPTION_KEY": Fernet.generate_key().decode(),
        "LOG_LEVEL": "info",
    }
    for key in missing:
        values.pop(key, None)
    return "".join(f"{key}={value}\n" for key, value in values.items())


def _backups(checkout) -> list[Path]:
    root = checkout["backend"].parent / "data" / "backups"
    return sorted(root.rglob("*.bak")) if root.is_dir() else []


def test_existing_install_missing_jwt_blocks_without_a_terminal(checkout):
    env = checkout["backend"] / ".env"
    original = _valid_env_without("JWT_SECRET_KEY")
    env.write_text(original, encoding="utf-8")

    report = bootstrap_env.run(write=True, interactive=False)

    assert report["ok"] is False
    assert report["install"] == "existing"
    assert report["blocked"] is True
    assert report["recovery_required"] == ["JWT_SECRET_KEY"]
    assert any("sign out every user session" in p for p in report["backend"]["problems"])
    assert env.read_text(encoding="utf-8") == original
    assert _backups(checkout) == []


def test_existing_install_missing_secret_key_is_reserved_and_blocks(checkout):
    env = checkout["backend"] / ".env"
    original = _valid_env_without("SECRET_KEY")
    env.write_text(original, encoding="utf-8")

    report = bootstrap_env.run(write=True, interactive=False)

    assert report["ok"] is False
    assert report["recovery_required"] == ["SECRET_KEY"]
    assert any("reserved" in p for p in report["backend"]["problems"])
    assert env.read_text(encoding="utf-8") == original


def test_interactive_jwt_restore_accepts_hidden_input(checkout, monkeypatch, capsys):
    env = checkout["backend"] / ".env"
    env.write_text(_valid_env_without("JWT_SECRET_KEY"), encoding="utf-8")
    restored = "restored-jwt-value-0123456789abcdef0123456789"
    seen_prompts = []

    def fake_getpass(prompt=""):
        seen_prompts.append(prompt)
        return restored

    monkeypatch.setattr(bootstrap_env.getpass, "getpass", fake_getpass)
    monkeypatch.setattr("builtins.input", lambda prompt="": "")

    report = bootstrap_env.run(write=True, interactive=True)
    out = capsys.readouterr().out

    assert report["ok"] is True, report
    assert report["backend"]["restored_keys"] == ["JWT_SECRET_KEY"]
    # The prompt identifies the variable; the value is never echoed.
    assert seen_prompts == ["Enter JWT_SECRET_KEY (input hidden): "]
    assert restored not in out


def test_interactive_jwt_replacement_requires_explicit_yes(checkout, monkeypatch):
    env = checkout["backend"] / ".env"
    original = _valid_env_without("JWT_SECRET_KEY")
    env.write_text(original, encoding="utf-8")
    answers = iter(["no"])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))
    monkeypatch.setattr(bootstrap_env.getpass, "getpass", lambda prompt="": "generate")

    report = bootstrap_env.run(write=True, interactive=True)

    assert report["ok"] is False
    assert report["backend"]["generated_keys"] == []
    assert env.read_text(encoding="utf-8") == original
    assert _backups(checkout) == []


def test_interactive_jwt_replacement_with_yes_generates_a_new_key(checkout, monkeypatch):
    env = checkout["backend"] / ".env"
    env.write_text(_valid_env_without("JWT_SECRET_KEY"), encoding="utf-8")
    answers = iter(["yes"])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))
    monkeypatch.setattr(bootstrap_env.getpass, "getpass", lambda prompt="": "generate")

    report = bootstrap_env.run(write=True, interactive=True)

    assert report["ok"] is True, report
    assert report["backend"]["confirmed_keys"] == ["JWT_SECRET_KEY"]
    generated = bootstrap_env.read_env_file(env).values()["JWT_SECRET_KEY"]
    assert len(generated.encode("utf-8")) >= 32


def test_partial_recovery_never_writes_before_every_decision(checkout, tmp_path, monkeypatch):
    from cryptography.fernet import Fernet

    _seed_encrypted_workspace(tmp_path, Fernet.generate_key().decode())
    env = checkout["backend"] / ".env"
    original = _valid_env_without("JWT_SECRET_KEY", "ENCRYPTION_KEY")
    env.write_text(original, encoding="utf-8")
    answers = iter([])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))
    hidden = iter(
        ["recovered-jwt-value-0123456789abcdef0123456789", ""]  # JWT, then Enter=abort
    )
    monkeypatch.setattr(
        bootstrap_env.getpass, "getpass", lambda prompt="": next(hidden)
    )

    report = bootstrap_env.run(write=True, interactive=True)

    # JWT was resolved, ENCRYPTION_KEY was aborted: the whole run stays a
    # no-op on disk rather than persisting the partial decision.
    assert report["ok"] is False
    assert report["blocked"] is True
    assert env.read_text(encoding="utf-8") == original
    assert _backups(checkout) == []
    assert "JWT_SECRET_KEY" not in bootstrap_env.read_env_file(env).values()


def test_postgres_only_install_counts_as_existing(checkout):
    env = checkout["backend"] / ".env"
    original = (
        "DATABASE_URL=postgresql://alice:secret@db.internal:5432/revora\n"
        + _valid_env_without("SECRET_KEY", "JWT_SECRET_KEY", "ENCRYPTION_KEY")
    )
    env.write_text(original, encoding="utf-8")

    report = bootstrap_env.run(write=True, interactive=False)

    assert report["install"] == "existing"
    assert "database-url" in report["backend"]["evidence"]
    assert sorted(report["recovery_required"]) == [
        "ENCRYPTION_KEY",
        "JWT_SECRET_KEY",
        "SECRET_KEY",
    ]
    assert env.read_text(encoding="utf-8") == original
    # No empty workspace was created just to report the problem.
    assert not (checkout["backend"].parent / "data").exists()


def test_report_carries_structured_fields_for_the_launchers(checkout):
    report = bootstrap_env.run(write=False)
    backend = report["backend"]
    for key in (
        "install",
        "evidence",
        "recovery_required",
        "verification",
        "blocked",
        "problems",
    ):
        assert key in backend
    assert report["mode"] == "check"
    assert backend["install"] == "fresh"
    assert backend["blocked"] is False


def test_unexpected_failure_is_reported_without_field_values(checkout, monkeypatch, capsys):
    """A crash must never echo configuration values (the old placeholder
    default reached the terminal through an unsanitized exception message)."""

    def boom(**_kwargs):
        raise RuntimeError(
            "unexpected error near SECRET_KEY=supersecret_change_me_in_production_12345"
        )

    monkeypatch.setattr(bootstrap_env, "run", boom)
    code = bootstrap_env.main([])
    captured = capsys.readouterr()
    combined = captured.out + captured.err
    assert code == 2
    assert "supersecret_change_me_in_production_12345" not in combined
    # The operator still gets an actionable, sanitized message.
    assert "RuntimeError" in combined
    assert "bootstrap_env.py --repair" in combined


def test_each_recovery_prompt_names_the_variable(checkout, monkeypatch, capsys):
    """Every missing key is asked for individually, by name, with hidden input."""
    env = checkout["backend"] / ".env"
    env.write_text(
        # JWT_SECRET_KEY present = configured-keys evidence of an existing
        # install, so the other two become recovery decisions.
        _valid_env_without("SECRET_KEY", "ENCRYPTION_KEY"),
        encoding="utf-8",
    )
    seen_prompts = []

    def fake_getpass(prompt=""):
        seen_prompts.append(prompt)
        return ""  # Enter on the first prompt aborts safely

    monkeypatch.setattr(bootstrap_env.getpass, "getpass", fake_getpass)

    report = bootstrap_env.run(write=True, interactive=True)
    out = capsys.readouterr().out

    # Keys are asked one at a time, in order, each prompt naming the variable.
    assert seen_prompts == ["Enter SECRET_KEY (input hidden): "]
    assert "SECRET_KEY is missing from backend/.env." in out
    assert "Purpose:" in out
    assert "Pressing Enter aborts" in out
    # Abort changed nothing on disk and created no backup.
    assert report["ok"] is False
    # Enter aborted the whole recovery: the un-asked ENCRYPTION_KEY was never
    # reached, and JWT_SECRET_KEY is present (the existing-install evidence).
    assert report["recovery_required"] == ["SECRET_KEY"]
    assert _backups(checkout) == []


def test_partial_recovery_never_writes_configuration(checkout, tmp_path, monkeypatch):
    """Two-phase guarantee: resolved keys stay unwritten until every decision
    succeeds, and an aborted later key leaves no backup behind."""
    from cryptography.fernet import Fernet

    _seed_encrypted_workspace(tmp_path, Fernet.generate_key().decode())
    env = checkout["backend"] / ".env"
    original = _valid_env_without("SECRET_KEY", "JWT_SECRET_KEY")
    env.write_text(original, encoding="utf-8")
    hidden = iter(
        [
            "resolved-secret-value-0123456789abcdef0123456789",  # SECRET_KEY: restore
            "",  # JWT_SECRET_KEY: Enter aborts
        ]
    )
    monkeypatch.setattr(
        bootstrap_env.getpass, "getpass", lambda prompt="": next(hidden)
    )
    monkeypatch.setattr("builtins.input", lambda prompt="": "")

    report = bootstrap_env.run(write=True, interactive=True)

    assert report["ok"] is False
    assert report["blocked"] is True
    assert env.read_text(encoding="utf-8") == original
    assert _backups(checkout) == []
    values = bootstrap_env.read_env_file(env).values()
    assert not values.get("SECRET_KEY")
    assert not values.get("JWT_SECRET_KEY")


def test_json_report_never_contains_key_values(checkout):
    """The machine-readable report (what launchers parse) carries names only."""
    import json as _json

    secret = "ambush-secret-value-0123456789abcdef0123456789"
    jwt = "ambush-jwt-value-0123456789abcdef0123456789"
    env = checkout["backend"] / ".env"
    env.write_text(
        f"SECRET_KEY={secret}\nJWT_SECRET_KEY={jwt}\nLOG_LEVEL=info\n",
        encoding="utf-8",
    )

    report = bootstrap_env.run(write=True)
    dumped = _json.dumps(report)
    assert secret not in dumped
    assert jwt not in dumped






