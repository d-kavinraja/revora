#!/usr/bin/env python3
"""Validate the Revora Cloud desktop configuration.

Checks, in order:
  1. The config is valid JSON and an object.
  2. Full JSON Schema validation against desktop/config/pake.schema.json (the
     upstream Pake schema cached at the pinned revision) when `jsonschema` is
     available; focused structural checks otherwise.
  3. Product identity: name/title/identifier/version/URL are the approved
     values, the URL is HTTPS on the Revora host, and safeDomain covers it.
  4. Navigation/session invariants: persistent profile (incognito off),
     restoreLastUrl, newWindow, downloads to the system Downloads folder.
  5. No calendar year appears in authored identity strings.

Exit codes: 0 valid, 1 invalid, 2 unreadable input.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from urllib.parse import urlparse

EXPECTED_IDENTITY = {
    "name": "Revora Cloud",
    "title": "Revora Cloud",
    "identifier": "com.revora.cloud",
    "appVersion": "1.0.0",
    "url": "https://revora-pr.vercel.app/",
}
REVORA_HOST = "revora-pr.vercel.app"
IDENTIFIER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.-]*\.[A-Za-z0-9.-]+$")
YEAR_RE = re.compile(r"(?<!\d)(?:19|20)\d{2}(?!\d)")
FORBIDDEN_URL_HOSTS = {"localhost", "127.0.0.1", "0.0.0.0", "::1"}


def load_json(path: str):
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def _matches_type(value, type_name: str) -> bool:
    if type_name == "boolean":
        return isinstance(value, bool)
    if type_name == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if type_name == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if type_name == "string":
        return isinstance(value, str)
    if type_name == "array":
        return isinstance(value, list)
    if type_name == "object":
        return isinstance(value, dict)
    if type_name == "null":
        return value is None
    return True


def schema_problems(config: dict, schema: dict) -> list[str]:
    """Full draft-07 validation when jsonschema is installed, else focused checks."""
    try:
        import jsonschema
    except ImportError:
        return structural_problems(config, schema)

    validator = jsonschema.Draft7Validator(schema)
    problems = []
    for error in sorted(validator.iter_errors(config), key=lambda e: list(e.path)):
        where = ".".join(str(part) for part in error.path) or "<root>"
        problems.append(f"schema: {where}: {error.message}")
    return problems


def structural_problems(config: dict, schema: dict) -> list[str]:
    """Minimal fallback for environments without jsonschema."""
    problems = []
    properties = schema.get("properties", {})
    if schema.get("additionalProperties") is False:
        for key in config:
            if key not in properties:
                problems.append(f"schema: unknown property {key!r}")
    for key, spec in properties.items():
        if key not in config:
            continue
        expected = spec.get("type")
        types = expected if isinstance(expected, list) else [expected] if expected else []
        if types and not any(_matches_type(config[key], t) for t in types):
            problems.append(
                f"schema: {key!r} is {type(config[key]).__name__}, expected {types}"
            )
        if "enum" in spec and config[key] not in spec["enum"]:
            problems.append(f"schema: {key!r} not in {spec['enum']}")
    return problems


def identity_problems(config: dict) -> list[str]:
    problems = []
    for key, expected in EXPECTED_IDENTITY.items():
        actual = config.get(key)
        if actual != expected:
            problems.append(f"identity: {key} is {actual!r}, expected {expected!r}")

    url = config.get("url")
    if isinstance(url, str):
        parsed = urlparse(url)
        if parsed.scheme != "https":
            problems.append(f"identity: url scheme is {parsed.scheme!r}, expected https")
        if parsed.hostname in FORBIDDEN_URL_HOSTS:
            problems.append("identity: url points at localhost; the desktop shell must load the deployed site")
        if parsed.hostname != REVORA_HOST:
            problems.append(f"identity: url host is {parsed.hostname!r}, expected {REVORA_HOST!r}")

    safe_domains = []
    raw_safe = config.get("safeDomain")
    if isinstance(raw_safe, str):
        safe_domains = [part.strip().lower() for part in raw_safe.split(",") if part.strip()]
    if REVORA_HOST not in safe_domains:
        problems.append(f"identity: safeDomain {safe_domains!r} does not cover {REVORA_HOST!r}")

    identifier = config.get("identifier")
    if isinstance(identifier, str) and not IDENTIFIER_RE.match(identifier):
        problems.append(f"identity: identifier {identifier!r} is not a reverse-DNS name")
    return problems


def behaviour_problems(config: dict) -> list[str]:
    problems = []
    if config.get("incognito") is not False:
        problems.append("behaviour: incognito must be false for a persistent profile")
    if config.get("restoreLastUrl") is not True:
        problems.append("behaviour: restoreLastUrl must be true")
    if config.get("newWindow") is not True:
        problems.append("behaviour: newWindow must be true for auth popups")
    if config.get("downloadDir") != "":
        problems.append("behaviour: downloadDir must be empty (system Downloads)")
    width = config.get("width")
    height = config.get("height")
    min_width = config.get("minWidth")
    min_height = config.get("minHeight")
    for name, value in (("width", width), ("height", height), ("minWidth", min_width), ("minHeight", min_height)):
        if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
            problems.append(f"behaviour: {name} must be a positive integer, got {value!r}")
    if all(isinstance(v, int) for v in (width, height, min_width, min_height)) and (
        min_width > width or min_height > height
    ):
        problems.append("behaviour: minimum window size exceeds the default size")
    return problems


def branding_problems(config: dict) -> list[str]:
    problems = []
    for key in ("name", "title"):
        value = config.get(key)
        if isinstance(value, str) and YEAR_RE.search(value):
            problems.append(f"branding: {key} {value!r} contains a calendar year")
    return problems


def validate(config: dict, schema: dict) -> list[str]:
    return (
        schema_problems(config, schema)
        + identity_problems(config)
        + behaviour_problems(config)
        + branding_problems(config)
    )


def main(argv: list[str] | None = None) -> int:
    here = os.path.dirname(os.path.abspath(__file__))
    desktop_dir = os.path.normpath(os.path.join(here, ".."))
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", default=os.path.join(desktop_dir, "config", "revora-app.json"))
    parser.add_argument("--schema", default=os.path.join(desktop_dir, "config", "pake.schema.json"))
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)

    try:
        config = load_json(args.config)
        schema = load_json(args.schema)
    except (OSError, json.JSONDecodeError) as exc:
        print(f"CONFIG ERROR: cannot read input: {exc}", file=sys.stderr)
        return 2
    if not isinstance(config, dict):
        print("CONFIG ERROR: top-level value must be an object", file=sys.stderr)
        return 1

    problems = validate(config, schema)
    if problems:
        print("CONFIG VALIDATION FAILED:", file=sys.stderr)
        for problem in problems:
            print(f"  - {problem}", file=sys.stderr)
        return 1
    if not args.quiet:
        print(
            "CONFIG VALIDATION PASSED: "
            f"{config.get('name')} {config.get('appVersion')} "
            f"({config.get('identifier')}) -> {config.get('url')}"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
