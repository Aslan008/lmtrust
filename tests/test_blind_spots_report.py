"""Blind-spot tests for lmtrust.report — generate_report / write_report / ScaffoldInfo.

Covers:
  B11 (LOW):    generate_report(None, ...) — produces '# LMTrust Report for `None`'
  B12 (MEDIUM): _generate_markdown with empty coverage (0 items) — 'Test items' skipped
  L0  smoke:    generate_report('mymodule') basic string
  L1  contract: fmt='json' returns valid JSON
  L1  contract: fmt='html' raises ValueError
  L1  contract: all args (coverage + verify + scaffold) — all sections present
  L2  boundary: fmt='markdown' only coverage — contains 'Coverage Matrix'
  L2  boundary: fmt='json' only verify_result — contains 'verify' key
  L4  adversarial: empty string module
  L9  negative: write_report writes file & returns Path
  L9  negative: write_report creates parent directories
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from lmtrust.report import generate_report, write_report, ScaffoldInfo
from lmtrust.coverage import CoverageMatrix, TestItem
from lmtrust.verify import VerifyResult


# ── Helpers ────────────────────────────────────────────────────────────────────


def _make_coverage() -> CoverageMatrix:
    """CoverageMatrix with one marker item."""
    return CoverageMatrix(
        items=[
            TestItem(
                name="TestSmoke::test_basic",
                layer="L0",
                direction="D1",
                source="marker",
                class_name="TestSmoke",
                lineno=10,
            )
        ]
    )


def _make_verify() -> VerifyResult:
    return VerifyResult(killed=8, survived=2, timeout=0, skipped=0)


def _make_scaffold() -> ScaffoldInfo:
    return ScaffoldInfo(
        source_file="src/mymodule.py",
        functions_found=["foo", "bar"],
        layers_selected=["L0", "L1"],
        output_file="tests/test_mymodule.py",
    )


# ── B11: None module ──────────────────────────────────────────────────────────


class TestNoneModule:
    """B11 (LOW): generate_report(None, ...) works and contains 'None'."""

    def test_none_module_markdown_contains_none(self):
        result = generate_report(None)
        assert isinstance(result, str)
        assert "# LMTrust Report for `None`" in result

    def test_none_module_json_contains_none(self):
        result = generate_report(None, fmt="json")
        data = json.loads(result)
        assert data["module"] is None


# ── B12: Empty coverage skips 'Test items' ────────────────────────────────────


class TestEmptyCoverageSkipsTestItems:
    """B12 (MEDIUM): empty CoverageMatrix (0 items) — 'Test items' NOT in result."""

    def test_empty_coverage_no_test_items_section(self):
        empty_cov = CoverageMatrix(items=[])
        result = generate_report("mymod", coverage=empty_cov, fmt="markdown")
        assert "Test items" not in result
        # Coverage Matrix section should still be present (coverage is truthy)
        assert "Coverage Matrix" in result

    def test_empty_coverage_with_items_shows_test_items(self):
        cov = _make_coverage()
        result = generate_report("mymod", coverage=cov, fmt="markdown")
        assert "Test items" in result


# ── L0: Smoke ─────────────────────────────────────────────────────────────────


class TestSmoke:
    """L0 smoke: basic generate_report call."""

    def test_basic_returns_string_starting_with_header(self):
        result = generate_report("mymodule")
        assert isinstance(result, str)
        assert result.startswith("# LMTrust Report")


# ── L1: Contract ──────────────────────────────────────────────────────────────


class TestContract:
    """L1 contract: format behaviour."""

    def test_json_returns_valid_json(self):
        result = generate_report("mymod", fmt="json")
        assert isinstance(result, str)
        data = json.loads(result)  # must not raise
        assert data["module"] == "mymod"

    def test_html_returns_html_document(self):
        result = generate_report("mymod", fmt="html")
        assert isinstance(result, str)
        assert result.startswith("<!DOCTYPE html>")
        assert "</html>" in result

    def test_all_args_markdown_contains_all_sections(self):
        result = generate_report(
            "mymod",
            coverage=_make_coverage(),
            verify_result=_make_verify(),
            scaffold_info=_make_scaffold(),
            fmt="markdown",
        )
        assert "## Summary" in result
        assert "## Coverage Matrix" in result
        assert "## Test items" in result
        # verify with survived > 0 → survived mutations section
        assert "Survived mutations" in result
        # scaffold info appears in summary
        assert "Source file:" in result
        assert "Functions found:" in result


# ── L2: Boundary ──────────────────────────────────────────────────────────────


class TestBoundary:
    """L2 boundary: single-argument combinations."""

    def test_markdown_only_coverage_contains_coverage_matrix(self):
        result = generate_report(
            "mymod", coverage=_make_coverage(), fmt="markdown"
        )
        assert "Coverage Matrix" in result

    def test_json_only_verify_contains_verify_key(self):
        result = generate_report(
            "mymod", verify_result=_make_verify(), fmt="json"
        )
        data = json.loads(result)
        assert "verify" in data
        assert data["verify"]["killed"] == 8


# ── L4: Adversarial ───────────────────────────────────────────────────────────


class TestAdversarial:
    """L4 adversarial: empty-string module."""

    def test_empty_string_module_markdown(self):
        result = generate_report("")
        assert isinstance(result, str)
        assert "# LMTrust Report for ``" in result

    def test_empty_string_module_json(self):
        result = generate_report("", fmt="json")
        data = json.loads(result)
        assert data["module"] == ""


# ── L9: Negative / write_report ───────────────────────────────────────────────


class TestWriteReport:
    """L9 negative: write_report file I/O behaviour."""

    def test_write_report_writes_file_and_returns_path(self, tmp_path):
        out = tmp_path / "report.md"
        result = write_report("mymod", out)
        assert isinstance(result, Path)
        assert out.exists()
        content = out.read_text(encoding="utf-8")
        assert content.startswith("# LMTrust Report")

    def test_write_report_creates_parent_dirs(self, tmp_path):
        nested = tmp_path / "deep" / "nested" / "dir" / "report.md"
        assert not nested.parent.exists()
        result = write_report("mymod", nested)
        assert isinstance(result, Path)
        assert nested.exists()
        assert nested.parent.exists()

    def test_write_report_json_format(self, tmp_path):
        out = tmp_path / "report.json"
        result = write_report(
            "mymod", out, verify_result=_make_verify(), fmt="json"
        )
        assert isinstance(result, Path)
        data = json.loads(out.read_text(encoding="utf-8"))
        assert data["module"] == "mymod"
        assert "verify" in data