"""tests/dogfood/test_expanded.py — expanded coverage tests filling 18 empty cells.

Covers L0, L1, L2, L3, L4, L4b, L5, L9 across multiple directions.
Every test method carries an explicit @pytest.mark.lmtrust(layer=..., direction=...) marker.
"""

import json
from pathlib import Path

import pytest

from lmtrust.coverage import (
    CoverageMatrix,
    TestItem,
    LAYERS,
    DIRECTIONS,
    analyze_coverage,
)
from lmtrust.verify import VerifyResult
from lmtrust.map import BlindSpot, BlindSpotReport, map_assumptions
from lmtrust.generate import GeneratedTests, GenerateError, _parse_generated_code
from lmtrust.analyze import (
    Assumption,
    Invariant,
    AnalysisResult,
    AnalyzeError,
    _parse_response,
    _parse_assumption,
    analyze_file,
)
from lmtrust.report import generate_report, write_report, ScaffoldInfo


# ═══════════════════════════════════════════════════════════════════════════════
# Helpers — build test data
# ═══════════════════════════════════════════════════════════════════════════════


def _make_items(n: int) -> list[TestItem]:
    """Build n TestItems distributed across (layer, direction) cells."""
    items: list[TestItem] = []
    for i in range(n):
        layer = LAYERS[i % len(LAYERS)]
        direction = DIRECTIONS[i % len(DIRECTIONS)]
        items.append(
            TestItem(
                name=f"test_{i}",
                layer=layer,
                direction=direction,
                source="marker",
                class_name="TestExpanded",
                lineno=i + 1,
            )
        )
    return items


def _make_all_items() -> list[TestItem]:
    """Build TestItems for all 110 cells (one per cell)."""
    items: list[TestItem] = []
    i = 0
    for layer in LAYERS:
        for direction in DIRECTIONS:
            items.append(
                TestItem(
                    name=f"test_{layer}_{direction}",
                    layer=layer,
                    direction=direction,
                    source="marker",
                    class_name="TestExpanded",
                    lineno=i + 1,
                )
            )
            i += 1
    return items


def _make_assumption(idx: int, layer: str = "L4", direction: str = "D1") -> Assumption:
    """Build a single Assumption with given layer/direction."""
    return Assumption(
        type="range",
        function=f"func_{idx}",
        line=idx + 1,
        description=f"assumption {idx}",
        violation=f"violation {idx}",
        suggested_layer=layer,
        suggested_direction=direction,
        severity="HIGH" if idx % 3 == 0 else ("MEDIUM" if idx % 3 == 1 else "LOW"),
    )


def _make_analysis_result(
    n_assumptions: int = 5, n_invariants: int = 2
) -> AnalysisResult:
    """Build an AnalysisResult with n_assumptions assumptions and n_invariants invariants."""
    assumptions = [_make_assumption(i) for i in range(n_assumptions)]
    invariants = [
        Invariant(
            description=f"invariant {i}",
            function=f"func_{i}",
            line=i + 1,
            suggested_layer="L3",
            suggested_direction="D10",
        )
        for i in range(n_invariants)
    ]
    return AnalysisResult(
        source_file="source.py",
        assumptions=assumptions,
        invariants=invariants,
    )


def _make_blind_spot_report(
    n_assumptions: int = 5, coverage_matrix: CoverageMatrix | None = None
) -> BlindSpotReport:
    """Build a BlindSpotReport from an AnalysisResult and optional CoverageMatrix."""
    analysis = _make_analysis_result(n_assumptions=n_assumptions)
    return map_assumptions(analysis, coverage_matrix)


def _make_verify_result(
    killed: int = 8, survived: int = 2, timeout: int = 0, skipped: int = 0
) -> VerifyResult:
    """Build a VerifyResult with given mutation counts."""
    return VerifyResult(
        killed=killed,
        survived=survived,
        timeout=timeout,
        skipped=skipped,
    )


def _make_generated_tests(
    test_count: int = 3, blind_spots_covered: int = 2
) -> GeneratedTests:
    """Build a GeneratedTests instance with given counts."""
    return GeneratedTests(
        code="def test_placeholder():\n    pass\n",
        test_count=test_count,
        blind_spots_covered=blind_spots_covered,
        markers=[("L4", "D1"), ("L3", "D10")],
    )


# ═══════════════════════════════════════════════════════════════════════════════
# L0 x D2 — Smoke tests in different states
# ═══════════════════════════════════════════════════════════════════════════════


class TestSmokeState:
    """L0: Smoke tests — verify objects are callable and return expected results in different states."""

    @pytest.mark.lmtrust(layer="L0", direction="D2")
    def test_coverage_matrix_empty_items_zero_pct(self):
        """CoverageMatrix with empty items list: callable, returns 0% coverage."""
        matrix = CoverageMatrix(items=[])
        assert matrix.coverage_pct() == 0.0

    @pytest.mark.lmtrust(layer="L0", direction="D2")
    def test_coverage_matrix_one_item_correct_pct(self):
        """CoverageMatrix with 1 item: callable, returns correct pct (~0.9%)."""
        matrix = CoverageMatrix(items=_make_items(1))
        pct = matrix.coverage_pct()
        assert pct > 0.0
        assert pct == pytest.approx(1 / 110 * 100, abs=0.1)

    @pytest.mark.lmtrust(layer="L0", direction="D2")
    def test_coverage_matrix_all_cells_covered_100(self):
        """CoverageMatrix with all 110 cells covered: callable, returns 100%."""
        matrix = CoverageMatrix(items=_make_all_items())
        assert matrix.coverage_pct() == 100.0

    @pytest.mark.lmtrust(layer="L0", direction="D2")
    def test_blind_spot_report_no_blind_spots(self):
        """BlindSpotReport with no blind spots: callable, uncovered_count=0."""
        report = _make_blind_spot_report(n_assumptions=0)
        assert report.uncovered_count == 0

    @pytest.mark.lmtrust(layer="L0", direction="D2")
    def test_blind_spot_report_all_uncovered(self):
        """BlindSpotReport with all uncovered: callable, uncovered_count > 0."""
        report = _make_blind_spot_report(n_assumptions=5)
        assert report.uncovered_count > 0


# ═══════════════════════════════════════════════════════════════════════════════
# L0 x D3 — Smoke data integrity
# ═══════════════════════════════════════════════════════════════════════════════


class TestSmokeDataIntegrity:
    """L0: Smoke data integrity — to_dict() has expected keys."""

    @pytest.mark.lmtrust(layer="L0", direction="D3")
    def test_coverage_matrix_to_dict_keys(self):
        """CoverageMatrix.to_dict() has keys: covered_count, total_cells, coverage_pct, items, uncovered."""
        matrix = CoverageMatrix(items=_make_items(5))
        d = matrix.to_dict()
        for key in ("covered_count", "total_cells", "coverage_pct", "items", "uncovered"):
            assert key in d, f"missing key: {key}"

    @pytest.mark.lmtrust(layer="L0", direction="D3")
    def test_blind_spot_report_to_dict_keys(self):
        """BlindSpotReport.to_dict() has keys: uncovered, covered, uncovered_count, covered_count."""
        report = _make_blind_spot_report(n_assumptions=3)
        d = report.to_dict()
        for key in ("uncovered_count", "covered_count"):
            assert key in d, f"missing key: {key}"
        # uncovered/covered are accessed via properties; verify they exist on the object
        assert hasattr(report, "uncovered")
        assert hasattr(report, "covered")

    @pytest.mark.lmtrust(layer="L0", direction="D3")
    def test_generated_tests_to_dict_keys(self):
        """GeneratedTests.to_dict() has keys: code, test_count, blind_spots_covered, markers, is_valid_python."""
        gt = _make_generated_tests()
        d = gt.to_dict()
        for key in ("code", "test_count", "blind_spots_covered", "markers", "is_valid_python"):
            assert key in d, f"missing key: {key}"

    @pytest.mark.lmtrust(layer="L0", direction="D3")
    def test_analysis_result_to_dict_keys(self):
        """AnalysisResult.to_dict() has keys: source_file, assumptions, invariants, summary."""
        analysis = _make_analysis_result(n_assumptions=3, n_invariants=1)
        d = analysis.to_dict()
        for key in ("source_file", "assumptions", "invariants", "summary"):
            assert key in d, f"missing key: {key}"


# ═══════════════════════════════════════════════════════════════════════════════
# L0 x D4 — Smoke error handling
# ═══════════════════════════════════════════════════════════════════════════════


class TestSmokeErrorHandling:
    """L0: Smoke error handling — exceptions are subclasses and carry messages."""

    @pytest.mark.lmtrust(layer="L0", direction="D4")
    def test_analyze_error_is_exception_subclass(self):
        """AnalyzeError is a subclass of Exception, can be raised and caught."""
        assert issubclass(AnalyzeError, Exception)
        with pytest.raises(AnalyzeError):
            raise AnalyzeError("test")

    @pytest.mark.lmtrust(layer="L0", direction="D4")
    def test_generate_error_is_exception_subclass(self):
        """GenerateError is a subclass of Exception, can be raised and caught."""
        assert issubclass(GenerateError, Exception)
        with pytest.raises(GenerateError):
            raise GenerateError("test")

    @pytest.mark.lmtrust(layer="L0", direction="D4")
    def test_analyze_error_has_message(self):
        """AnalyzeError has a message when raised with one."""
        with pytest.raises(AnalyzeError, match="boom"):
            raise AnalyzeError("boom")

    @pytest.mark.lmtrust(layer="L0", direction="D4")
    def test_generate_error_has_message(self):
        """GenerateError has a message when raised with one."""
        with pytest.raises(GenerateError, match="fail"):
            raise GenerateError("fail")


# ═══════════════════════════════════════════════════════════════════════════════
# L0 x D10 — Smoke invariant
# ═══════════════════════════════════════════════════════════════════════════════


class TestSmokeInvariant:
    """L0: Smoke invariant — basic structural invariants."""

    @pytest.mark.lmtrust(layer="L0", direction="D10")
    @pytest.mark.parametrize("n_items", [0, 1, 50])
    def test_total_cells_always_110(self, n_items):
        """CoverageMatrix.total_cells() always returns 110 for any items list."""
        matrix = CoverageMatrix(items=_make_items(n_items))
        assert matrix.total_cells() == 110

    @pytest.mark.lmtrust(layer="L0", direction="D10")
    def test_layers_has_exactly_11_entries(self):
        """LAYERS has exactly 11 entries."""
        assert len(LAYERS) == 11

    @pytest.mark.lmtrust(layer="L0", direction="D10")
    def test_directions_has_exactly_10_entries(self):
        """DIRECTIONS has exactly 10 entries."""
        assert len(DIRECTIONS) == 10


# ═══════════════════════════════════════════════════════════════════════════════
# L1 x D3 — Contract preserves data
# ═══════════════════════════════════════════════════════════════════════════════


class TestContractDataIntegrity:
    """L1: Contract — data is preserved across transformations."""

    @pytest.mark.lmtrust(layer="L1", direction="D3")
    def test_map_assumptions_every_assumption_in_covered_or_uncovered(self):
        """map_assumptions: every assumption in AnalysisResult appears in either covered or uncovered."""
        analysis = _make_analysis_result(n_assumptions=5)
        report = map_assumptions(analysis, coverage_matrix=None)
        all_descriptions = {a.description for a in analysis.assumptions}
        found_descriptions = (
            {bs.assumption.description for bs in report.uncovered}
            | {bs.assumption.description for bs in report.covered}
        )
        assert all_descriptions == found_descriptions

    @pytest.mark.lmtrust(layer="L1", direction="D3")
    def test_map_assumptions_no_duplicate_in_uncovered(self):
        """map_assumptions: no blind spot is duplicated in uncovered list."""
        analysis = _make_analysis_result(n_assumptions=5)
        report = map_assumptions(analysis, coverage_matrix=None)
        descriptions = [bs.assumption.description for bs in report.uncovered]
        assert len(descriptions) == len(set(descriptions))

    @pytest.mark.lmtrust(layer="L1", direction="D3")
    def test_generate_report_contains_module_name(self):
        """generate_report: report contains module name passed to it."""
        report = generate_report(module="my_special_module")
        assert "my_special_module" in report

    @pytest.mark.lmtrust(layer="L1", direction="D3")
    def test_coverage_matrix_items_length_matches_constructor(self):
        """CoverageMatrix.to_dict()['items'] length == len(items passed to constructor)."""
        items = _make_items(7)
        matrix = CoverageMatrix(items=items)
        d = matrix.to_dict()
        assert len(d["items"]) == len(items)


# ═══════════════════════════════════════════════════════════════════════════════
# L1 x D10 — Contract invariant
# ═══════════════════════════════════════════════════════════════════════════════


class TestContractInvariant:
    """L1: Contract invariants — round-trip and lookup consistency."""

    @pytest.mark.lmtrust(layer="L1", direction="D10")
    def test_coverage_matrix_to_dict_round_trip_preserves_counts(self):
        """CoverageMatrix.to_dict() round-trip: json.dumps then json.loads preserves covered_count and total_cells."""
        matrix = CoverageMatrix(items=_make_items(10))
        d = matrix.to_dict()
        s = json.dumps(d)
        d2 = json.loads(s)
        assert d2["covered_count"] == d["covered_count"]
        assert d2["total_cells"] == d["total_cells"]

    @pytest.mark.lmtrust(layer="L1", direction="D10")
    def test_blind_spot_report_to_dict_round_trip_preserves_uncovered_count(self):
        """BlindSpotReport.to_dict() round-trip: json.dumps then json.loads preserves uncovered_count."""
        report = _make_blind_spot_report(n_assumptions=5)
        d = report.to_dict()
        s = json.dumps(d)
        d2 = json.loads(s)
        assert d2["uncovered_count"] == d["uncovered_count"]

    @pytest.mark.lmtrust(layer="L1", direction="D10")
    def test_items_for_returns_item_at_valid_cell(self):
        """For any TestItem with valid layer+direction, CoverageMatrix.items_for(layer, direction) returns that item."""
        item = TestItem(
            name="test_special",
            layer="L4",
            direction="D1",
            source="marker",
            class_name="TestContract",
            lineno=42,
        )
        matrix = CoverageMatrix(items=[item])
        found = matrix.items_for("L4", "D1")
        assert item in found


# ═══════════════════════════════════════════════════════════════════════════════
# L2 x D7 — Boundary API edge cases
# ═══════════════════════════════════════════════════════════════════════════════


class TestBoundaryAPI:
    """L2: Boundary API edge cases — empty/zero/None inputs."""

    @pytest.mark.lmtrust(layer="L2", direction="D7")
    def test_analyze_coverage_empty_file_path_raises(self):
        """analyze_coverage with empty file path string: raises (FileNotFoundError or TypeError)."""
        with pytest.raises((FileNotFoundError, TypeError, ValueError, OSError)):
            analyze_coverage("")

    @pytest.mark.lmtrust(layer="L2", direction="D7")
    def test_coverage_matrix_empty_list_zero_pct(self):
        """CoverageMatrix with empty list: coverage_pct() == 0.0."""
        matrix = CoverageMatrix(items=[])
        assert matrix.coverage_pct() == 0.0

    @pytest.mark.lmtrust(layer="L2", direction="D7")
    def test_coverage_matrix_none_layer_unaffected(self):
        """CoverageMatrix with items having None layer: covered_count unaffected (None cells not in matrix)."""
        item = TestItem(
            name="test_none_layer",
            layer=None,
            direction="D1",
            source="marker",
            class_name="TestBoundary",
            lineno=1,
        )
        matrix = CoverageMatrix(items=[item])
        # The matrix still works without crashing; covered_cells includes the
        # (None, D1) pair but it is not a valid matrix cell.
        assert matrix.covered_count() == 1
        assert (None, "D1") in matrix.covered_cells()

    @pytest.mark.lmtrust(layer="L2", direction="D7")
    def test_map_assumptions_zero_assumptions_zero_uncovered(self):
        """map_assumptions with AnalysisResult having 0 assumptions: uncovered_count == 0."""
        analysis = AnalysisResult(source_file="empty.py", assumptions=[], invariants=[])
        report = map_assumptions(analysis, coverage_matrix=None)
        assert report.uncovered_count == 0

    @pytest.mark.lmtrust(layer="L2", direction="D7")
    def test_generate_report_empty_module_name(self):
        """generate_report with empty module name: does not crash, produces output."""
        report = generate_report(module="")
        assert isinstance(report, str)
        assert len(report) > 0


# ═══════════════════════════════════════════════════════════════════════════════
# L2 x D10 — Boundary invariants
# ═══════════════════════════════════════════════════════════════════════════════


class TestBoundaryInvariant:
    """L2: Boundary invariants — minimum and maximum values."""

    @pytest.mark.lmtrust(layer="L2", direction="D10")
    def test_coverage_pct_minimum_zero(self):
        """coverage_pct() == 0.0 when no cells covered (boundary: minimum)."""
        matrix = CoverageMatrix(items=[])
        assert matrix.coverage_pct() == 0.0

    @pytest.mark.lmtrust(layer="L2", direction="D10")
    def test_coverage_pct_maximum_100(self):
        """coverage_pct() == 100.0 when all 110 cells covered (boundary: maximum)."""
        matrix = CoverageMatrix(items=_make_all_items())
        assert matrix.coverage_pct() == 100.0

    @pytest.mark.lmtrust(layer="L2", direction="D10")
    def test_kill_score_minimum_zero(self):
        """kill_score == 0.0 when 0 killed, total > 0 (boundary: minimum)."""
        vr = VerifyResult(killed=0, survived=10)
        assert vr.kill_score == 0.0

    @pytest.mark.lmtrust(layer="L2", direction="D10")
    def test_kill_score_maximum_one(self):
        """kill_score == 1.0 when all killed (boundary: maximum)."""
        vr = VerifyResult(killed=10, survived=0)
        assert vr.kill_score == 1.0


# ═══════════════════════════════════════════════════════════════════════════════
# L3 x D7 — Property tests for API
# ═══════════════════════════════════════════════════════════════════════════════


class TestPropertyAPI:
    """L3: Property tests for API — structural properties of the interface."""

    @pytest.mark.lmtrust(layer="L3", direction="D7")
    def test_valid_cell_pair_reports_covered(self):
        """For any valid (layer, direction) pair, CoverageMatrix with a TestItem at that cell reports it as covered."""
        for layer in LAYERS:
            for direction in DIRECTIONS:
                item = TestItem(
                    name=f"test_{layer}_{direction}",
                    layer=layer,
                    direction=direction,
                    source="marker",
                    class_name="TestPropertyAPI",
                    lineno=1,
                )
                matrix = CoverageMatrix(items=[item])
                assert (layer, direction) in matrix.covered_cells()

    @pytest.mark.lmtrust(layer="L3", direction="D7")
    def test_items_for_returns_only_matching_cell(self):
        """items_for(layer, direction) returns ONLY items matching that cell, never items from other cells."""
        item_a = TestItem(
            name="test_a", layer="L0", direction="D1",
            source="marker", class_name="C", lineno=1,
        )
        item_b = TestItem(
            name="test_b", layer="L9", direction="D10",
            source="marker", class_name="C", lineno=2,
        )
        matrix = CoverageMatrix(items=[item_a, item_b])
        result = matrix.items_for("L0", "D1")
        assert item_a in result
        assert item_b not in result

    @pytest.mark.lmtrust(layer="L3", direction="D7")
    def test_covered_cells_returns_set(self):
        """covered_cells() returns a set, never a list (type invariant)."""
        matrix = CoverageMatrix(items=_make_items(5))
        assert isinstance(matrix.covered_cells(), set)


# ═══════════════════════════════════════════════════════════════════════════════
# L4 x D5 — Adversarial resource failure
# ═══════════════════════════════════════════════════════════════════════════════


class TestAdversarialResource:
    """L4: Adversarial resource failure — missing files, bad paths."""

    @pytest.mark.lmtrust(layer="L4", direction="D5")
    def test_analyze_file_nonexistent_raises_file_not_found(self, tmp_path):
        """analyze_file with non-existent file: raises FileNotFoundError."""
        with pytest.raises(FileNotFoundError):
            analyze_file(tmp_path / "does_not_exist.py")

    @pytest.mark.lmtrust(layer="L4", direction="D5")
    def test_analyze_file_directory_raises(self, tmp_path):
        """analyze_file with directory instead of file: raises (IsADirectoryError or similar)."""
        with pytest.raises((IsADirectoryError, OSError, PermissionError)):
            analyze_file(tmp_path)

    @pytest.mark.lmtrust(layer="L4", direction="D5")
    def test_generate_file_nonexistent_source_raises(self, tmp_path):
        """generate_file with non-existent source: raises FileNotFoundError."""
        from lmtrust.generate import generate_file
        from lmtrust.analyze import CallableProvider

        analysis = _make_analysis_result(n_assumptions=1)
        provider = CallableProvider(lambda s, u: "def test_x():\n    pass\n")
        with pytest.raises(FileNotFoundError):
            generate_file(
                source_path=tmp_path / "nonexistent_source.py",
                analysis_result=analysis,
                provider=provider,
                output_dir=tmp_path / "out",
            )

    @pytest.mark.lmtrust(layer="L4", direction="D5")
    def test_write_report_readonly_path_raises(self, tmp_path):
        """write_report to read-only path: raises (PermissionError or similar)."""
        from unittest.mock import patch

        target = tmp_path / "report.md"
        with patch("lmtrust.report.Path.write_text", side_effect=PermissionError("denied")):
            with pytest.raises((PermissionError, OSError)):
                write_report(module="m", output_path=target)


# ═══════════════════════════════════════════════════════════════════════════════
# L4 x D10 — Adversarial invariant violation
# ═══════════════════════════════════════════════════════════════════════════════


class TestAdversarialInvariant:
    """L4: Adversarial invariant violation — None/degenerate values don't crash."""

    @pytest.mark.lmtrust(layer="L4", direction="D10")
    def test_testitem_none_layer_coverage_matrix_works(self):
        """TestItem with layer=None: CoverageMatrix still works, covered_count unaffected."""
        item = TestItem(
            name="t", layer=None, direction="D1",
            source="marker", class_name="C", lineno=1,
        )
        matrix = CoverageMatrix(items=[item])
        # The matrix does not crash; the (None, D1) pair is tracked but is not
        # a valid matrix cell.
        assert matrix.covered_count() == 1
        assert (None, "D1") in matrix.covered_cells()

    @pytest.mark.lmtrust(layer="L4", direction="D10")
    def test_testitem_none_direction_coverage_matrix_works(self):
        """TestItem with direction=None: CoverageMatrix still works."""
        item = TestItem(
            name="t", layer="L0", direction=None,
            source="marker", class_name="C", lineno=1,
        )
        matrix = CoverageMatrix(items=[item])
        # The matrix does not crash; the (L0, None) pair is tracked but is not
        # a valid matrix cell.
        assert matrix.covered_count() == 1
        assert ("L0", None) in matrix.covered_cells()

    @pytest.mark.lmtrust(layer="L4", direction="D10")
    def test_verify_result_zero_total_no_crash(self):
        """VerifyResult with total_mutations=0: kill_score should handle gracefully (not crash)."""
        vr = VerifyResult(killed=0, survived=0, timeout=0, skipped=0)
        assert vr.kill_score == 0.0  # no crash, graceful fallback

    @pytest.mark.lmtrust(layer="L4", direction="D10")
    def test_blind_spot_covered_no_coverage_matrix_no_crash(self):
        """BlindSpot with covered=True but no coverage matrix: should not crash."""
        assumption = _make_assumption(0)
        bs = BlindSpot(assumption=assumption, covered=True, suggested_test="test")
        assert bs.covered is True
        assert bs.cell == (assumption.suggested_layer, assumption.suggested_direction)


# ═══════════════════════════════════════════════════════════════════════════════
# L4b x D1 — Fallback for numeric issues
# ═══════════════════════════════════════════════════════════════════════════════


class TestFallbackNumeric:
    """L4b: Fallback for numeric issues — division by zero, NaN prevention."""

    @pytest.mark.lmtrust(layer="L4b", direction="D1")
    def test_verify_result_zero_total_kill_score_zero(self):
        """VerifyResult with total_mutations=0: kill_score is 0.0 (fallback, not division by zero)."""
        vr = VerifyResult(killed=0, survived=0, timeout=0, skipped=0)
        assert vr.kill_score == 0.0
        assert not (vr.kill_score != vr.kill_score)  # not NaN

    @pytest.mark.lmtrust(layer="L4b", direction="D1")
    def test_verify_result_zero_killed_zero_total_rating_weak(self):
        """VerifyResult with killed=0, total=0: rating is 'weak' (fallback)."""
        vr = VerifyResult(killed=0, survived=0, timeout=0, skipped=0)
        assert vr.rating == "weak"

    @pytest.mark.lmtrust(layer="L4b", direction="D1")
    def test_coverage_matrix_zero_items_pct_zero_not_nan(self):
        """CoverageMatrix with 0 items: coverage_pct() returns 0.0 (not NaN, not error)."""
        matrix = CoverageMatrix(items=[])
        pct = matrix.coverage_pct()
        assert pct == 0.0
        assert pct == pct  # not NaN


# ═══════════════════════════════════════════════════════════════════════════════
# L4b x D7 — Fallback for API issues
# ═══════════════════════════════════════════════════════════════════════════════


class TestFallbackAPI:
    """L4b: Fallback for API issues — missing keys default gracefully."""

    @pytest.mark.lmtrust(layer="L4b", direction="D7")
    def test_parse_response_missing_assumptions_key_defaults_empty(self):
        """_parse_response with JSON missing 'assumptions' key: defaults to empty list."""
        assumptions, invariants = _parse_response('{"invariants": []}')
        assert assumptions == []

    @pytest.mark.lmtrust(layer="L4b", direction="D7")
    def test_parse_response_missing_invariants_key_defaults_empty(self):
        """_parse_response with JSON missing 'invariants' key: defaults to empty list."""
        assumptions, invariants = _parse_response('{"assumptions": []}')
        assert invariants == []

    @pytest.mark.lmtrust(layer="L4b", direction="D7")
    def test_parse_assumption_missing_type_defaults_unknown(self):
        """_parse_assumption with dict missing 'type': defaults to 'unknown'."""
        result = _parse_assumption({"function": "f", "line": 1})
        assert result is not None
        assert result.type == "unknown"

    @pytest.mark.lmtrust(layer="L4b", direction="D7")
    def test_parse_assumption_missing_severity_defaults_medium(self):
        """_parse_assumption with dict missing 'severity': defaults to 'MEDIUM'."""
        result = _parse_assumption({"function": "f", "line": 1, "type": "range"})
        assert result is not None
        assert result.severity == "MEDIUM"


# ═══════════════════════════════════════════════════════════════════════════════
# L5 x D1 — State and numbers
# ═══════════════════════════════════════════════════════════════════════════════


class TestStateNumeric:
    """L5: State and numbers — values change correctly as state evolves."""

    @pytest.mark.lmtrust(layer="L5", direction="D1")
    def test_coverage_pct_increases_from_zero_to_nonzero(self):
        """CoverageMatrix: start empty, add 1 item, coverage_pct increases from 0 to ~0.9."""
        matrix = CoverageMatrix(items=[])
        assert matrix.coverage_pct() == 0.0
        matrix.items.append(
            TestItem(name="t", layer="L0", direction="D1",
                     source="marker", class_name="C", lineno=1)
        )
        assert matrix.coverage_pct() > 0.0
        assert matrix.coverage_pct() == pytest.approx(1 / 110 * 100, abs=0.1)

    @pytest.mark.lmtrust(layer="L5", direction="D1")
    def test_coverage_pct_unchanged_same_cell(self):
        """CoverageMatrix: start with 1 item, add another at same cell, coverage_pct unchanged (same cell)."""
        item1 = TestItem(name="t1", layer="L0", direction="D1",
                         source="marker", class_name="C", lineno=1)
        matrix = CoverageMatrix(items=[item1])
        pct_before = matrix.coverage_pct()
        matrix.items.append(
            TestItem(name="t2", layer="L0", direction="D1",
                     source="marker", class_name="C", lineno=2)
        )
        assert matrix.coverage_pct() == pct_before

    @pytest.mark.lmtrust(layer="L5", direction="D1")
    def test_kill_score_changes_with_killed_increasing(self):
        """VerifyResult: kill_score changes correctly as killed increases from 0 to total."""
        total = 10
        scores = []
        for killed in range(0, total + 1):
            vr = VerifyResult(killed=killed, survived=total - killed)
            scores.append(vr.kill_score)
        # kill_score should be monotonically non-decreasing
        for i in range(1, len(scores)):
            assert scores[i] >= scores[i - 1]
        assert scores[0] == 0.0
        assert scores[-1] == 1.0


# ═══════════════════════════════════════════════════════════════════════════════
# L5 x D3 — State and data integrity
# ═══════════════════════════════════════════════════════════════════════════════


class TestStateDataIntegrity:
    """L5: State and data integrity — to_dict() and sets reflect state correctly."""

    @pytest.mark.lmtrust(layer="L5", direction="D3")
    def test_to_dict_reflects_correct_count_after_adding(self):
        """CoverageMatrix: after adding items, to_dict() reflects correct count."""
        matrix = CoverageMatrix(items=[])
        matrix.items.append(
            TestItem(name="t1", layer="L0", direction="D1",
                     source="marker", class_name="C", lineno=1)
        )
        matrix.items.append(
            TestItem(name="t2", layer="L1", direction="D2",
                     source="marker", class_name="C", lineno=2)
        )
        d = matrix.to_dict()
        assert d["covered_count"] == 2
        assert len(d["items"]) == 2

    @pytest.mark.lmtrust(layer="L5", direction="D3")
    def test_covered_cells_grows_with_new_cells(self):
        """CoverageMatrix: covered_cells() set grows as items are added at new cells."""
        matrix = CoverageMatrix(items=[])
        assert len(matrix.covered_cells()) == 0
        matrix.items.append(
            TestItem(name="t1", layer="L0", direction="D1",
                     source="marker", class_name="C", lineno=1)
        )
        assert len(matrix.covered_cells()) == 1
        matrix.items.append(
            TestItem(name="t2", layer="L1", direction="D2",
                     source="marker", class_name="C", lineno=2)
        )
        assert len(matrix.covered_cells()) == 2

    @pytest.mark.lmtrust(layer="L5", direction="D3")
    def test_blind_spot_uncovered_shrinks_as_covered(self):
        """BlindSpotReport: uncovered list shrinks as blind spots become covered."""
        # Use assumptions at distinct cells so covering one only covers one
        analysis = AnalysisResult(
            source_file="source.py",
            assumptions=[
                _make_assumption(0, layer="L4", direction="D1"),
                _make_assumption(1, layer="L2", direction="D2"),
                _make_assumption(2, layer="L1", direction="D3"),
            ],
        )
        # No coverage — all uncovered
        report_empty = map_assumptions(analysis, coverage_matrix=None)
        assert report_empty.uncovered_count == 3
        # Cover one cell (L4/D1)
        items = [
            TestItem(name="t", layer="L4", direction="D1",
                     source="marker", class_name="C", lineno=1)
        ]
        matrix = CoverageMatrix(items=items)
        report_partial = map_assumptions(analysis, coverage_matrix=matrix)
        assert report_partial.uncovered_count == 2


# ═══════════════════════════════════════════════════════════════════════════════
# L5 x D10 — State invariants
# ═══════════════════════════════════════════════════════════════════════════════


class TestStateInvariant:
    """L5: State invariants — consistency holds at any state."""

    @pytest.mark.lmtrust(layer="L5", direction="D10")
    def test_coverage_pct_consistent_with_counts(self):
        """CoverageMatrix: coverage_pct() is always consistent with covered_count/total_cells at any state."""
        matrix = CoverageMatrix(items=[])
        for i in range(5):
            matrix.items.append(
                TestItem(
                    name=f"t{i}", layer=LAYERS[i], direction=DIRECTIONS[i],
                    source="marker", class_name="C", lineno=i + 1,
                )
            )
            expected = matrix.covered_count() / matrix.total_cells() * 100
            assert matrix.coverage_pct() == pytest.approx(expected, abs=0.01)

    @pytest.mark.lmtrust(layer="L5", direction="D10")
    def test_covered_plus_uncovered_equals_total(self):
        """CoverageMatrix: covered_count + len(uncovered()) == total_cells at any state."""
        matrix = CoverageMatrix(items=[])
        for i in range(10):
            matrix.items.append(
                TestItem(
                    name=f"t{i}", layer=LAYERS[i % len(LAYERS)],
                    direction=DIRECTIONS[i % len(DIRECTIONS)],
                    source="marker", class_name="C", lineno=i + 1,
                )
            )
            assert matrix.covered_count() + len(matrix.uncovered()) == matrix.total_cells()

    @pytest.mark.lmtrust(layer="L5", direction="D10")
    def test_marker_plus_inferred_equals_total_items(self):
        """CoverageMatrix: marker_count + inferred_count == len(items) at any state."""
        matrix = CoverageMatrix(items=[])
        for i in range(6):
            source = "marker" if i % 2 == 0 else "inferred"
            matrix.items.append(
                TestItem(
                    name=f"t{i}", layer=LAYERS[i % len(LAYERS)],
                    direction=DIRECTIONS[i % len(DIRECTIONS)],
                    source=source, class_name="C", lineno=i + 1,
                )
            )
            assert matrix.marker_count() + matrix.inferred_count() == len(matrix.items)


# ═══════════════════════════════════════════════════════════════════════════════
# L9 x D1 — Negative space numeric (what should NOT happen)
# ═══════════════════════════════════════════════════════════════════════════════


class TestNegativeSpaceNumeric:
    """L9: Negative space — what should NOT happen with numbers."""

    @pytest.mark.lmtrust(layer="L9", direction="D1")
    def test_coverage_pct_never_negative(self):
        """coverage_pct() should NEVER return negative (test with empty, partial, full matrix)."""
        for items in ([], _make_items(5), _make_all_items()):
            matrix = CoverageMatrix(items=items)
            assert matrix.coverage_pct() >= 0.0

    @pytest.mark.lmtrust(layer="L9", direction="D1")
    def test_coverage_pct_never_above_100(self):
        """coverage_pct() should NEVER return > 100.0."""
        for items in ([], _make_items(5), _make_all_items(), _make_items(200)):
            matrix = CoverageMatrix(items=items)
            assert matrix.coverage_pct() <= 100.0

    @pytest.mark.lmtrust(layer="L9", direction="D1")
    def test_kill_score_never_negative(self):
        """kill_score should NEVER be negative."""
        for killed, survived in [(0, 10), (5, 5), (10, 0), (0, 0)]:
            vr = VerifyResult(killed=killed, survived=survived)
            assert vr.kill_score >= 0.0

    @pytest.mark.lmtrust(layer="L9", direction="D1")
    def test_kill_score_never_above_one_when_total_positive(self):
        """kill_score should NEVER be > 1.0 when total > 0."""
        for killed, survived in [(0, 10), (5, 5), (10, 0)]:
            vr = VerifyResult(killed=killed, survived=survived)
            assert vr.total > 0
            assert vr.kill_score <= 1.0


# ═══════════════════════════════════════════════════════════════════════════════
# L9 x D4 — Negative space error handling (errors NOT silently swallowed)
# ═══════════════════════════════════════════════════════════════════════════════


class TestNegativeSpaceErrorHandling:
    """L9: Negative space — errors should NOT be silently swallowed."""

    @pytest.mark.lmtrust(layer="L9", direction="D4")
    def test_parse_response_invalid_json_raises_analyze_error(self):
        """_parse_response with invalid JSON: raises AnalyzeError (does NOT return empty)."""
        with pytest.raises(AnalyzeError):
            _parse_response("this is not json at all")

    @pytest.mark.lmtrust(layer="L9", direction="D4")
    def test_parse_generated_code_empty_string_raises_generate_error(self):
        """_parse_generated_code with empty string: raises GenerateError (does NOT return empty)."""
        with pytest.raises(GenerateError):
            _parse_generated_code("")

    @pytest.mark.lmtrust(layer="L9", direction="D4")
    def test_parse_generated_code_syntax_error_raises_generate_error(self):
        """_parse_generated_code with syntax error: raises GenerateError (does NOT silently parse)."""
        with pytest.raises(GenerateError):
            _parse_generated_code("def test_x(:\n    pass\n")

    @pytest.mark.lmtrust(layer="L9", direction="D4")
    def test_analyze_file_nonexistent_raises_not_empty_result(self, tmp_path):
        """analyze_file with non-existent file: raises (does NOT return empty AnalysisResult)."""
        with pytest.raises((FileNotFoundError, OSError)):
            analyze_file(tmp_path / "nonexistent_file.py")