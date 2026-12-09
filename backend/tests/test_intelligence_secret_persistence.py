"""Full intelligence persistence (Batch 1.2 / 1.3).

Every detector result must survive into ``IntelligenceResult.to_dict()`` and the
persisted ``repository_intelligence.intelligence_data`` snapshot: the secret
detector's file/line findings (redacted at the point of detection), the
architecture score table, the language/database/CI/cloud/queue lists the engine
used to drop, and a per-detector status map. No raw secret value may exist in
the returned structure.
"""

from __future__ import annotations

import json

import pytest

from app.intelligence.engine import IntelligenceEngine
from app.intelligence.secret_detector import SecretDetector

# Planted fixtures. Every value is fake and deliberately credential-shaped.
FAKE_AWS_KEY = "AKIAIOSFODNN7EXAMPLE"
FAKE_GITHUB_TOKEN = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"
FAKE_PRIVATE_KEY_HEADER = "-----BEGIN RSA PRIVATE KEY-----"


@pytest.fixture
def secret_repo(tmp_path):
    (tmp_path / "settings.py").write_text(
        "AWS_ACCESS_KEY_ID = '" + FAKE_AWS_KEY + "'\n"
        "GITHUB_TOKEN = '" + FAKE_GITHUB_TOKEN + "'\n",
        encoding="utf-8",
    )
    (tmp_path / "secrets.env").write_text(
        FAKE_PRIVATE_KEY_HEADER + "\nMIIEowIBAAKCAQEA\n-----END RSA PRIVATE KEY-----\n",
        encoding="utf-8",
    )
    (tmp_path / "package.json").write_text(
        json.dumps(
            {
                "name": "fixture",
                "dependencies": {"react": "^18.0.0", "next": "^14.0.0"},
                "workspaces": ["packages/*"],
            }
        ),
        encoding="utf-8",
    )
    (tmp_path / "app.py").write_text(
        "from fastapi import FastAPI\n"
        "from flask import Flask\n"
        "import psycopg2\n"
        "from sqlalchemy.orm import declarative_base\n"
        "Base = declarative_base()\n"
        "import boto3\n"
        "import redis\n"
        "import celery\n"
        "app = FastAPI()\n"
        "app.add_middleware(CORSMiddleware, allow_origins=['*'])\n"
        "limiter = RateLimiter()\n"
        "token = 'session'\n",
        encoding="utf-8",
    )
    (tmp_path / ".github" / "workflows").mkdir(parents=True)
    (tmp_path / ".github" / "workflows" / "ci.yml").write_text(
        "on: push\njobs:\n  test:\n    runs-on: ubuntu-latest\n", encoding="utf-8"
    )
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_app.py").write_text(
        "def test_ok():\n    assert True\n", encoding="utf-8"
    )
    return tmp_path


@pytest.mark.asyncio
async def test_secret_detector_is_registered():
    names = [detector.name for detector in IntelligenceEngine()._detectors]
    assert "secret_detector" in names


@pytest.mark.asyncio
async def test_secrets_are_persisted_redacted_with_file_and_line(secret_repo):
    result = await IntelligenceEngine().analyze(str(secret_repo))
    payload = result.to_dict()

    secrets = payload["secrets"]
    assert secrets, "no secrets detected in the fixture repo"
    for finding in secrets:
        assert finding["file"]
        assert isinstance(finding["line"], int) and finding["line"] >= 1
        assert finding["type"]
        assert finding["severity"] in {"critical", "high"}
        # Redacted at the point of detection: first four characters + asterisks.
        assert set(finding["redacted"][4:]) <= {"*"}

    types = {finding["type"] for finding in secrets}
    assert "AWS Access Key" in types
    assert "GitHub Token" in types

    assert payload["secret_stats"]["findings_count"] == len(secrets)
    assert payload["secret_stats"]["files_scanned"] >= 1


@pytest.mark.asyncio
async def test_no_raw_secret_value_survives_in_to_dict(secret_repo):
    result = await IntelligenceEngine().analyze(str(secret_repo))
    serialized = json.dumps(result.to_dict(), default=str)

    assert FAKE_AWS_KEY not in serialized
    assert FAKE_GITHUB_TOKEN not in serialized
    assert FAKE_PRIVATE_KEY_HEADER not in serialized
    # The redacted prefix is the only trace of the value.
    assert FAKE_AWS_KEY[:4] in serialized


@pytest.mark.asyncio
async def test_detector_result_never_carries_the_raw_match(secret_repo):
    """The detector's own payload is already redacted, not just the projection."""

    class _Walker:
        def __init__(self, root, paths):
            self.root = root
            self.file_paths = paths

        async def get_content(self, path, max_chars=5000):
            return (self.root / path).read_text(encoding="utf-8")[:max_chars]

    walker = _Walker(secret_repo, ["settings.py", "secrets.env"])
    result = await SecretDetector().detect(walker)
    assert result.success
    serialized = json.dumps(result.data, default=str)
    assert FAKE_AWS_KEY not in serialized
    assert FAKE_GITHUB_TOKEN not in serialized
    assert result.data["findings"]


@pytest.mark.asyncio
async def test_detector_output_that_used_to_be_dropped_is_persisted(secret_repo):
    result = await IntelligenceEngine().analyze(str(secret_repo))
    payload = result.to_dict()

    # architecture candidate scores (previously discarded)
    assert payload["architecture"] is not None
    assert isinstance(payload["architecture"]["all_scores"], dict)

    # language totals (previously discarded)
    assert payload["language_total_files"] >= 1
    assert payload["language_count"] >= 1

    # database / ci / cloud / queue lists (previously reduced to the first item)
    assert isinstance(payload["databases"], list)
    assert isinstance(payload["orms"], list)
    assert isinstance(payload["ci_providers"], list)
    assert isinstance(payload["ci_config_files"], list)
    assert isinstance(payload["cloud_providers"], list)
    assert isinstance(payload["caching_providers"], list)
    assert isinstance(payload["queue_providers"], list)

    # every registered detector reports a status, and no status leaks a path
    status = payload["detector_status"]
    assert "secret_detector" in status
    assert "language_detector" in status
    for entry in status.values():
        assert isinstance(entry.get("success"), bool)
        assert str(secret_repo) not in json.dumps(entry, default=str)


@pytest.mark.asyncio
async def test_intelligence_data_round_trips_through_json(secret_repo):
    """The snapshot written to repository_intelligence is JSON-serialisable."""
    result = await IntelligenceEngine().analyze(str(secret_repo))
    payload = json.loads(json.dumps(result.to_dict(), default=str))
    assert payload["secrets"] == result.to_dict()["secrets"]
    assert str(secret_repo) not in json.dumps(payload, default=str)
