"""tests/test_report.py — dogfood tests for report.py."""

import json

import pytest

from lmtrust.coverage import CoverageMatrix, TestItem
from lmtrust.report import ScaffoldInfo, generate_report, write_report
from lmtrust.verify import VerifyResult


# ── Fixtures ─────────────────────────────────────────────────────────────────


@pytest.fixture
def sample_coverage():
    items = [
        TestItem(name="TestSmoke::test_call", layer="L0", direction="D7",
                 source="marker", class_name="TestSmoke", lineno=10),
        TestItem(name="TestAdversarial::test_nan", layer="L4", direction="D1",
                 source="marker", class_name="TestAdversarial", lineno=20),
        TestItem(name="TestState::test_dead", layer="L5", direction="D2",
                 source="inferred", class_name="TestState", lineno=30),
    ]
    return CoverageMatrix(items=items)


@pytest.fixture
def sample_verify_result():
    return VerifyResult(killed=8, survived=2, timeout=0, skipped=0)


@pytest.fixture
def sample_scaffold_info():
    return ScaffoldInfo(
        source_file="src/damage.py",
        functions_found=["calculate_damage", "Enemy.take_damage"],
        layers_selected=["L0", "L1", "L4", "L5", "L9"],
        output_file="tests/test_damage.py",
    )


# ── Markdown report ──────────────────────────────────────────────────────────


class TestGenerateMarkdown:
    def test_contains_module_name(self, sample_coverage, sample_verify_result):
        report = generate_report("damage_module", sample_coverage, sample_verify_result)
        assert "damage_module" in report

    def test_contains_summary_section(self, sample_coverage, sample_verify_result, sample_scaffold_info):
        report = generate_report("damage", sample_coverage, sample_verify_result, sample_scaffold_info)
        assert "## Summary" in report
        assert "Functions found: 2" in report
        assert "kill score" in report.lower()

    def test_contains_coverage_matrix(self, sample_coverage):
        report = generate_report("damage", coverage=sample_coverage)
        assert "## Coverage Matrix" in report
        assert "L0" in report
        assert "D1" in report

    def test_contains_uncovered_blind_spots(self, sample_coverage):
        report = generate_report("damage", coverage=sample_coverage)
        assert "## Uncovered blind spots" in report
        # L0 x D1 is not covered in the fixture
        assert "L0" in report

    def test_contains_survived_mutations(self, sample_verify_result):
        report = generate_report("damage", verify_result=sample_verify_result)
        assert "## Survived mutations" in report
        assert "2" in report

    def test_contains_test_items_table(self, sample_coverage):
        report = generate_report("damage", coverage=sample_coverage)
        assert "## Test items" in report
        assert "TestSmoke::test_call" in report
        assert "marker" in report
        assert "inferred" in report

    def test_empty_report(self):
        report = generate_report("empty")
        assert "empty" in report
        assert "## Summary" in report


# ── JSON report ──────────────────────────────────────────────────────────────


class TestGenerateJson:
    def test_valid_json(self, sample_coverage, sample_verify_result):
        report = generate_report("damage", sample_coverage, sample_verify_result, fmt="json")
        data = json.loads(report)
        assert data["module"] == "damage"

    def test_json_has_coverage(self, sample_coverage):
        report = generate_report("damage", coverage=sample_coverage, fmt="json")
        data = json.loads(report)
        assert "coverage" in data
        assert data["coverage"]["covered_count"] == 3

    def test_json_has_verify(self, sample_verify_result):
        report = generate_report("damage", verify_result=sample_verify_result, fmt="json")
        data = json.loads(report)
        assert "verify" in data
        assert data["verify"]["killed"] == 8
        assert data["verify"]["kill_score"] == 0.8

    def test_json_has_scaffold(self, sample_scaffold_info):
        report = generate_report("damage", scaffold_info=sample_scaffold_info, fmt="json")
        data = json.loads(report)
        assert "scaffold" in data
        assert data["scaffold"]["functions_found"] == ["calculate_damage", "Enemy.take_damage"]


# ── write_report ─────────────────────────────────────────────────────────────


class TestWriteReport:
    def test_writes_to_file(self, tmp_path, sample_coverage):
        output_path = tmp_path / "report.md"
        result_path = write_report("damage", output_path, coverage=sample_coverage)
        assert result_path.exists()
        content = result_path.read_text(encoding="utf-8")
        assert "damage" in content
        assert "## Coverage Matrix" in content

    def test_writes_json_to_file(self, tmp_path, sample_verify_result):
        output_path = tmp_path / "report.json"
        result_path = write_report(
            "damage", output_path, verify_result=sample_verify_result, fmt="json"
        )
        assert result_path.exists()
        data = json.loads(result_path.read_text(encoding="utf-8"))
        assert data["module"] == "damage"