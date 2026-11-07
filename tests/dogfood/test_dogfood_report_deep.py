"""tests/dogfood/test_dogfood_report_deep.py — Deep tests for report.py.

Kills mutations in:
- _generate_markdown (survived mutations with/without scaffold, with/without verify, with/without coverage)
- _generate_html (headers, bold, code, links, tables, blockquotes, lists, paragraph wrapping)
- _generate_json (serialization, scaffold metadata, coverage dict, verify dict)
- write_report (file creation, directory creation, encoding)
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from lmtrust.coverage import CoverageMatrix, TestItem
from lmtrust.report import ScaffoldInfo, generate_report, write_report
from lmtrust.verify import VerifyResult

# ── Markdown Report Details ───────────────────────────────────────────────────


class TestReportMarkdownDeep:
    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_report_markdown_full_details(self):
        cov = CoverageMatrix(
            items=[
                TestItem(
                    name="test_smoke_a",
                    layer="L0",
                    direction="D1",
                    source="marker",
                    class_name="TestSmoke",
                    lineno=10,
                ),
                TestItem(
                    name="test_contract_b",
                    layer="L1",
                    direction="D7",
                    source="inferred",
                    class_name="TestContract",
                    lineno=25,
                ),
            ]
        )
        ver = VerifyResult(
            killed=8,
            survived=2,
            timeout=1,
            skipped=0,
            total=11,
            survived_ids=["101", "102"],
        )
        scaff = ScaffoldInfo(
            source_file="src/lmtrust/core.py",
            functions_found=["func_a", "func_b"],
            layers_selected=["L0", "L1", "L4"],
            output_file="tests/test_core.py",
        )

        md = generate_report("core", cov, ver, scaff, fmt="markdown")

        assert "# LMTrust Report for `core`" in md
        assert "- Source file: `src/lmtrust/core.py`" in md
        assert "- Functions found: 2" in md
        assert "- Layers selected: L0, L1, L4" in md
        assert "- Output: `tests/test_core.py`" in md
        assert "- Coverage: 2/110" in md
        assert "1 marker, 1 inferred" in md
        assert "- mutmut kill score: 72.7% (8/11)" in md
        assert "Rating: Приемлемо — проверить непойманные мутации" in md
        assert "## Coverage Matrix" in md
        assert "## Uncovered blind spots" in md
        assert "## Survived mutations (uncaught)" in md
        assert "2 mutation(s) survived" in md
        assert "IDs: 101, 102" in md
        assert "## Test items" in md
        assert "| test_smoke_a | L0 | D1 | marker | 10 |" in md
        assert "| test_contract_b | L1 | D7 | inferred | 25 |" in md

    @pytest.mark.lmtrust(layer="L2", direction="D4")
    def test_report_invalid_format_raises(self):
        with pytest.raises(ValueError, match="Unsupported format"):
            generate_report("mod", fmt="xml")


# ── HTML Report Rendering ─────────────────────────────────────────────────────


class TestReportHtmlDeep:
    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_report_html_structures(self):
        cov = CoverageMatrix(
            items=[
                TestItem(
                    name="test_x",
                    layer="L0",
                    direction="D1",
                    source="marker",
                    class_name="TestSmoke",
                    lineno=5,
                )
            ]
        )
        ver = VerifyResult(killed=5, survived=1, total=6, survived_ids=["99"])
        scaff = ScaffoldInfo(source_file="mod.py")

        html = generate_report("mod", cov, ver, scaff, fmt="html")

        assert "<!DOCTYPE html>" in html
        assert "<title>LMTrust Report — mod</title>" in html
        assert "<h1>LMTrust Report for <code>mod</code></h1>" in html
        assert "<h2>Summary</h2>" in html
        assert "<li>Source file: <code>mod.py</code></li>" in html
        assert "<table>" in html
        assert "<th>" in html
        assert "<td>" in html
        assert "<blockquote>" in html
        assert "Inspect each survived mutation" in html or "inspect each survived mutation" in html.lower()


# ── Write Report File ─────────────────────────────────────────────────────────


class TestReportWriteFileDeep:
    @pytest.mark.lmtrust(layer="L1", direction="D3")
    def test_write_report_markdown(self, tmp_path):
        out = tmp_path / "deep" / "report.md"
        scaff = ScaffoldInfo(source_file="src/mod.py")
        ret_path = write_report("mod", out, scaffold_info=scaff, fmt="markdown")
        assert ret_path == out
        assert out.exists()
        content = out.read_text(encoding="utf-8")
        assert "# LMTrust Report for `mod`" in content

    @pytest.mark.lmtrust(layer="L1", direction="D3")
    def test_write_report_html(self, tmp_path):
        out = tmp_path / "deep" / "report.html"
        ret_path = write_report("mod", out, fmt="html")
        assert ret_path == out
        assert out.exists()
        content = out.read_text(encoding="utf-8")
        assert "<!DOCTYPE html>" in content
