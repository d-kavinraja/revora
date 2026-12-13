"""Storage migration CLI: the terminal path used by the launchers.

Guarantees under test:

* the connection URL is read from stdin / a file / the environment, never argv;
* it never appears in anything printed (success or failure);
* exit codes distinguish "no URL" (2), "wrong scheme" (2) and
  "migration failed" (1) so the launcher can branch without parsing prose;
* a successful run ends with exactly one ``SUMMARY `` line the launchers parse.
"""

from __future__ import annotations

import io
import json
import sys

import pytest

from app.storage import cli, json_pg_migrate

pytestmark = pytest.mark.anyio

SECRET_URL = "postgresql://alice:s3cr3t-pass@db.internal:5432/revora"


def run_cli(argv, stdin_text="", monkeypatch=None, capsys=None, env_url=None):
    """Invoke the CLI in-process and return (exit_code, stdout, stderr)."""
    import io
    import sys

    stdin = io.StringIO(stdin_text)
    monkeypatch.setattr(sys, "stdin", stdin)
    if env_url is None:
        monkeypatch.delenv("REVORA_STORAGE_URL", raising=False)
    else:
        monkeypatch.setenv("REVORA_STORAGE_URL", env_url)
    code = cli.main(argv)
    captured = capsys.readouterr()
    return code, captured.out, captured.err


# ---------------------------------------------------------------------------
# Input handling
# ---------------------------------------------------------------------------
def test_no_url_supplied_exits_2(monkeypatch, capsys):
    code, out, err = run_cli(
        ["migrate-from-postgres", "--stdin"], "", monkeypatch, capsys
    )
    assert code == 2
    assert "no connection URL" in (out + err)


def test_non_postgres_scheme_is_rejected_before_connecting(monkeypatch, capsys):
    code, out, err = run_cli(
        ["migrate-from-postgres", "--stdin"],
        "mysql://u:p@host/db\n",
        monkeypatch,
        capsys,
    )
    assert code == 2
    assert "PostgreSQL" in (out + err)


def test_url_is_read_from_a_file(monkeypatch, capsys, tmp_path):
    path = tmp_path / "pg.url"
    path.write_text(SECRET_URL + "\n", encoding="utf-8")

    async def fake_import(url, *, resume=True, engine_factory=None, progress=None):
        assert url == SECRET_URL
        if progress:
            progress("users", 4)
        return json_pg_migrate.MigrationResult(
            direction="postgres->json", counts={"users": 4}
        )

    monkeypatch.setattr(json_pg_migrate, "import_from_postgres", fake_import)
    code, out, err = run_cli(
        ["migrate-from-postgres", "--url-file", str(path)], "", monkeypatch, capsys
    )
    assert code == 0
    assert "s3cr3t-pass" not in out + err
    assert "alice" not in out + err


def test_url_file_is_read_as_utf8_and_strips_a_bom(monkeypatch, capsys, tmp_path):
    path = tmp_path / "pg.url"
    path.write_bytes(b"\xef\xbb\xbf" + SECRET_URL.encode("utf-8") + b"\r\n")
    seen = {}

    async def fake_import(url, **_kwargs):
        seen["url"] = url
        return json_pg_migrate.MigrationResult(direction="postgres->json", counts={})

    monkeypatch.setattr(json_pg_migrate, "import_from_postgres", fake_import)
    code, _out, _err = run_cli(
        ["migrate-from-postgres", "--url-file", str(path)], "", monkeypatch, capsys
    )
    assert code == 0
    assert seen["url"] == SECRET_URL


def test_stdin_bom_is_decoded_not_mangled(monkeypatch, capsys):
    # The launcher pipes UTF-8. Decoding with the Windows ANSI code page would
    # turn a BOM into three characters before the normalizer could strip it.
    import io
    import sys

    seen = {}

    async def fake_import(url, **_kwargs):
        seen["url"] = url
        return json_pg_migrate.MigrationResult(direction="postgres->json", counts={})

    monkeypatch.setattr(json_pg_migrate, "import_from_postgres", fake_import)
    monkeypatch.delenv("REVORA_STORAGE_URL", raising=False)
    raw = io.BytesIO(b"\xef\xbb\xbf" + SECRET_URL.encode("utf-8") + b"\r\n")
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(raw, encoding="cp1252"))
    code = cli.main(["migrate-from-postgres", "--stdin"])
    assert code == 0
    assert seen["url"] == SECRET_URL


def test_stdin_wins_over_revora_storage_url(monkeypatch, capsys):
    seen = {}

    async def fake_import(url, **_kwargs):
        seen["url"] = url
        return json_pg_migrate.MigrationResult(direction="postgres->json", counts={})

    monkeypatch.setattr(json_pg_migrate, "import_from_postgres", fake_import)
    code, _out, _err = run_cli(
        ["migrate-from-postgres", "--stdin"],
        SECRET_URL + "\n",
        monkeypatch,
        capsys,
        env_url="postgresql://stale:stale@elsewhere/db",
    )
    assert code == 0
    assert seen["url"] == SECRET_URL


def test_storage_url_env_is_used_without_stdin(monkeypatch, capsys):
    seen = {}

    async def fake_import(url, **_kwargs):
        seen["url"] = url
        return json_pg_migrate.MigrationResult(direction="postgres->json", counts={})

    monkeypatch.setattr(json_pg_migrate, "import_from_postgres", fake_import)
    code, _out, _err = run_cli(
        ["migrate-from-postgres"], "", monkeypatch, capsys, env_url=SECRET_URL
    )
    assert code == 0
    assert seen["url"] == SECRET_URL


# ---------------------------------------------------------------------------
# Failure paths are sanitized
# ---------------------------------------------------------------------------
def test_connection_failure_is_sanitized(monkeypatch, capsys):
    async def boom(url, **_kwargs):
        raise OSError(
            f"could not connect to {url} (password=s3cr3t-pass) on the remote computer"
        )

    monkeypatch.setattr(json_pg_migrate, "import_from_postgres", boom)
    code, out, err = run_cli(
        ["migrate-from-postgres", "--stdin"], SECRET_URL + "\n", monkeypatch, capsys
    )
    combined = out + err
    assert code == 1
    assert "s3cr3t-pass" not in combined
    assert "alice" not in combined
    # The cause stays readable: short usernames must not be scrubbed out of words.
    assert "remote computer" in combined


def test_migration_error_is_reported_without_url(monkeypatch, capsys):
    async def boom(url, **_kwargs):
        raise json_pg_migrate.MigrationError(
            "That database does not look like a Revora database."
        )

    monkeypatch.setattr(json_pg_migrate, "import_from_postgres", boom)
    code, out, err = run_cli(
        ["migrate-from-postgres", "--stdin"], SECRET_URL + "\n", monkeypatch, capsys
    )
    assert code == 1
    assert "does not look like a Revora database" in out + err
    assert "s3cr3t-pass" not in out + err


# ---------------------------------------------------------------------------
# Success shape
# ---------------------------------------------------------------------------
def test_success_emits_one_summary_line_with_counts(monkeypatch, capsys):
    async def fake_import(url, *, resume=True, engine_factory=None, progress=None):
        result = json_pg_migrate.MigrationResult(
            direction="postgres->json",
            counts={"users": 2, "repositories": 5, "reviews": 0, "analysis_runs": 3},
            backed_up_to="/home/u/.revora/local-workspace/backups/pre-json-1",
        )
        if progress:
            for step, count in result.counts.items():
                progress(step, count)
        return result

    monkeypatch.setattr(json_pg_migrate, "import_from_postgres", fake_import)
    code, out, err = run_cli(
        ["migrate-from-postgres", "--stdin"], SECRET_URL + "\n", monkeypatch, capsys
    )
    assert code == 0
    summary_lines = [line for line in out.splitlines() if line.startswith("SUMMARY ")]
    assert len(summary_lines) == 1
    summary = json.loads(summary_lines[0][len("SUMMARY ") :])
    assert summary["total"] == 10  # 2 + 5 + 3, zero counts dropped
    assert summary["counts"] == {"users": 2, "repositories": 5, "analysis_runs": 3}
    assert "exported 5 repositories" in out.replace("repositories and local checkouts", "repositories")
    assert "s3cr3t-pass" not in out + err


def test_status_command_reports_the_mode(monkeypatch, capsys):
    code, out, _err = run_cli(["status"], "", monkeypatch, capsys)
    assert code == 0
    payload = json.loads(out)
    assert payload["status"] in {"json", "postgres", "migration_required"}
    # Never a credential, never a DSN.
    assert "postgresql://" not in out


def test_unreadable_configuration_exits_3_with_guided_recovery(monkeypatch, capsys):
    def boom():
        raise RuntimeError("SECRET_KEY is not set")

    monkeypatch.setattr(cli, "_import_storage_modules", boom)
    code, _out, err = run_cli(["status"], "", monkeypatch, capsys)

    assert code == 3
    assert "bootstrap_env.py --repair" in err
    assert "Nothing was migrated" in err
    # The underlying exception (which can contain field values) is not echoed.
    assert "not set" not in err


# ---------------------------------------------------------------------------
# Understandable prompts, truthful progress, safe failure
# ---------------------------------------------------------------------------
class _FakeTtyStdin(io.StringIO):
    def isatty(self) -> bool:
        return True


def test_interactive_prompt_explains_and_hides_input(monkeypatch, capsys):
    seen_prompts = []

    def fake_getpass(prompt=""):
        seen_prompts.append(prompt)
        return SECRET_URL + "\n"

    async def fake_import(url, **_kwargs):
        return json_pg_migrate.MigrationResult(direction="postgres->json", counts={})

    monkeypatch.setattr(cli.getpass, "getpass", fake_getpass)
    monkeypatch.setattr(sys, "stdin", _FakeTtyStdin(""))
    monkeypatch.setattr(json_pg_migrate, "import_from_postgres", fake_import)
    monkeypatch.delenv("REVORA_STORAGE_URL", raising=False)

    code = cli.main(["migrate-from-postgres"])
    captured = capsys.readouterr()
    out = captured.out + captured.err
    assert code == 0
    # Exactly one hidden prompt, asking for the OLD database URL.
    assert seen_prompts == ["Previous PostgreSQL URL (input hidden): "]
    assert "PREVIOUS PostgreSQL database" in out
    assert "read-only" in out
    assert "Press Enter without typing a value to cancel safely" in out
    assert "postgresql+asyncpg://USERNAME:PASSWORD@HOST:5432/DATABASE_NAME" in out
    # The supplied URL is never echoed.
    assert "s3cr3t-pass" not in out
    assert "alice" not in out


def test_stage_progress_renders_only_completed_stages(monkeypatch, capsys):
    async def fake_import(url, *, resume=True, engine_factory=None, progress=None):
        if progress:
            progress("connected", 0)
            progress("encryption_verified", 2)
            progress("backup_created", 0)
            progress("users", 2)
            progress("export_verified", 0)
            progress("relational_copied", 7)
            progress("storage_activated", 0)
        return json_pg_migrate.MigrationResult(
            direction="postgres->json", counts={"users": 2}
        )

    monkeypatch.setattr(json_pg_migrate, "import_from_postgres", fake_import)
    code, out, err = run_cli(
        ["migrate-from-postgres", "--stdin"], SECRET_URL + "\n", monkeypatch, capsys
    )
    assert code == 0
    combined = out + err
    assert "PostgreSQL connection established" in combined
    assert "Encryption verification passed" in combined
    assert "Local backup created" in combined
    assert "exported 2 users" in combined
    assert "Migrated record verification passed" in combined
    assert "Relational tables copied" in combined
    assert "Local SQLite storage is now active" in combined
    assert "s3cr3t-pass" not in combined


def test_failure_names_recovery_action_and_never_the_placeholder(monkeypatch, capsys):
    async def boom(url, **_kwargs):
        raise json_pg_migrate.MigrationError("the encryption check failed.")

    monkeypatch.setattr(json_pg_migrate, "import_from_postgres", boom)
    code, out, err = run_cli(
        ["migrate-from-postgres", "--stdin"], SECRET_URL + "\n", monkeypatch, capsys
    )
    combined = out + err
    assert code == 1
    assert "the encryption check failed" in combined
    # Truthful post-failure facts.
    assert "read-only and was not modified" in combined
    assert "retrying is safe" in combined
    assert "migrate-from-postgres --stdin" in combined
    # The historical placeholder default and the credential never appear.
    assert "supersecret_change_me_in_production_12345" not in combined
    assert "s3cr3t-pass" not in combined
