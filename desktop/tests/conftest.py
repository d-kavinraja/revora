"""Shared fixtures for the desktop build-system tests.

The desktop tooling intentionally has no package: scripts are standalone files
invoked by CI. Tests load them by path so they exercise exactly what the
workflows run.
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

DESKTOP_DIR = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = DESKTOP_DIR / "scripts"


def load_script(filename: str):
    path = SCRIPTS_DIR / filename
    module_name = "revora_" + filename.replace("-", "_").removesuffix(".py")
    spec = importlib.util.spec_from_file_location(module_name, path)
    assert spec is not None and spec.loader is not None, f"cannot load {path}"
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="session")
def validate_config():
    return load_script("validate-config.py")


@pytest.fixture(scope="session")
def generate_checksums():
    return load_script("generate-checksums.py")


@pytest.fixture(scope="session")
def verify_build():
    return load_script("verify-build.py")


@pytest.fixture(scope="session")
def stage_artifacts():
    return load_script("stage-artifacts.py")


@pytest.fixture(scope="session")
def prepare_release():
    return load_script("prepare-release.py")
