# test_report.py — LMTrust blind spot tests for report.py
# Layers: L0, L1, L2, L4, L9
# Functions: generate_report, _generate_markdown, _generate_json, write_report

import json

import pytest

from lmtrust.report import generate_report, write_report, ScaffoldInfo
from lmtrust.coverage import CoverageMatrix, TestItem
from lmtrust.verify import VerifyResult


# ── Helpers ──────────────────────────────────────────────────────────────────


def _make_item(
    name="test_foo",
    layer="L0",
    direction="D1",
    source="marker",
    class_name="TestSmoke",
    lineno=10,
):
    """Build a TestItem with sensible defaults."""
    return TestItem(
        name=name,
        layer=layer,
        direction=direction,
        source=source,
        class_name=class_name,
        lineno=lineno,
    )


def _make_coverage(items=None):
    """Build a CoverageMatrix, empty by default."""
    return CoverageMatrix(items=items or [])


def _make_verify(killed=5, survived=1, timeout=0, skipped=0, total=0):
    """Build a VerifyResult with sensible defaults."""
    return VerifyResult(
        killed=killed,
        survived=survived,
        timeout=timeout,
        skipped=skipped,
        total=total,
    )


def _make_scaffold():
    """Build a ScaffoldInfo with all fields populated."""
    return ScaffoldInfo(
        source_file="src/mymod.py",
        functions_found=["foo", "bar"],
        layers_selected=["L0", "L1", "L2"],
        output_file="tests/test_mymod.py",
    )


# ── L0: Smoke ────────────────────────────────────────────────────────────────


class TestSmoke:
    """L0: Does the code run at all?"""

    @pytest.mark.lmtrust(layer="L0", direction="D1")
    def test_generate_report_callable_with_just_module_name(self):
        """generate_report must be callable with only a module name string."""
        result = generate_report("mymodule")
        assert isinstance(result, str)
        assert len(result) > 0
        assert "mymodule" in result

    @pytest.mark.lmtrust(layer="L0", direction="D1")
    def test_write_report_writes_file_to_disk(self, tmp_path):
        """write_report must write a file to disk and return a Path."""
        out = tmp_path / "report.md"
        result = write_report("mymodule", out)
        assert result == out
        assert out.exists()
        content = out.read_text(encoding="utf-8")
        assert len(content) > 0
        assert "mymodule" in content

    @pytest.mark.lmtrust(layer="L0", direction="D1")
    def test_generate_report_json_format_returns_string(self):
        """generate_report with fmt='json' returns a valid JSON string."""
        result = generate_report("mymodule", fmt="json")
        assert isinstance(result, str)
        parsed = json.loads(result)
        assert isinstance(parsed, dict)


# ── L1: Contract ─────────────────────────────────────────────────────────────


class TestContract:
    """L1: Does the output match the documented contract?"""

    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_markdown_contains_lmtrust_header(self):
        """Markdown report must contain '# LMTrust Report' header."""
        md = generate_report("mymodule", fmt="markdown")
        assert "# LMTrust Report" in md

    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_json_has_module_key(self):
        """JSON report must have a 'module' key with the module name."""
        result = generate_report("mymodule", fmt="json")
        data = json.loads(result)
        assert "module" in data
        assert data["module"] == "mymodule"

    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_markdown_contains_summary_section(self):
        """Markdown report must contain a '## Summary' section."""
        md = generate_report("mymodule", fmt="markdown")
        assert "## Summary" in md

    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_markdown_header_contains_module_name_in_backticks(self):
        """Markdown header must contain the module name in backticks."""
        md = generate_report("my_special_module", fmt="markdown")
        assert "`my_special_module`" in md


# ── L2: Boundary ─────────────────────────────────────────────────────────────


class TestEdgeCases:
    """L2: What happens at the edges — no data, partial data?"""

    @pytest.mark.lmtrust(layer="L2", direction="D1")
    def test_empty_report_no_data(self):
        """Report with no coverage, verify, or scaffold must still generate."""
        md = generate_report("empty_module")
        assert isinstance(md, str)
        assert "# LMTrust Report" in md
        assert "## Summary" in md
        # No coverage section when no coverage provided
        assert "## Coverage Matrix" not in md
        # No survived mutations section
        assert "## Survived mutations" not in md

    @pytest.mark.lmtrust(layer="L2", direction="D1")
    def test_report_with_only_coverage(self):
        """Report with only coverage (no verify, no scaffold) must generate."""
        cov = _make_coverage([_make_item(layer="L0", direction="D1")])
        md = generate_report("mod", coverage=cov)
        assert "## Coverage Matrix" in md
        assert "## Summary" in md
        # No scaffold info in summary
        assert "Source file:" not in md
        # No verify info
        assert "kill score" not in md.lower()

    @pytest.mark.lmtrust(layer="L2", direction="D1")
    def test_report_with_only_verify(self):
        """Report with only verify_result (no coverage, no scaffold)."""
        vr = _make_verify(killed=8, survived=2)
        md = generate_report("mod", verify_result=vr)
        assert "## Summary" in md
        assert "mutmut kill score" in md.lower()
        # No coverage section
        assert "## Coverage Matrix" not in md

    @pytest.mark.lmtrust(layer="L2", direction="D1")
    def test_report_with_only_scaffold_info(self):
        """Report with only scaffold_info (no coverage, no verify)."""
        si = _make_scaffold()
        md = generate_report("mod", scaffold_info=si)
        assert "## Summary" in md
        assert "Source file:" in md
        assert "Functions found:" in md
        # No coverage section
        assert "## Coverage Matrix" not in md

    @pytest.mark.lmtrust(layer="L2", direction="D1")
    def test_json_empty_report_has_only_module(self):
        """JSON report with no data must have only the module key."""
        result = generate_report("solo", fmt="json")
        data = json.loads(result)
        assert data == {"module": "solo"}


# ── L4: Adversarial ──────────────────────────────────────────────────────────


class TestAdversarial:
    """L4: What if assumptions are violated? Invalid data, out-of-range values."""

    @pytest.mark.lmtrust(layer="L4", direction="D1")
    def test_coverage_with_invalid_layer_l99(self):
        """Coverage with an item having invalid layer 'L99' must not crash."""
        cov = _make_coverage([_make_item(layer="L99", direction="D1")])
        md = generate_report("mod", coverage=cov)
        assert isinstance(md, str)
        # The item should appear in the test items table
        assert "L99" in md

    @pytest.mark.lmtrust(layer="L4", direction="D1")
    def test_verify_result_kill_score_above_one(self):
        """VerifyResult with kill_score > 1.0 must not crash the report."""
        # killed=10, total=5 → kill_score = 10/5 = 2.0 (> 1.0)
        vr = VerifyResult(killed=10, survived=0, timeout=0, skipped=0, total=5)
        assert vr.kill_score > 1.0
        md = generate_report("mod", verify_result=vr)
        assert isinstance(md, str)
        # Should still render the percentage (200.0%)
        assert "200.0%" in md

    @pytest.mark.lmtrust(layer="L4", direction="D1")
    def test_verify_result_negative_survived(self):
        """VerifyResult with negative survived count must not crash."""
        # survived=-3, killed=5, total=0 → total recalced to 2, score=2.5
        vr = VerifyResult(killed=5, survived=-3, timeout=0, skipped=0, total=0)
        md = generate_report("mod", verify_result=vr)
        assert isinstance(md, str)

    @pytest.mark.lmtrust(layer="L4", direction="D1")
    def test_json_with_invalid_layer_produces_valid_json(self):
        """JSON report with invalid layer 'L99' must produce valid JSON."""
        cov = _make_coverage([_make_item(layer="L99", direction="D1")])
        result = generate_report("mod", coverage=cov, fmt="json")
        data = json.loads(result)
        assert "coverage" in data
        assert data["coverage"]["items"][0]["layer"] == "L99"


# ── L9: Negative Space ───────────────────────────────────────────────────────


class TestNegativeSpace:
    """L9: What should NOT happen? No None text, no nulls, no crashes."""

    @pytest.mark.lmtrust(layer="L9", direction="D3")
    def test_markdown_does_not_contain_none_text(self):
        """Markdown report must not contain literal 'None' anywhere."""
        cov = _make_coverage([_make_item()])
        vr = _make_verify(killed=5, survived=1)
        si = _make_scaffold()
        md = generate_report(
            "mod", coverage=cov, verify_result=vr, scaffold_info=si
        )
        assert "None" not in md

    @pytest.mark.lmtrust(layer="L9", direction="D3")
    def test_json_no_null_required_fields(self):
        """JSON report must not have null values for required fields."""
        cov = _make_coverage([_make_item()])
        vr = _make_verify(killed=5, survived=1)
        si = _make_scaffold()
        result = generate_report(
            "mod",
            coverage=cov,
            verify_result=vr,
            scaffold_info=si,
            fmt="json",
        )
        data = json.loads(result)
        # module must not be null
        assert data["module"] is not None
        # scaffold fields must not be null
        assert data["scaffold"]["source_file"] is not None
        assert data["scaffold"]["functions_found"] is not None
        # verify fields must not be null
        assert data["verify"]["killed"] is not None
        assert data["verify"]["survived_ids"] is not None

    @pytest.mark.lmtrust(layer="L9", direction="D3")
    def test_markdown_empty_coverage_matrix_no_crash(self):
        """Markdown must not crash with an empty CoverageMatrix (no items)."""
        cov = CoverageMatrix()  # empty, default items=[]
        md = generate_report("mod", coverage=cov)
        assert isinstance(md, str)
        assert "## Coverage Matrix" in md
        # Should show 0 coverage
        assert "0/" in md

    @pytest.mark.lmtrust(layer="L9", direction="D3")
    def test_write_report_nested_path_with_existing_dirs(self, tmp_path):
        """write_report must write to a nested path when parent dirs exist."""
        nested = tmp_path / "subdir" / "deep" / "report.md"
        nested.parent.mkdir(parents=True)
        result = write_report("mod", nested)
        assert result == nested
        assert nested.exists()
        assert "mod" in nested.read_text(encoding="utf-8")

    @pytest.mark.lmtrust(layer="L9", direction="D3")
    def test_write_report_creates_missing_parent_dirs(self, tmp_path):
        """После фикса: write_report создаёт недостающие родительские директории."""
        nested = tmp_path / "nonexistent" / "deep" / "report.md"
        result = write_report("mod", nested)
        assert result == nested
        assert nested.exists()
        assert "mod" in nested.read_text(encoding="utf-8")

    @pytest.mark.lmtrust(layer="L9", direction="D3")
    def test_json_empty_coverage_no_null_values(self):
        """JSON with empty coverage must not have null values."""
        cov = CoverageMatrix()
        result = generate_report("mod", coverage=cov, fmt="json")
        data = json.loads(result)
        assert data["coverage"] is not None
        assert data["coverage"]["covered_count"] == 0
        assert data["coverage"]["items"] is not None
        assert data["coverage"]["items"] == []