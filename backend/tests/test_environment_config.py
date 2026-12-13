"""Admin environment editor: registry-backed reads, validated atomic writes.

Every test runs against a throwaway checkout layout, so the developer's real
``backend/.env`` and ``frontend/.env.local`` are never read or written.
"""

from __future__ import annotations

import base64
import json
import os
from pathlib import Path

import pytest
from cryptography.fernet import Fernet

from app.services import environment_config as env_service
from app.services.environment_config import (
    EnvironmentRevisionConflict,
    EnvironmentUnavailable,
    EnvironmentUnsupportedVariable,
    EnvironmentValidationFailed,
)

BACKEND_ENV = """# Revora backend configuration (comment that must survive)
SECRET_KEY={secret}
JWT_SECRET_KEY={jwt}
ENCRYPTION_KEY={fernet}
# operator note: keep the pool small
DATABASE_POOL_SIZE=5
MY_CUSTOM_FLAG=keep-me

[unquoted]SECTION=not-a-key
"""

BACKEND_TEMPLATE = """SECRET_KEY=
JWT_SECRET_KEY=
ENCRYPTION_KEY=
DATABASE_POOL_SIZE=5
MODEL_ENDPOINT_MAX_REDIRECTS=3
KLLM_CLOUD_INPUT_COST_PER_1K=0
"""

FRONTEND_ENV = """# Next.js local env
NEXT_PUBLIC_USE_API_PROXY=true
BACKEND_ORIGIN=http://127.0.0.1:8000
NEXT_PUBLIC_SITE_URL=
"""

FRONTEND_TEMPLATE = """NEXT_PUBLIC_USE_API_PROXY=true
BACKEND_ORIGIN=http://127.0.0.1:8000
NEXT_PUBLIC_API_URL=
NEXT_PUBLIC_SITE_URL=
NEXT_PUBLIC_DOCS_URL=/docs
"""


@pytest.fixture
def checkout(tmp_path, monkeypatch):
    secret = base64.urlsafe_b64encode(os.urandom(32)).decode().rstrip("=")
    jwt = base64.urlsafe_b64encode(os.urandom(48)).decode().rstrip("=")
    fernet = Fernet.generate_key().decode()

    (tmp_path / "backend").mkdir()
    (tmp_path / "frontend").mkdir()
    backend_env = tmp_path / "backend" / ".env"
    backend_env.write_text(
        BACKEND_ENV.format(secret=secret, jwt=jwt, fernet=fernet), encoding="utf-8"
    )
    (tmp_path / "backend" / ".env.example").write_text(
        BACKEND_TEMPLATE, encoding="utf-8"
    )
    frontend_env = tmp_path / "frontend" / ".env.local"
    frontend_env.write_text(FRONTEND_ENV, encoding="utf-8")
    (tmp_path / "frontend" / ".env.example").write_text(
        FRONTEND_TEMPLATE, encoding="utf-8"
    )

    monkeypatch.setattr(env_service, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(
        env_service, "backups_dir", lambda target: tmp_path / "backups" / target
    )
    monkeypatch.setattr(env_service, "read_only_reason", lambda: None)
    monkeypatch.setenv("REVORA_CONTROL_DIR", str(tmp_path / ".runtime"))
    # Importing the application also imports LiteLLM, which loads the real
    # developer backend/.env into os.environ. These tests exercise that exact
    # process/file precedence, so start from a clean process environment and
    # let each override test opt in explicitly.
    from app.core.env_registry import backend_specs

    for key in backend_specs():
        monkeypatch.delenv(key, raising=False)
    return tmp_path


def _target(checkout, name):
    return next(
        item
        for item in env_service.describe_environment()["targets"]
        if item["target"] == name
    )


def _var(target, key):
    return next(item for item in target["variables"] if item["key"] == key)


def test_read_model_never_returns_secrets(checkout):
    backend = _target(checkout, "backend")
    assert backend["exists"] is True
    for key in ("SECRET_KEY", "JWT_SECRET_KEY", "ENCRYPTION_KEY"):
        item = _var(backend, key)
        assert item["secret"] is True
        assert item["locked"] is True
        assert item["value"] is None
        assert item["masked"] == "••••••••"
        assert item["editable"] is False


def test_read_model_reports_configured_and_empty_state(checkout):
    frontend = _target(checkout, "frontend")
    assert _var(frontend, "NEXT_PUBLIC_USE_API_PROXY")["configured"] is True
    site = _var(frontend, "NEXT_PUBLIC_SITE_URL")
    assert site["present"] is True
    assert site["configured"] is False
    docs = _var(frontend, "NEXT_PUBLIC_DOCS_URL")
    assert docs["present"] is False
    assert "NEXT_PUBLIC_DOCS_URL" in frontend["missing_template_keys"]


def test_read_model_reports_custom_keys_without_exposing_them_as_editable(checkout):
    backend = _target(checkout, "backend")
    assert "MY_CUSTOM_FLAG" in backend["custom_keys"]
    assert all(item["key"] != "MY_CUSTOM_FLAG" for item in backend["variables"])


async def test_save_preserves_comments_order_and_custom_keys(checkout, test_db):
    before = (checkout / "backend" / ".env").read_text(encoding="utf-8")
    revision = _target(checkout, "backend")["revision"]

    result = await env_service.save_environment(
        target="backend",
        changes={"DATABASE_POOL_SIZE": "9", "MODEL_ENDPOINT_MAX_REDIRECTS": "2"},
        expected_revision=revision,
        db=test_db,
        admin_username="owner",
        actor_id="owner",
    )

    assert result["changed"] is True
    assert sorted(result["changed_keys"]) == [
        "DATABASE_POOL_SIZE",
        "MODEL_ENDPOINT_MAX_REDIRECTS",
    ]
    after = (checkout / "backend" / ".env").read_text(encoding="utf-8")
    assert "# Revora backend configuration (comment that must survive)" in after
    assert "# operator note: keep the pool small" in after
    assert "MY_CUSTOM_FLAG=keep-me" in after
    assert "DATABASE_POOL_SIZE=9" in after
    assert "MODEL_ENDPOINT_MAX_REDIRECTS=2" in after
    assert before.count("DATABASE_POOL_SIZE=") == 1
    assert after.count("MODEL_ENDPOINT_MAX_REDIRECTS=") == 1
    # The backup contains the previous bytes and stays outside the file itself.
    assert result["backup"] and result["backup"].endswith(".bak")
    backup = checkout / "backups" / "backend" / result["backup"]
    assert backup.read_text(encoding="utf-8") == before
    # A pending-restart marker is recorded for the launcher.
    pending = env_service.pending_restart()
    assert pending is not None
    assert {item["key"] for item in pending["changes"]} == {
        "DATABASE_POOL_SIZE",
        "MODEL_ENDPOINT_MAX_REDIRECTS",
    }


async def test_save_works_when_the_file_holds_json_list_values(checkout, test_db):
    """A list setting on disk must not make every other save look invalid.

    Regression: the whole candidate file is validated by building ``Settings``,
    and passing ``CORS_ORIGINS=["..."]`` as a plain init string failed, so any
    save (even one that touched an unrelated key) was rejected.
    """
    backend_env = checkout / "backend" / ".env"
    backend_env.write_text(
        backend_env.read_text(encoding="utf-8")
        + 'CORS_ORIGINS=["http://localhost:3000", "http://127.0.0.1:3000"]\n'
        + "MODEL_ENDPOINT_ALLOWLIST=\n",
        encoding="utf-8",
    )
    revision = _target(checkout, "backend")["revision"]

    result = await env_service.save_environment(
        target="backend",
        changes={"DATABASE_POOL_SIZE": "7"},
        expected_revision=revision,
        db=test_db,
        admin_username="owner",
        actor_id="owner",
    )

    assert result["changed"] is True
    assert "DATABASE_POOL_SIZE=7" in backend_env.read_text(encoding="utf-8")


def test_validation_decodes_json_fields_and_ignores_blank_entries():
    from app.core.env_registry import validate_backend_config

    values = {
        "SECRET_KEY": base64.urlsafe_b64encode(os.urandom(32)).decode().rstrip("="),
        "JWT_SECRET_KEY": base64.urlsafe_b64encode(os.urandom(48)).decode().rstrip("="),
        "ENCRYPTION_KEY": Fernet.generate_key().decode(),
        "CORS_ORIGINS": '["http://localhost:3000"]',
        "MODEL_ENDPOINT_ALLOWLIST": "",
        "DATABASE_POOL_SIZE": "5",
        "KLLM_ENABLED": "false",
    }
    report = validate_backend_config(values)
    assert report.ok is True, report.to_dict()


def test_validation_reports_malformed_json_for_a_list_setting():
    from app.core.env_registry import validate_backend_config

    values = {
        "SECRET_KEY": base64.urlsafe_b64encode(os.urandom(32)).decode().rstrip("="),
        "JWT_SECRET_KEY": base64.urlsafe_b64encode(os.urandom(48)).decode().rstrip("="),
        "ENCRYPTION_KEY": Fernet.generate_key().decode(),
        "CORS_ORIGINS": "http://localhost:3000",
    }
    report = validate_backend_config(values)
    assert report.ok is False
    assert [problem.key for problem in report.problems] == ["CORS_ORIGINS"]


def _app_env_values(**overrides):
    values = {
        "SECRET_KEY": base64.urlsafe_b64encode(os.urandom(32)).decode().rstrip("="),
        "JWT_SECRET_KEY": base64.urlsafe_b64encode(os.urandom(48)).decode().rstrip("="),
        "ENCRYPTION_KEY": Fernet.generate_key().decode(),
        "APP_ENV": "development",
    }
    values.update(overrides)
    return values


def test_production_requires_webhook_secret_and_database_url(monkeypatch):
    """Switching to production without its requirements must report the
    exact variables to fix — attributed to those fields, not a generic
    "configuration" key."""
    monkeypatch.delenv("GITHUB_WEBHOOK_SECRET", raising=False)

    from app.core.env_registry import validate_backend_config

    report = validate_backend_config(_app_env_values(APP_ENV="production"))
    assert report.ok is False
    by_key = {problem.key: problem.message for problem in report.problems}
    assert "GITHUB_WEBHOOK_SECRET" in by_key
    assert "production" in by_key["GITHUB_WEBHOOK_SECRET"]
    assert "DATABASE_URL" in by_key
    assert "production" in by_key["DATABASE_URL"]
    assert "configuration" not in by_key


def test_production_saves_when_requirements_are_present():
    from app.core.env_registry import validate_backend_config

    report = validate_backend_config(
        _app_env_values(
            APP_ENV="production",
            GITHUB_WEBHOOK_SECRET="a-real-webhook-secret-value",
            DATABASE_URL="postgresql+asyncpg://revora:secret@localhost:5432/revora_db",
        )
    )
    assert report.ok is True, report.to_dict()


def test_testing_does_not_require_production_settings():
    from app.core.env_registry import validate_backend_config

    report = validate_backend_config(_app_env_values(APP_ENV="testing"))
    assert report.ok is True, report.to_dict()


def test_invalid_app_env_is_reported_against_app_env():
    from app.core.env_registry import validate_backend_config

    report = validate_backend_config(_app_env_values(APP_ENV="bogus"))
    assert report.ok is False
    by_key = {problem.key: problem.message for problem in report.problems}
    assert by_key["APP_ENV"] == "Choose one of: development, testing, production."
    # The webhook requirement must not be blamed for a typo'd APP_ENV.
    assert "GITHUB_WEBHOOK_SECRET" not in by_key


async def test_save_app_env_production_without_requirements_writes_nothing(
    checkout, test_db
):
    path = checkout / "backend" / ".env"
    before = path.read_text(encoding="utf-8")
    revision = _target(checkout, "backend")["revision"]
    with pytest.raises(EnvironmentValidationFailed) as info:
        await env_service.save_environment(
            target="backend",
            changes={"APP_ENV": "production"},
            expected_revision=revision,
            db=test_db,
            admin_username="owner",
            actor_id="owner",
        )
    keys = {problem["key"] for problem in info.value.problems}
    assert "GITHUB_WEBHOOK_SECRET" in keys
    assert "DATABASE_URL" in keys
    assert path.read_text(encoding="utf-8") == before


async def test_save_app_env_production_with_requirements_succeeds(checkout, test_db):
    revision = _target(checkout, "backend")["revision"]
    result = await env_service.save_environment(
        target="backend",
        changes={
            "APP_ENV": "production",
            "GITHUB_WEBHOOK_SECRET": "a-real-webhook-secret-value",
            "DATABASE_URL": "postgresql+asyncpg://revora:secret@localhost:5432/revora_db",
        },
        expected_revision=revision,
        db=test_db,
        admin_username="owner",
        actor_id="owner",
    )
    assert result["changed"] is True
    text = (checkout / "backend" / ".env").read_text(encoding="utf-8")
    assert "APP_ENV=production" in text


def test_process_environment_override_is_reported(checkout, monkeypatch):
    """A variable exported in the process environment wins over the file
    (pydantic-settings precedence); without a managed launcher the read
    model must say so and mark the field uneditable instead of presenting
    the file value as live."""
    monkeypatch.setenv("DATABASE_POOL_SIZE", "9")
    item = _var(_target(checkout, "backend"), "DATABASE_POOL_SIZE")
    assert item["process_override"] is True
    assert item["override_managed"] is False
    assert item["source"] == "process environment"
    assert item["value"] == "9"
    assert item["editable"] is False


def test_managed_launcher_override_stays_editable(checkout, monkeypatch):
    """Under Revora's own launcher the launcher scrubs file keys from the
    backend child's environment on every (re)spawn, so the file becomes
    authoritative after restart and the field must remain editable."""
    monkeypatch.setenv("DATABASE_POOL_SIZE", "9")
    monkeypatch.setattr(
        env_service,
        "manager_status",
        lambda: {"pid": 123, "state": "running", "started_at": None},
    )
    item = _var(_target(checkout, "backend"), "DATABASE_POOL_SIZE")
    assert item["process_override"] is True
    assert item["override_managed"] is True
    assert item["editable"] is True


async def test_save_managed_launcher_override_succeeds(checkout, test_db, monkeypatch):
    monkeypatch.setenv("DATABASE_POOL_SIZE", "9")
    monkeypatch.setattr(
        env_service,
        "manager_status",
        lambda: {"pid": 123, "state": "running", "started_at": None},
    )
    revision = _target(checkout, "backend")["revision"]
    result = await env_service.save_environment(
        target="backend",
        changes={"DATABASE_POOL_SIZE": "7"},
        expected_revision=revision,
        db=test_db,
        admin_username="owner",
        actor_id="owner",
    )
    assert result["changed"] is True
    assert "DATABASE_POOL_SIZE=7" in (checkout / "backend" / ".env").read_text(
        encoding="utf-8"
    )


async def test_save_external_process_override_is_refused(checkout, test_db, monkeypatch):
    """Without a managed launcher, saving a process-supplied variable
    would write a permanently shadowed file value; refuse and write
    nothing."""
    monkeypatch.setenv("DATABASE_POOL_SIZE", "9")
    path = checkout / "backend" / ".env"
    before = path.read_text(encoding="utf-8")
    revision = _target(checkout, "backend")["revision"]
    with pytest.raises(EnvironmentUnsupportedVariable):
        await env_service.save_environment(
            target="backend",
            changes={"DATABASE_POOL_SIZE": "7"},
            expected_revision=revision,
            db=test_db,
            admin_username="owner",
            actor_id="owner",
        )
    assert path.read_text(encoding="utf-8") == before


def test_absent_variable_reports_application_default(checkout, monkeypatch):
    monkeypatch.delenv("APP_ENV", raising=False)
    item = _var(_target(checkout, "backend"), "APP_ENV")
    assert item["present"] is False
    assert item["using_default"] is True
    assert item["source"] == "default"
    assert item["configured"] is False


async def test_save_refuses_a_stale_revision(checkout, test_db):
    revision = _target(checkout, "backend")["revision"]
    await env_service.save_environment(
        target="backend",
        changes={"DATABASE_POOL_SIZE": "6"},
        expected_revision=revision,
        db=test_db,
        admin_username="owner",
        actor_id="owner",
    )
    with pytest.raises(EnvironmentRevisionConflict):
        await env_service.save_environment(
            target="backend",
            changes={"DATABASE_POOL_SIZE": "7"},
            expected_revision=revision,
            db=test_db,
            admin_username="owner",
            actor_id="owner",
        )
    assert "DATABASE_POOL_SIZE=6" in (checkout / "backend" / ".env").read_text(
        encoding="utf-8"
    )


async def test_save_rejects_locked_unknown_and_cross_target_keys(checkout, test_db):
    revision = _target(checkout, "backend")["revision"]
    with pytest.raises(EnvironmentUnsupportedVariable):
        await env_service.save_environment(
            target="backend",
            changes={"SECRET_KEY": "attacker"},
            expected_revision=revision,
            db=test_db,
            admin_username="owner",
            actor_id="owner",
        )
    with pytest.raises(EnvironmentUnsupportedVariable):
        await env_service.save_environment(
            target="backend",
            changes={"TOTALLY_MADE_UP_SETTING": "x"},
            expected_revision=revision,
            db=test_db,
            admin_username="owner",
            actor_id="owner",
        )
    with pytest.raises(EnvironmentUnsupportedVariable):
        await env_service.save_environment(
            target="backend",
            changes={"NEXT_PUBLIC_SITE_URL": "https://example.com"},
            expected_revision=revision,
            db=test_db,
            admin_username="owner",
            actor_id="owner",
        )


async def test_save_rejects_an_invalid_value_without_writing(checkout, test_db):
    path = checkout / "backend" / ".env"
    before = path.read_text(encoding="utf-8")
    revision = _target(checkout, "backend")["revision"]
    with pytest.raises(EnvironmentValidationFailed) as info:
        await env_service.save_environment(
            target="backend",
            changes={"DATABASE_POOL_SIZE": "not-a-number"},
            expected_revision=revision,
            db=test_db,
            admin_username="owner",
            actor_id="owner",
        )
    assert info.value.problems
    assert any(p["key"] == "DATABASE_POOL_SIZE" for p in info.value.problems)
    assert path.read_text(encoding="utf-8") == before


async def test_save_clears_an_optional_secret_without_echoing_it(checkout, test_db):
    webhook = "whsec-test-value-that-must-not-leak"
    path = checkout / "backend" / ".env"
    path.write_text(
        path.read_text(encoding="utf-8") + f"GITHUB_WEBHOOK_SECRET={webhook}\n",
        encoding="utf-8",
    )
    revision = _target(checkout, "backend")["revision"]
    result = await env_service.save_environment(
        target="backend",
        changes={"GITHUB_WEBHOOK_SECRET": ""},
        expected_revision=revision,
        db=test_db,
        admin_username="owner",
        actor_id="owner",
    )
    assert result["changed"] is True
    text = path.read_text(encoding="utf-8")
    assert "GITHUB_WEBHOOK_SECRET=\n" in text
    assert webhook not in text
    assert webhook not in str(result)


async def test_no_op_save_does_not_touch_the_file(checkout, test_db):
    path = checkout / "backend" / ".env"
    before = path.read_text(encoding="utf-8")
    revision = _target(checkout, "backend")["revision"]
    result = await env_service.save_environment(
        target="backend",
        changes={"DATABASE_POOL_SIZE": "5"},
        expected_revision=revision,
        db=test_db,
        admin_username="owner",
        actor_id="owner",
    )
    assert result["changed"] is False
    assert result["backup"] is None
    assert path.read_text(encoding="utf-8") == before


async def test_frontend_rebuild_is_reported_only_for_public_variables(checkout, test_db):
    revision = _target(checkout, "frontend")["revision"]
    backend_only = await env_service.save_environment(
        target="frontend",
        changes={"BACKEND_ORIGIN": "http://127.0.0.1:8001"},
        expected_revision=revision,
        db=test_db,
        admin_username="owner",
        actor_id="owner",
    )
    assert backend_only["restart"]["needs_frontend_rebuild"] is False
    assert backend_only["restart"]["needs_frontend_restart"] is True

    revision = backend_only["revision"]
    public = await env_service.save_environment(
        target="frontend",
        changes={"NEXT_PUBLIC_SITE_URL": "http://localhost:3000"},
        expected_revision=revision,
        db=test_db,
        admin_username="owner",
        actor_id="owner",
    )
    assert public["restart"]["needs_frontend_rebuild"] is True
    assert "build" in public["restart"]["summary"].lower()


async def test_backend_manual_restart_for_deployment_changes(checkout, test_db):
    revision = _target(checkout, "backend")["revision"]
    result = await env_service.save_environment(
        target="backend",
        changes={"DEPLOYMENT_MODE": "local"},
        expected_revision=revision,
        db=test_db,
        admin_username="owner",
        actor_id="owner",
    )
    assert result["restart"]["manual"] is True
    assert result["restart"]["needs_backend_restart"] is True


# ---------------------------------------------------------------------------
# DATABASE_URL: DSN validation and storage-switch awareness
# ---------------------------------------------------------------------------
def test_invalid_database_url_shape_is_reported_without_echoing_it():
    from app.core.env_registry import validate_backend_config

    bad = "mysql://root:hunter2@localhost/revora"
    report = validate_backend_config(_app_env_values(DATABASE_URL=bad))
    assert report.ok is False
    by_key = {problem.key: problem.message for problem in report.problems}
    assert "DATABASE_URL" in by_key
    assert "postgresql" in by_key["DATABASE_URL"]
    # The submitted value (and its credential) never comes back.
    assert bad not in by_key["DATABASE_URL"]
    assert "hunter2" not in by_key["DATABASE_URL"]


@pytest.mark.parametrize(
    "dsn",
    [
        "postgresql+asyncpg://revora:secret@localhost:5432/revora_db",
        "postgresql://revora:secret@localhost:5432/revora_db",
        "sqlite+aiosqlite:///relative/path/revora.db",
        "sqlite:///relative/path/revora.db",
    ],
)
def test_supported_database_url_shapes_validate(dsn):
    from app.core.env_registry import validate_backend_config

    report = validate_backend_config(_app_env_values(DATABASE_URL=dsn))
    assert report.ok is True, report.to_dict()


async def test_database_url_change_explains_the_storage_switch(checkout, test_db):
    """A DATABASE_URL edit must not read like an ordinary text-file change:
    the save stays a file write, but the response says the storage migration
    owns the actual switch."""
    revision = _target(checkout, "backend")["revision"]
    result = await env_service.save_environment(
        target="backend",
        changes={
            "DATABASE_URL": "postgresql+asyncpg://revora:secret@localhost:5432/revora_db"
        },
        expected_revision=revision,
        db=test_db,
        admin_username="owner",
        actor_id="owner",
    )
    assert result["changed"] is True
    summary = result["restart"]["summary"]
    assert "DATABASE_URL" in summary
    assert "storage migration" in summary
    # The saved value is never reflected back.
    assert "secret" not in json.dumps(result)


# ---------------------------------------------------------------------------
# Structured validation errors: multiple actionable problems, exact fields
# ---------------------------------------------------------------------------
def test_production_reports_every_missing_requirement_at_once(monkeypatch):
    """Changing APP_ENV to production without its dependencies reports ALL of
    them in one save, so the administrator can complete the configuration in
    a single pass instead of discovering one failure per attempt."""
    from app.core.env_registry import validate_backend_config

    monkeypatch.delenv("GITHUB_WEBHOOK_SECRET", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)

    report = validate_backend_config(
        _app_env_values(APP_ENV="production")
    )
    assert report.ok is False
    keys = {problem.key for problem in report.problems}
    assert {"GITHUB_WEBHOOK_SECRET", "DATABASE_URL"} <= keys
    for problem in report.problems:
        # Every message names the field's fix, never a value.
        assert "postgresql://" not in problem.message


def test_template_sync_preview_lists_only_missing_template_keys(checkout):
    preview = env_service.template_sync_preview("frontend")
    keys = [item["key"] for item in preview["missing"]]
    assert keys == ["NEXT_PUBLIC_API_URL", "NEXT_PUBLIC_DOCS_URL"]


async def test_template_sync_apply_is_additive_and_idempotent(checkout, test_db):
    preview = env_service.template_sync_preview("backend")
    assert [item["key"] for item in preview["missing"]] == [
        "MODEL_ENDPOINT_MAX_REDIRECTS",
        "KLLM_CLOUD_INPUT_COST_PER_1K",
    ]
    result = await env_service.apply_template_sync(
        target="backend",
        expected_revision=preview["revision"],
        db=test_db,
        admin_username="owner",
        actor_id="owner",
    )
    assert result["changed"] is True
    text = (checkout / "backend" / ".env").read_text(encoding="utf-8")
    assert text.count("MODEL_ENDPOINT_MAX_REDIRECTS=3") == 1
    assert "MY_CUSTOM_FLAG=keep-me" in text
    assert "# Revora backend configuration" in text

    again = env_service.template_sync_preview("backend")
    assert again["missing"] == []
    second = await env_service.apply_template_sync(
        target="backend",
        expected_revision=again["revision"],
        db=test_db,
        admin_username="owner",
        actor_id="owner",
    )
    assert second["changed"] is False
    assert (
        (checkout / "backend" / ".env").read_text(encoding="utf-8").count(
            "MODEL_ENDPOINT_MAX_REDIRECTS=3"
        )
        == 1
    )


async def test_save_is_refused_when_the_file_is_missing(checkout, test_db):
    (checkout / "frontend" / ".env.local").unlink()
    with pytest.raises(EnvironmentUnavailable):
        await env_service.save_environment(
            target="frontend",
            changes={"NEXT_PUBLIC_DOCS_URL": "/docs"},
            expected_revision=None,
            db=test_db,
            admin_username="owner",
            actor_id="owner",
        )


def test_environment_api_returns_no_secret_values(admin_client, checkout):
    response = admin_client.get("/api/v1/admin/environment")
    assert response.status_code == 200
    payload = response.json()
    assert payload["managed_restart"] is False
    secrets = {
        entry["key"]: entry["value"]
        for target in payload["targets"]
        for entry in target["variables"]
        if entry["secret"]
    }
    assert secrets
    assert set(secrets.values()) == {None}
    assert "SECRET_KEY=" not in response.text
    assert "ENCRYPTION_KEY=" not in response.text


def test_environment_api_save_and_conflict(admin_client, checkout):
    revision = _target(checkout, "backend")["revision"]
    saved = admin_client.put(
        "/api/v1/admin/environment/backend",
        json={
            "expected_revision": revision,
            "changes": {"DATABASE_POOL_SIZE": "11"},
        },
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["changed"] is True
    assert "DATABASE_POOL_SIZE=11" in (checkout / "backend" / ".env").read_text(
        encoding="utf-8"
    )

    stale = admin_client.put(
        "/api/v1/admin/environment/backend",
        json={
            "expected_revision": revision,
            "changes": {"DATABASE_POOL_SIZE": "12"},
        },
    )
    assert stale.status_code == 409

    rejected = admin_client.put(
        "/api/v1/admin/environment/backend",
        json={"changes": {"DATABASE_POOL_SIZE": "not-a-number"}},
    )
    assert rejected.status_code == 422
    assert rejected.json()["detail"]["problems"]


def test_environment_api_rejects_unknown_target(admin_client, checkout):
    response = admin_client.put(
        "/api/v1/admin/environment/../../etc/passwd",
        json={"changes": {}},
    )
    assert response.status_code in (404, 405, 422)


def test_restart_is_unavailable_without_a_launcher(admin_client, checkout):
    status = admin_client.get("/api/v1/admin/system/restart")
    assert status.status_code == 200
    assert status.json()["available"] is False
    requested = admin_client.post("/api/v1/admin/system/restart", json={})
    assert requested.status_code == 409


def _control_dir() -> Path:
    return Path(os.environ["REVORA_CONTROL_DIR"])


def test_restart_is_queued_for_a_supervising_launcher(admin_client, checkout):
    control = _control_dir()
    control.mkdir(parents=True, exist_ok=True)
    (control / "manager.json").write_text(
        json.dumps({"version": 1, "pid": 4242, "state": "running"}),
        encoding="utf-8",
    )

    status = admin_client.get("/api/v1/admin/system/restart")
    assert status.status_code == 200
    assert status.json()["available"] is True
    assert status.json()["in_progress"] is False

    accepted = admin_client.post(
        "/api/v1/admin/system/restart", json={"reason": "environment change"}
    )
    assert accepted.status_code == 202
    request_id = accepted.json()["request_id"]
    assert (control / "restart.request.json").exists()

    # A second click must not queue a second restart while the first is open.
    again = admin_client.post("/api/v1/admin/system/restart", json={})
    assert again.status_code == 409

    running = admin_client.get("/api/v1/admin/system/restart").json()
    assert running["in_progress"] is True
    assert running["last_restart"]["state"] == "accepted"

    # The launcher reports the outcome; the API reflects it instead of guessing.
    (control / "restart.request.json").unlink()
    (control / "restart.status.json").write_text(
        json.dumps(
            {
                "state": "completed",
                "request_id": request_id,
                "finished_at": "2026-01-01T00:00:10+00:00",
                "message": "Revora restarted and answered its health check.",
            }
        ),
        encoding="utf-8",
    )
    finished = admin_client.get("/api/v1/admin/system/restart").json()
    assert finished["in_progress"] is False
    assert finished["last_restart"]["state"] == "completed"
    assert finished["last_restart"]["terminal"] is True


def test_restart_reports_a_failed_launcher_state(admin_client, checkout):
    control = _control_dir()
    control.mkdir(parents=True, exist_ok=True)
    (control / "manager.json").write_text(
        json.dumps({"version": 1, "pid": 4242, "state": "running"}),
        encoding="utf-8",
    )
    (control / "restart.status.json").write_text(
        json.dumps(
            {
                "state": "rolled_back",
                "request_id": "r1",
                "finished_at": "2026-01-01T00:00:10+00:00",
                "message": "Previous configuration restored.",
            }
        ),
        encoding="utf-8",
    )
    payload = admin_client.get("/api/v1/admin/system/restart").json()
    assert payload["in_progress"] is False
    assert payload["last_restart"]["state"] == "rolled_back"
    assert payload["last_restart"]["terminal"] is True
