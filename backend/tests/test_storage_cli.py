"""Storage migration CLI: the terminal path used by the launchers.

Guarantees under test:

* the connection URL is read from stdin / a file / the environment, never argv;
* it never appears in anything printed (success or failure);
* exit codes distinguish "no URL" (2), "wrong scheme" (2) and
  "migration failed" (1) so the launcher can branch without parsing prose;
* a successful run ends with exactly one ``SUMMARY `` line the launchers parse.
"""

from __future__ import annotations

import json

import pytest

from app.storage import cli, json_pg_migrate

pytestmark = pytest.mark.anyio

SECRET_URL = "postgresql://alice:s3cr3t-pass@db.internal:5432/revora"


def run_cli(argv, stdin_text="", monkeypatch=None, capsys=None):
    """Invoke the CLI in-process and return (exit_code, stdout, stderr)."""
    import io
    import sys

    stdin = io.StringIO(stdin_text)
    monkeypatch.setattr(sys, "stdin", stdin)
    monkeypatch.delenv("REVORA_STORAGE_URL", raising=False)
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
