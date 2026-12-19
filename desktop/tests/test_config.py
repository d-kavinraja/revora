"""Config validation: identity, URL/domain restrictions and schema conformance."""
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

DESKTOP_DIR = Path(__file__).resolve().parent.parent
CONFIG_PATH = DESKTOP_DIR / "config" / "revora-app.json"
SCHEMA_PATH = DESKTOP_DIR / "config" / "pake.schema.json"


@pytest.fixture()
def config():
    return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))


@pytest.fixture()
def schema():
    return json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))


def test_real_config_is_valid(validate_config, config, schema):
    assert validate_config.validate(config, schema) == []


def test_identity_is_the_approved_values(config, schema):
    assert config["name"] == "Revora Cloud"
    assert config["title"] == "Revora Cloud"
    assert config["identifier"] == "com.revora.cloud"
    assert config["appVersion"] == "1.0.0"
    assert config["url"] == "https://revora-pr.vercel.app/"
    assert config["safeDomain"] == "revora-pr.vercel.app"


def test_production_url_is_https_and_not_localhost(validate_config, config, schema):
    config["url"] = "http://localhost:3000/"
    problems = validate_config.validate(config, schema)
    assert any("https" in p for p in problems)
    assert any("localhost" in p for p in problems)


def test_safe_domain_must_cover_the_site(validate_config, config, schema):
    config["safeDomain"] = "github.com"
    problems = validate_config.validate(config, schema)
    assert any("safeDomain" in p for p in problems)


def test_unknown_config_key_is_rejected(validate_config, config, schema):
    config["totallyUnknownOption"] = True
    problems = validate_config.validate(config, schema)
    assert any("schema" in p for p in problems)


def test_wrong_type_is_rejected(validate_config, config, schema):
    config["width"] = "wide"
    problems = validate_config.validate(config, schema)
    assert any("schema" in p for p in problems)


def test_incognito_breaks_the_persistent_profile(validate_config, config, schema):
    config["incognito"] = True
    problems = validate_config.validate(config, schema)
    assert any("incognito" in p for p in problems)


def test_download_dir_must_stay_system_default(validate_config, config, schema):
    config["downloadDir"] = "C:/tmp"
    problems = validate_config.validate(config, schema)
    assert any("downloadDir" in p for p in problems)


def test_branding_must_not_contain_a_calendar_year(validate_config, config, schema):
    config["name"] = "Revora Cloud 2026"
    problems = validate_config.validate(config, schema)
    assert any(p.startswith("branding") for p in problems)


def test_identifier_must_be_reverse_dns(validate_config, config, schema):
    config["identifier"] = "not-an-identifier"
    problems = validate_config.validate(config, schema)
    assert any("reverse-DNS" in p for p in problems)


def test_structural_fallback_matches_real_config(validate_config, config, schema):
    assert validate_config.structural_problems(config, schema) == []
    broken = copy.deepcopy(config)
    broken["unknown"] = 1
    broken["width"] = "wide"
    problems = validate_config.structural_problems(broken, schema)
    assert any("unknown property" in p for p in problems)
    assert any("width" in p for p in problems)
