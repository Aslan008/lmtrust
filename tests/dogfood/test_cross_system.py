"""tests/dogfood/test_cross_system.py — L6 Cross-System + L7 Compositional + L8 Temporal tests.

Tests module interactions (L6 x D3), API contracts at boundaries (L6 x D7),
compositional failures where two things break simultaneously (L7 x D4),
and order-independence / temporal properties (L8 x D6).

Every test method carries an @pytest.mark.lmtrust marker.
"""

import pytest

from lmtrust.analyze import (
    Assumption,
    Invariant,
    AnalysisResult,
    CallableProvider,
)
from lmtrust.map import (
    BlindSpot,
    BlindSpotReport,
    map_assumptions,
)
from lmtrust.generate import (
    GeneratedTests,
    generate_tests,
    generate_file,
)
from lmtrust.coverage import (
    CoverageMatrix,
    TestItem,
    LAYERS,
    DIRECTIONS,
    analyze_coverage_string,
)
from lmtrust.report import (
    generate_report,
    ScaffoldInfo,
)


# ═══════════════════════════════════════════════════════════════════════════════
# Helpers — build test data without boilerplate
# ═══════════════════════════════════════════════════════════════════════════════

FIXED_CODE = '''import pytest

class TestBlindSpots:

    @pytest.mark.lmtrust(layer="L4", direction="D1")
    def test_range_division_by_zero(self):
        result = calculate_damage(base=100, crit_multiplier=0)
'''


def _make_assumption(
    type="range",
    function="calc",
    line=10,
    description="divisor ≠ 0",
    violation="divisor = 0",
    layer="L4",
    direction="D1",
    severity="HIGH",
):
    """Build an Assumption with sensible defaults."""
    return Assumption(
        type=type,
        function=function,
        line=line,
        description=description,
        violation=violation,
        suggested_layer=layer,
        suggested_direction=direction,
        severity=severity,
    )


def _make_invariant(
    description="damage ≥ 0",
    function="calc",
    line=20,
    layer="L3",
    direction="D10",
):
    """Build an Invariant with sensible defaults."""
    return Invariant(
        description=description,
        function=function,
        line=line,
        suggested_layer=layer,
        suggested_direction=direction,
    )


def _make_analysis_result(assumptions=None, invariants=None, source_file="src.py"):
    """Build an AnalysisResult with sensible defaults."""
    return AnalysisResult(
        source_file=source_file,
        assumptions=assumptions if assumptions is not None else [],
        invariants=invariants if invariants is not None else [],
    )


def _make_test_item(
    name="t1",
    layer="L4",
    direction="D1",
    source="marker",
    class_name="TestClass",
    lineno=1,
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


def _make_blind_spot(assumption=None, covered=False, suggested_test=None):
    """Build a BlindSpot with sensible defaults."""
    if assumption is None:
        assumption = _make_assumption()
    return BlindSpot(
        assumption=assumption,
        covered=covered,
        suggested_test=suggested_test if suggested_test is not None else assumption.violation,
    )


def _make_coverage_matrix(items=None):
    """Build a CoverageMatrix with sensible defaults."""
    return CoverageMatrix(items=items if items is not None else [])


def _fixed_provider():
    """CallableProvider that always returns FIXED_CODE (valid Python)."""
    return CallableProvider(lambda sys_prompt, user_prompt: FIXED_CODE)


# ═══════════════════════════════════════════════════════════════════════════════
# L6 x D3 — Cross-System: data flows between modules
# ═══════════════════════════════════════════════════════════════════════════════


class TestCrossSystem:
    """L6 x D3 — data flows between modules."""

    @pytest.mark.lmtrust(layer="L6", direction="D3")
    def test_analyze_to_map_assumptions_flow(self):
        """AnalysisResult.assumptions flow into map_assumptions -> BlindSpotReport.uncovered contains them."""
        assumptions = [
            _make_assumption(description="divisor ≠ 0", layer="L4", direction="D1"),
            _make_assumption(
                description="x ≥ 0", layer="L4", direction="D1", severity="MEDIUM"
            ),
        ]
        analysis = _make_analysis_result(assumptions=assumptions)
        report = map_assumptions(analysis)
        # Without coverage, all assumptions are uncovered
        assert len(report.uncovered) == 2
        descriptions = {bs.assumption.description for bs in report.uncovered}
        assert "divisor ≠ 0" in descriptions
        assert "x ≥ 0" in descriptions

    @pytest.mark.lmtrust(layer="L6", direction="D3")
    def test_map_to_generate_blind_spots_flow(self):
        """BlindSpotReport.uncovered flows into generate_tests -> blind_spots_covered == len(uncovered)."""
        assumptions = [
            _make_assumption(description="divisor ≠ 0"),
            _make_assumption(description="x ≥ 0", severity="MEDIUM"),
        ]
        analysis = _make_analysis_result(assumptions=assumptions)
        report = map_assumptions(analysis)
        uncovered = report.uncovered
        result = generate_tests(uncovered, "source code", _fixed_provider())
        assert isinstance(result, GeneratedTests)
        assert result.blind_spots_covered == len(uncovered)

    @pytest.mark.lmtrust(layer="L6", direction="D3")
    def test_coverage_to_map_covered_cells(self):
        """CoverageMatrix.covered_cells() used by map_assumptions -> BlindSpot.covered is True for covered cells."""
        items = [_make_test_item(layer="L4", direction="D1")]
        coverage = _make_coverage_matrix(items=items)
        assumption = _make_assumption(layer="L4", direction="D1")
        analysis = _make_analysis_result(assumptions=[assumption])
        report = map_assumptions(analysis, coverage)
        assert len(report.blind_spots) == 1
        assert report.blind_spots[0].covered is True

    @pytest.mark.lmtrust(layer="L6", direction="D3")
    def test_analyze_coverage_to_map_full_pipeline(self):
        """Full pipeline: analyze -> map with coverage -> BlindSpotReport has correct covered/uncovered."""
        assumptions = [
            _make_assumption(description="covered one", layer="L4", direction="D1"),
            _make_assumption(description="uncovered one", layer="L5", direction="D2"),
        ]
        analysis = _make_analysis_result(assumptions=assumptions)
        items = [_make_test_item(layer="L4", direction="D1")]
        coverage = _make_coverage_matrix(items=items)
        report = map_assumptions(analysis, coverage)
        assert report.covered_count == 1
        assert report.uncovered_count == 1
        covered_descs = {bs.assumption.description for bs in report.covered}
        uncovered_descs = {bs.assumption.description for bs in report.uncovered}
        assert "covered one" in covered_descs
        assert "uncovered one" in uncovered_descs

    @pytest.mark.lmtrust(layer="L6", direction="D3")
    def test_all_modules_importable(self):
        """All modules importable: from lmtrust.analyze/map/generate/coverage/report import ... works."""
        # If this test runs, the top-level imports succeeded.
        # Verify the key symbols exist and are the expected types.
        assert Assumption is not None
        assert Invariant is not None
        assert AnalysisResult is not None
        assert CallableProvider is not None
        assert BlindSpot is not None
        assert BlindSpotReport is not None
        assert map_assumptions is not None
        assert GeneratedTests is not None
        assert generate_tests is not None
        assert generate_file is not None
        assert CoverageMatrix is not None
        assert TestItem is not None
        assert LAYERS is not None
        assert DIRECTIONS is not None
        assert generate_report is not None
        assert ScaffoldInfo is not None


# ═══════════════════════════════════════════════════════════════════════════════
# L6 x D7 — Cross-System API: contracts at boundaries
# ═══════════════════════════════════════════════════════════════════════════════


class TestCrossSystemAPI:
    """L6 x D7 — API contracts at boundaries."""

    @pytest.mark.lmtrust(layer="L6", direction="D7")
    def test_map_assumptions_accepts_analysis_result(self):
        """map_assumptions accepts AnalysisResult (not dict, not list) -> type contract at boundary."""
        analysis = _make_analysis_result()
        report = map_assumptions(analysis)
        assert isinstance(report, BlindSpotReport)

    @pytest.mark.lmtrust(layer="L6", direction="D7")
    def test_map_assumptions_rejects_dict(self):
        """map_assumptions rejects dict — dict has no .assumptions attribute."""
        with pytest.raises(AttributeError):
            map_assumptions({"assumptions": []})

    @pytest.mark.lmtrust(layer="L6", direction="D7")
    def test_map_assumptions_rejects_list(self):
        """map_assumptions rejects list — list has no .assumptions attribute."""
        with pytest.raises(AttributeError):
            map_assumptions([])

    @pytest.mark.lmtrust(layer="L6", direction="D7")
    def test_generate_tests_accepts_list_of_blind_spots(self):
        """generate_tests accepts list[BlindSpot] (not BlindSpotReport, not list[Assumption])."""
        blind_spots = [_make_blind_spot()]
        result = generate_tests(blind_spots, "code", _fixed_provider())
        assert isinstance(result, GeneratedTests)

    @pytest.mark.lmtrust(layer="L6", direction="D7")
    def test_generate_tests_rejects_blind_spot_report(self):
        """generate_tests rejects BlindSpotReport — not iterable as list[BlindSpot]."""
        report = BlindSpotReport()
        with pytest.raises(TypeError):
            generate_tests(report, "code", _fixed_provider())

    @pytest.mark.lmtrust(layer="L6", direction="D7")
    def test_generate_tests_rejects_list_of_assumptions(self):
        """generate_tests rejects list[Assumption] — Assumption has no .covered attribute."""
        assumptions = [_make_assumption()]
        with pytest.raises(AttributeError):
            generate_tests(assumptions, "code", _fixed_provider())

    @pytest.mark.lmtrust(layer="L6", direction="D7")
    def test_generate_file_accepts_analysis_result_and_coverage(self, tmp_path):
        """generate_file accepts AnalysisResult + CoverageMatrix -> boundary contract."""
        source = tmp_path / "source.py"
        source.write_text("def calc():\n    pass\n", encoding="utf-8")
        analysis = _make_analysis_result(
            assumptions=[_make_assumption(layer="L4", direction="D1")]
        )
        coverage = _make_coverage_matrix()
        result = generate_file(
            source,
            analysis,
            coverage,
            _fixed_provider(),
            output_dir=tmp_path / "out",
        )
        assert isinstance(result, GeneratedTests)

    @pytest.mark.lmtrust(layer="L6", direction="D7")
    def test_coverage_matrix_accepts_list_of_test_items(self):
        """CoverageMatrix accepts list[TestItem] -> boundary contract."""
        items = [
            _make_test_item(),
            _make_test_item(name="t2", layer="L5", direction="D2"),
        ]
        matrix = CoverageMatrix(items=items)
        assert matrix.covered_count() == 2

    @pytest.mark.lmtrust(layer="L6", direction="D7")
    def test_coverage_matrix_rejects_non_test_items(self):
        """CoverageMatrix methods fail with non-TestItem items — boundary contract."""
        matrix = CoverageMatrix(items=[{"layer": "L0", "direction": "D1"}])
        with pytest.raises(AttributeError):
            matrix.covered_cells()


# ═══════════════════════════════════════════════════════════════════════════════
# L7 x D4 — Compositional: two failures simultaneously
# ═══════════════════════════════════════════════════════════════════════════════


class TestCompositional:
    """L7 x D4 — two failures simultaneously."""

    @pytest.mark.lmtrust(layer="L7", direction="D4")
    def test_empty_analysis_and_empty_coverage(self):
        """Empty analysis + empty coverage -> empty BlindSpotReport (both empty, handled gracefully)."""
        analysis = _make_analysis_result()
        coverage = _make_coverage_matrix()
        report = map_assumptions(analysis, coverage)
        assert report.uncovered_count == 0
        assert report.covered_count == 0
        assert len(report.blind_spots) == 0

    @pytest.mark.lmtrust(layer="L7", direction="D4")
    def test_invalid_layer_with_valid_coverage(self):
        """Invalid layer 'L99' in assumption + coverage with valid cells -> assumption still mapped, just uncovered."""
        assumption = _make_assumption(
            layer="L99", direction="D1", description="bad layer"
        )
        analysis = _make_analysis_result(assumptions=[assumption])
        items = [_make_test_item(layer="L4", direction="D1")]
        coverage = _make_coverage_matrix(items=items)
        report = map_assumptions(analysis, coverage)
        # L99/D1 is not in covered_cells (which has L4/D1), so it's uncovered
        assert len(report.blind_spots) == 1
        assert report.blind_spots[0].covered is False
        assert report.uncovered_count == 1

    @pytest.mark.lmtrust(layer="L7", direction="D4")
    def test_no_markers_and_no_inferrable_class_name(self):
        """No markers in test file + no inferrable class name -> no TestItem collected (both fallbacks fail gracefully)."""
        source = """
class TestFooBar:
    def test_something(self):
        pass
"""
        matrix = analyze_coverage_string(source)
        # TestFooBar is not in _CLASS_TO_LAYER → layer=None → item not collected
        assert len(matrix.items) == 0

    @pytest.mark.lmtrust(layer="L7", direction="D4")
    def test_syntax_error_and_no_coverage(self):
        """Syntax error in source file + no coverage -> coverage raises ValueError (wrapped, first failure wins)."""
        with pytest.raises(ValueError):
            analyze_coverage_string("def test_x(:\n    pass\n")

    @pytest.mark.lmtrust(layer="L7", direction="D4")
    def test_empty_blind_spots_and_empty_source(self):
        """Empty blind spots + empty source code -> generate_tests returns early (no provider call, both empty)."""
        call_count = 0

        def _tracking_provider(sys_prompt, user_prompt):
            nonlocal call_count
            call_count += 1
            return FIXED_CODE

        provider = CallableProvider(_tracking_provider)
        result = generate_tests([], "", provider)
        assert result.test_count == 0
        assert result.blind_spots_covered == 0
        assert call_count == 0  # provider never called


# ═══════════════════════════════════════════════════════════════════════════════
# L8 x D6 — Temporal: order independence
# ═══════════════════════════════════════════════════════════════════════════════


class TestTemporal:
    """L8 x D6 — order independence."""

    @pytest.mark.lmtrust(layer="L8", direction="D6")
    def test_coverage_matrix_covered_cells_order_independent(self):
        """CoverageMatrix: TestItems in different orders -> same covered_cells() set."""
        items_a = [
            _make_test_item(name="t1", layer="L4", direction="D1"),
            _make_test_item(name="t2", layer="L5", direction="D2"),
            _make_test_item(name="t3", layer="L6", direction="D3"),
        ]
        items_b = list(reversed(items_a))
        matrix_a = CoverageMatrix(items=items_a)
        matrix_b = CoverageMatrix(items=items_b)
        assert matrix_a.covered_cells() == matrix_b.covered_cells()

    @pytest.mark.lmtrust(layer="L8", direction="D6")
    def test_coverage_matrix_coverage_pct_order_independent(self):
        """CoverageMatrix: TestItems in different orders -> same coverage_pct()."""
        items_a = [
            _make_test_item(name="t1", layer="L4", direction="D1"),
            _make_test_item(name="t2", layer="L5", direction="D2"),
        ]
        items_b = list(reversed(items_a))
        matrix_a = CoverageMatrix(items=items_a)
        matrix_b = CoverageMatrix(items=items_b)
        assert matrix_a.coverage_pct() == matrix_b.coverage_pct()

    @pytest.mark.lmtrust(layer="L8", direction="D6")
    def test_coverage_matrix_to_markdown_order_independent(self):
        """CoverageMatrix: TestItems in different orders -> same to_markdown() output."""
        items_a = [
            _make_test_item(name="t1", layer="L4", direction="D1"),
            _make_test_item(name="t2", layer="L5", direction="D2"),
        ]
        items_b = list(reversed(items_a))
        matrix_a = CoverageMatrix(items=items_a)
        matrix_b = CoverageMatrix(items=items_b)
        assert matrix_a.to_markdown() == matrix_b.to_markdown()

    @pytest.mark.lmtrust(layer="L8", direction="D6")
    def test_map_assumptions_uncovered_covered_order_independent(self):
        """map_assumptions: assumptions in different orders -> same uncovered/covered sets."""
        assumptions_a = [
            _make_assumption(description="A", layer="L4", direction="D1"),
            _make_assumption(description="B", layer="L5", direction="D2"),
            _make_assumption(description="C", layer="L4", direction="D1"),
        ]
        assumptions_b = list(reversed(assumptions_a))
        analysis_a = _make_analysis_result(assumptions=assumptions_a)
        analysis_b = _make_analysis_result(assumptions=assumptions_b)
        report_a = map_assumptions(analysis_a)
        report_b = map_assumptions(analysis_b)
        uncovered_a = {bs.assumption.description for bs in report_a.uncovered}
        uncovered_b = {bs.assumption.description for bs in report_b.uncovered}
        covered_a = {bs.assumption.description for bs in report_a.covered}
        covered_b = {bs.assumption.description for bs in report_b.covered}
        assert uncovered_a == uncovered_b
        assert covered_a == covered_b

    @pytest.mark.lmtrust(layer="L8", direction="D6")
    def test_map_assumptions_by_severity_order_independent(self):
        """map_assumptions: assumptions in different orders -> same by_severity grouping (as sets)."""
        assumptions_a = [
            _make_assumption(description="A", severity="HIGH"),
            _make_assumption(description="B", severity="MEDIUM"),
            _make_assumption(description="C", severity="HIGH"),
            _make_assumption(description="D", severity="LOW"),
        ]
        assumptions_b = list(reversed(assumptions_a))
        analysis_a = _make_analysis_result(assumptions=assumptions_a)
        analysis_b = _make_analysis_result(assumptions=assumptions_b)
        report_a = map_assumptions(analysis_a)
        report_b = map_assumptions(analysis_b)
        sev_a = report_a.by_severity()
        sev_b = report_b.by_severity()
        assert set(sev_a.keys()) == set(sev_b.keys())
        for key in sev_a:
            descs_a = {bs.assumption.description for bs in sev_a[key]}
            descs_b = {bs.assumption.description for bs in sev_b[key]}
            assert descs_a == descs_b

    @pytest.mark.lmtrust(layer="L8", direction="D6")
    def test_generate_tests_test_count_order_independent(self):
        """generate_tests: blind spots in different orders -> same test_count (CallableProvider returns fixed code)."""
        blind_spots_a = [
            _make_blind_spot(assumption=_make_assumption(description="A")),
            _make_blind_spot(assumption=_make_assumption(description="B")),
            _make_blind_spot(assumption=_make_assumption(description="C")),
        ]
        blind_spots_b = list(reversed(blind_spots_a))
        result_a = generate_tests(blind_spots_a, "code", _fixed_provider())
        result_b = generate_tests(blind_spots_b, "code", _fixed_provider())
        assert result_a.test_count == result_b.test_count

    @pytest.mark.lmtrust(layer="L8", direction="D6")
    def test_blind_spot_report_uncovered_count_order_independent(self):
        """BlindSpotReport: blind spots in different orders -> same uncovered_count."""
        blind_spots_a = [
            _make_blind_spot(
                assumption=_make_assumption(description="A"), covered=False
            ),
            _make_blind_spot(
                assumption=_make_assumption(description="B"), covered=True
            ),
            _make_blind_spot(
                assumption=_make_assumption(description="C"), covered=False
            ),
        ]
        blind_spots_b = list(reversed(blind_spots_a))
        report_a = BlindSpotReport(blind_spots=blind_spots_a)
        report_b = BlindSpotReport(blind_spots=blind_spots_b)
        assert report_a.uncovered_count == report_b.uncovered_count