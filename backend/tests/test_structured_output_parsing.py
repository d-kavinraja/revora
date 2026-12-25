"""Structured model-output parsing safety regressions."""

from app.verification.engine import VerificationEngine


def test_truncated_fenced_json_never_becomes_a_synthetic_finding():
    response = '''```json
{
  "summary": "partial",
  "findings": [
    {"title": "Real issue", "file_path": "src/app.js",
     "line_number": 4, "severity": "HIGH",
     "description": "the response was cut off'''
    findings, parse_ok = VerificationEngine()._parse_findings_checked(response)
    assert findings == []
    assert parse_ok is False


def test_raw_json_object_never_becomes_a_single_finding():
    response = '{"summary": "ok", "findings": [{"title": "Real issue"}]}'
    findings, parse_ok = VerificationEngine()._parse_findings_checked(response)
    assert parse_ok is True
    assert len(findings) == 1
    assert findings[0]["title"] == "Real issue"


def test_valid_fenced_json_extracts_real_findings():
    response = '''```json
{"summary": "review", "findings": [
  {"title": "Bug", "file_path": "app.py", "line_number": 2,
   "severity": "HIGH", "description": "returns the wrong value"}
]}
```'''
    findings, parse_ok = VerificationEngine()._parse_findings_checked(response)
    assert parse_ok is True
    assert len(findings) == 1
    assert findings[0]["file_path"] == "app.py"


def test_markdown_fallback_still_works_for_non_json_markdown():
    response = (
        "### Bug Findings\n"
        "- **Unsafe division**: `app.py` line: 2\n"
        "  Dividing by zero raises an exception.\n"
    )
    findings, parse_ok = VerificationEngine()._parse_findings_checked(response)
    assert parse_ok is True
    assert len(findings) == 1
    assert findings[0]["file_path"] == "app.py"
