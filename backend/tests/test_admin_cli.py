"""Administrator CLI: list/create/reset/delete/recovery-token against a
throwaway SQLite database in a subprocess, so the developer's real workspace
and databases are never touched.

The CLI is exercised exactly as an operator runs it: ``python
scripts/admin_cli.py ...`` with ``DATABASE_URL`` pointing at a temporary
SQLite file and dummy (valid) internal keys.
"""

from __future__ import annotations

import os
import re
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest
from cryptography.fernet import Fernet

BACKEND_DIR = Path(__file__).resolve().parents[1]
CLI = BACKEND_DIR / "scripts" / "admin_cli.py"
FERNET_KEY = Fernet.generate_key().decode()
PASSWORD = "correct-horse-battery-staple"
NEW_PASSWORD = "brand-new-password-for-tests"


@pytest.fixture()
def cli_env(tmp_path):
    env = dict(os.environ)
    for key in ("DATABASE_URL", "REVORA_STORAGE_URL", "ADMIN_BOOTSTRAP_PASSWORD_HASH"):
        env.pop(key, None)
    # No DATABASE_URL: true local-first mode, where the application creates
    # the embedded schema itself — exactly like a local Revora install.
    env.update(
        {
            # Explicitly empty, not merely absent: Settings also loads the
            # developer's backend/.env, where a real DATABASE_URL would point
            # these CLI tests at a production database.
            "DATABASE_URL": "",
            "REVORA_LOCAL_DATA_DIR": str(tmp_path / "workspace"),
            "SECRET_KEY": "cli-test-secret-key-0123456789abcdef0123",
            "JWT_SECRET_KEY": "cli-test-jwt-secret-key-0123456789abcdef0123",
            "ENCRYPTION_KEY": FERNET_KEY,
            "APP_ENV": "development",
        }
    )
    return tmp_path, env


def run_cli(env, args, *, inputs="", extra_env=None, timeout=240):
    run_env = dict(env)
    run_env.pop("ADMIN_BOOTSTRAP_USERNAME", None)
    run_env.pop("ADMIN_BOOTSTRAP_PASSWORD", None)
    run_env.pop("ADMIN_NEW_PASSWORD", None)
    if extra_env:
        run_env.update(extra_env)
    return subprocess.run(
        [sys.executable, str(CLI), *args],
        cwd=BACKEND_DIR,
        env=run_env,
        input=inputs,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def create_admin(env, username="owner", password=PASSWORD):
    result = run_cli(
        env,
        ["create", username],
        extra_env={
            "ADMIN_BOOTSTRAP_USERNAME": username,
            "ADMIN_BOOTSTRAP_PASSWORD": password,
        },
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return result


def db_rows(tmp_path, sql, params=()):
    connection = sqlite3.connect(tmp_path / "workspace" / "revora.db")
    try:
        return connection.execute(sql, params).fetchall()
    finally:
        connection.close()


def test_list_on_empty_database_says_setup_is_required(cli_env):
    tmp_path, env = cli_env
    result = run_cli(env, ["list"])
    assert result.returncode == 0, result.stdout + result.stderr
    out = result.stdout + result.stderr
    assert "Local SQLite workspace" in out
    assert "No administrator accounts exist" in out
    assert "/setup" in out


def test_create_then_list_shows_status_without_secrets(cli_env):
    tmp_path, env = cli_env
    created = create_admin(env)
    assert created.returncode == 0
    assert PASSWORD not in created.stdout + created.stderr

    listed = run_cli(env, ["list"])
    assert listed.returncode == 0, listed.stdout + listed.stderr
    out = listed.stdout + listed.stderr
    assert "Username: owner" in out
    assert "Status: Active" in out
    assert "Created:" in out
    assert PASSWORD not in out
    assert "$2" not in out  # no bcrypt hash material

    markers = db_rows(
        tmp_path, "select value from platform_settings where key = 'setup.admin_bootstrap'"
    )
    assert markers and "owner" in markers[0][0]


def test_create_validates_username_and_password_rules(cli_env):
    _tmp_path, env = cli_env
    result = run_cli(
        env,
        ["create", "owner"],
        extra_env={"ADMIN_BOOTSTRAP_PASSWORD": "short"},
    )
    assert result.returncode != 0
    assert "at least 12" in result.stdout + result.stderr


def test_second_admin_needs_explicit_yes_and_duplicate_is_refused(cli_env):
    _tmp_path, env = cli_env
    create_admin(env)

    refused = run_cli(
        env,
        ["create", "second"],
        inputs="no\n",
        extra_env={
            "ADMIN_BOOTSTRAP_USERNAME": "second",
            "ADMIN_BOOTSTRAP_PASSWORD": PASSWORD,
        },
    )
    assert refused.returncode != 0
    listed = run_cli(env, ["list"])
    assert (listed.stdout + listed.stderr).count("Username:") == 1

    duplicate = run_cli(
        env,
        ["create", "owner"],
        inputs="yes\n",
        extra_env={
            "ADMIN_BOOTSTRAP_USERNAME": "owner",
            "ADMIN_BOOTSTRAP_PASSWORD": PASSWORD,
        },
    )
    assert duplicate.returncode != 0
    assert "already exists" in duplicate.stdout + duplicate.stderr


def test_reset_password_changes_only_that_hash(cli_env):
    tmp_path, env = cli_env
    create_admin(env)
    result = run_cli(
        env,
        ["reset-password", "owner"],
        extra_env={"ADMIN_NEW_PASSWORD": NEW_PASSWORD},
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert NEW_PASSWORD not in result.stdout + result.stderr

    from app.core.auth import verify_password

    rows = db_rows(tmp_path, "select password_hash from admin_users where username = 'owner'")
    assert verify_password(NEW_PASSWORD, rows[0][0])
    assert not verify_password(PASSWORD, rows[0][0])


def test_delete_last_admin_clears_marker_and_sessions(cli_env):
    tmp_path, env = cli_env
    create_admin(env)
    admin_id = db_rows(tmp_path, "select id from admin_users where username = 'owner'")[0][0]
    connection = sqlite3.connect(tmp_path / "workspace" / "revora.db")
    try:
        connection.execute(
            "insert into admin_sessions (admin_id, token_hash, expires_at, id, created_at, updated_at)"
            " values (?, ?, datetime('now', '+1 day'), ?, datetime('now'), datetime('now'))",
            (admin_id, "x" * 64, "11111111-1111-1111-1111-111111111111"),
        )
        connection.commit()
    finally:
        connection.close()

    result = run_cli(env, ["delete", "owner"], inputs="owner\nDELETE\n")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "deleted" in result.stdout + result.stderr

    assert db_rows(tmp_path, "select * from admin_users") == []
    assert db_rows(tmp_path, "select * from admin_sessions") == []
    assert (
        db_rows(
            tmp_path,
            "select * from platform_settings where key = 'setup.admin_bootstrap'",
        )
        == []
    )
    listed = run_cli(env, ["list"])
    assert "No administrator accounts exist" in listed.stdout + listed.stderr


def test_delete_aborts_on_wrong_confirmation(cli_env):
    _tmp_path, env = cli_env
    create_admin(env)
    result = run_cli(env, ["delete", "owner"], inputs="someone-else\nDELETE\n")
    assert result.returncode != 0
    listed = run_cli(env, ["list"])
    assert "Username: owner" in listed.stdout + listed.stderr


def test_recovery_token_printed_once_hash_stored(cli_env):
    tmp_path, env = cli_env
    create_admin(env)
    result = run_cli(env, ["recovery-token", "owner"])
    assert result.returncode == 0, result.stdout + result.stderr
    out = result.stdout + result.stderr
    match = re.search(r"Recovery code for 'owner' \(shown once\): (\S+)", out)
    assert match, out
    raw_token = match.group(1)

    rows = db_rows(
        tmp_path, "select value from platform_settings where key = 'admin.recovery'"
    )
    assert rows
    assert raw_token not in rows[0][0]
    assert len(re.findall(r"[0-9a-f]{64}", rows[0][0])) >= 1


def test_postgres_target_requires_database_name_confirmation(cli_env):
    _tmp_path, env = cli_env
    pg_env = {
        **env,
        "DATABASE_URL": "postgresql+asyncpg://user:pass@127.0.0.1:9/nope_db",
    }
    wrong = run_cli(
        pg_env,
        ["create", "owner"],
        inputs="wrongname\n",
        extra_env={
            "ADMIN_BOOTSTRAP_USERNAME": "owner",
            "ADMIN_BOOTSTRAP_PASSWORD": PASSWORD,
        },
    )
    combined = wrong.stdout + wrong.stderr
    assert wrong.returncode != 0
    assert "database confirmation did not match" in combined
    assert PASSWORD not in combined
    # The safe identity is shown without credentials.
    assert "127.0.0.1:9/nope_db" in combined
    assert "pass@" not in combined
