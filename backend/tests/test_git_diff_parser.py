"""Tests for structured unified-diff parsing (Feature 5)."""

from __future__ import annotations

from app.schemas.git_diff import StructuredDiff
from app.services.git_diff_parser import parse_unified_diff

_SAMPLE = """diff --git a/app/main.py b/app/main.py
index 1111111..2222222 100644
--- a/app/main.py
+++ b/app/main.py
@@ -1,3 +1,4 @@
 import os
+import sys
 print(os.name)
-print("old")
+print("new")
\\ No newline at end of file
diff --git a/logo.png b/logo.png
new file mode 100644
index 0000000..3333333
Binary files /dev/null and b/logo.png differ
"""


def test_parse_empty():
    result = parse_unified_diff("")
    assert isinstance(result, StructuredDiff)
    assert result.files == []


def test_parse_single_file_hunks():
    result = parse_unified_diff(_SAMPLE)
    assert len(result.files) == 2

    py = result.files[0]
    assert py.path == "app/main.py"
    assert py.language == "python"
    assert py.insertions == 2
    assert py.deletions == 1
    assert len(py.hunks) == 1

    hunk = py.hunks[0]
    assert hunk.old_start == 1 and hunk.new_start == 1
    types = [line.type for line in hunk.lines]
    assert "added" in types and "removed" in types and "context" in types
    # Line numbers are tracked for added/removed/context lines.
    added = [line for line in hunk.lines if line.type == "added"]
    assert added[0].new_line_number == 2
    assert added[0].old_line_number is None


def test_parse_binary_placeholder():
    result = parse_unified_diff(_SAMPLE)
    png = result.files[1]
    assert png.path == "logo.png"
    assert png.binary is True
    assert png.status == "binary"
    assert png.hunks == []


def test_oversized_diff_placeholder():
    big = "x" * (600 * 1024)
    result = parse_unified_diff(big)
    assert result.too_large is True
    assert result.truncated is True
    assert result.files == []