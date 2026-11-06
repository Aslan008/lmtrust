"""tests/dogfood/test_property.py — L3 Property tests for the lmtrust framework.

Property tests verify invariants that should ALWAYS hold, regardless of input.
These test conservation laws, bounds, and data-integrity properties of the
core data structures: CoverageMatrix, VerifyResult, BlindSpotReport,
GeneratedTests, and AnalysisResult.

Layer: L3 (Property — what is ALWAYS true)
Directions: D10 (invariant/conservation/bounds), D1 (numeric), D3 (data integrity)
"""

import json

import pytest

from lmtrust.coverage import CoverageMatrix, TestItem, LAYERS, DIRECTIONS
from lmtrust.verify import VerifyResult
from lmtrust.map import BlindSpot, BlindSpotReport, map_assumptions
from lmtrust.generate import GeneratedTests
from lmtrust.analyze import Assumption, Invariant, AnalysisResult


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
                class_name="TestProperty",
                lineno=i + 1,
            )
        )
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


def _make_analysis_result(n_assumptions: int = 5, n_invariants: int = 2) -> AnalysisResult:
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
    n_assumptions: int = 5,
    coverage_matrix: CoverageMatrix | None = None,
) -> BlindSpotReport:
    """Build a BlindSpotReport from an AnalysisResult and optional CoverageMatrix."""
    analysis = _make_analysis_result(n_assumptions=n_assumptions)
    return map_assumptions(analysis, coverage_matrix)


def _make_verify_result(
    killed: int = 8,
    survived: int = 2,
    timeout: int = 0,
    skipped: int = 0,
) -> VerifyResult:
    """Build a VerifyResult with given mutation counts."""
    return VerifyResult(
        killed=killed,
        survived=survived,
        timeout=timeout,
        skipped=skipped,
    )


def _make_generated_tests(
    test_count: int = 3,
    blind_spots_covered: int = 2,
) -> GeneratedTests:
    """Build a GeneratedTests instance with given counts."""
    return GeneratedTests(
        code="def test_placeholder():\n    pass\n",
        test_count=test_count,
        blind_spots_covered=blind_spots_covered,
        markers=[("L4", "D1"), ("L3", "D10")],
    )


# ═══════════════════════════════════════════════════════════════════════════════
# L3 x D10 — Invariant / Conservation / Bounds
# ═══════════════════════════════════════════════════════════════════════════════


class TestProperty:
    """L3: Property tests — invariants that ALWAYS hold."""

    @pytest.mark.lmtrust(layer="L3", direction="D10")
    @pytest.mark.parametrize("n_items", [0, 1, 10, 110, 200])
    def test_coverage_pct_always_in_range(self, n_items):
        """coverage_pct() ALWAYS in [0.0, 100.0] for any TestItem list."""
        matrix = CoverageMatrix(items=_make_items(n_items))
        pct = matrix.coverage_pct()
        assert 0.0 <= pct <= 100.0

    @pytest.mark.lmtrust(layer="L3", direction="D10")
    @pytest.mark.parametrize("n_items", [0, 1, 10, 110, 200])
    def test_total_cells_always_110(self, n_items):
        """total_cells() ALWAYS == 110 (11 layers × 10 directions), never changes."""
        matrix = CoverageMatrix(items=_make_items(n_items))
        assert matrix.total_cells() == 110

    @pytest.mark.lmtrust(layer="L3", direction="D10")
    @pytest.mark.parametrize("n_items", [0, 1, 10, 110, 200])
    def test_covered_cells_subset_of_all_pairs(self, n_items):
        """covered_cells() ALWAYS a subset of all (layer, direction) pairs."""
        matrix = CoverageMatrix(items=_make_items(n_items))
        all_pairs = {(l, d) for l in LAYERS for d in DIRECTIONS}
        covered = matrix.covered_cells()
        assert covered.issubset(all_pairs)

    @pytest.mark.lmtrust(layer="L3", direction="D10")
    def test_kill_score_always_in_unit_interval(self):
        """kill_score ALWAYS in [0.0, 1.0] when total_mutations > 0."""
        # All killed
        assert 0.0 <= _make_verify_result(killed=10, survived=0).kill_score <= 1.0
        # Half killed
        assert 0.0 <= _make_verify_result(killed=5, survived=5).kill_score <= 1.0
        # None killed
        assert 0.0 <= _make_verify_result(killed=0, survived=10).kill_score <= 1.0
        # Mixed with timeout/skipped
        assert 0.0 <= _make_verify_result(
            killed=3, survived=2, timeout=1, skipped=1
        ).kill_score <= 1.0

    @pytest.mark.lmtrust(layer="L3", direction="D10")
    def test_rating_always_valid_label(self):
        """rating ALWAYS one of 'excellent', 'acceptable', 'weak'."""
        valid = {"excellent", "acceptable", "weak"}
        # High kill score
        assert _make_verify_result(killed=10, survived=0).rating in valid
        # Medium kill score
        assert _make_verify_result(killed=5, survived=5).rating in valid
        # Low kill score
        assert _make_verify_result(killed=1, survived=9).rating in valid
        # Zero kill score
        assert _make_verify_result(killed=0, survived=10).rating in valid

    @pytest.mark.lmtrust(layer="L3", direction="D10")
    def test_blind_spot_conservation_uncovered_plus_covered(self):
        """len(uncovered) + len(covered) == total assumptions (conservation)."""
        for n in [0, 1, 5, 10, 20]:
            report = _make_blind_spot_report(n_assumptions=n)
            assert len(report.uncovered) + len(report.covered) == n

    @pytest.mark.lmtrust(layer="L3", direction="D10")
    def test_blind_spot_conservation_counts(self):
        """uncovered_count + covered_count == len(all blind spots)."""
        for n in [0, 1, 5, 10, 20]:
            report = _make_blind_spot_report(n_assumptions=n)
            assert report.uncovered_count + report.covered_count == len(report.blind_spots)

    @pytest.mark.lmtrust(layer="L3", direction="D10")
    def test_blind_spot_conservation_with_coverage(self):
        """Conservation holds even when some cells are covered."""
        # Build a coverage matrix that covers some cells
        items = [
            TestItem(name="t1", layer="L4", direction="D1", source="marker",
                     class_name="C", lineno=1),
            TestItem(name="t2", layer="L3", direction="D10", source="marker",
                     class_name="C", lineno=2),
        ]
        matrix = CoverageMatrix(items=items)
        # Assumptions: 2 covered (L4/D1, L3/D10), 3 uncovered
        analysis = AnalysisResult(
            source_file="source.py",
            assumptions=[
                _make_assumption(0, layer="L4", direction="D1"),
                _make_assumption(1, layer="L3", direction="D10"),
                _make_assumption(2, layer="L2", direction="D2"),
                _make_assumption(3, layer="L1", direction="D3"),
                _make_assumption(4, layer="L0", direction="D4"),
            ],
        )
        report = map_assumptions(analysis, matrix)
        assert report.uncovered_count + report.covered_count == len(report.blind_spots)
        assert len(report.uncovered) + len(report.covered) == 5

    @pytest.mark.lmtrust(layer="L3", direction="D10")
    def test_generated_tests_test_count_non_negative(self):
        """GeneratedTests.test_count ALWAYS >= 0."""
        for tc in [0, 1, 5, 100]:
            gt = _make_generated_tests(test_count=tc)
            assert gt.test_count >= 0
        # Default / empty case
        gt = GeneratedTests(code="", test_count=0, blind_spots_covered=0)
        assert gt.test_count >= 0

    @pytest.mark.lmtrust(layer="L3", direction="D10")
    def test_generated_tests_blind_spots_covered_non_negative(self):
        """GeneratedTests.blind_spots_covered ALWAYS >= 0."""
        for bs in [0, 1, 5, 100]:
            gt = _make_generated_tests(blind_spots_covered=bs)
            assert gt.blind_spots_covered >= 0
        gt = GeneratedTests(code="", test_count=0, blind_spots_covered=0)
        assert gt.blind_spots_covered >= 0

    @pytest.mark.lmtrust(layer="L3", direction="D10")
    def test_generated_tests_markers_always_list(self):
        """GeneratedTests.markers ALWAYS a list (never None)."""
        gt = _make_generated_tests()
        assert isinstance(gt.markers, list)
        # Default factory
        gt2 = GeneratedTests(code="", test_count=0, blind_spots_covered=0)
        assert isinstance(gt2.markers, list)
        assert gt2.markers is not None


# ═══════════════════════════════════════════════════════════════════════════════
# L3 x D1 — Numeric invariants
# ═══════════════════════════════════════════════════════════════════════════════


class TestPropertyNumeric:
    """L3: Numeric property tests — numeric bounds always hold."""

    @pytest.mark.lmtrust(layer="L3", direction="D1")
    @pytest.mark.parametrize("n_items", [0, 1, 10, 110, 200])
    def test_coverage_pct_never_negative(self, n_items):
        """coverage_pct() never negative."""
        matrix = CoverageMatrix(items=_make_items(n_items))
        assert matrix.coverage_pct() >= 0.0

    @pytest.mark.lmtrust(layer="L3", direction="D1")
    @pytest.mark.parametrize("n_items", [0, 1, 10, 110, 200])
    def test_coverage_pct_never_above_100(self, n_items):
        """coverage_pct() never > 100.0, even with many duplicate items."""
        matrix = CoverageMatrix(items=_make_items(n_items))
        assert matrix.coverage_pct() <= 100.0

    @pytest.mark.lmtrust(layer="L3", direction="D1")
    def test_kill_score_never_negative(self):
        """kill_score never negative when total > 0."""
        assert _make_verify_result(killed=0, survived=10).kill_score >= 0.0
        assert _make_verify_result(killed=5, survived=5).kill_score >= 0.0

    @pytest.mark.lmtrust(layer="L3", direction="D1")
    def test_kill_score_never_above_one(self):
        """kill_score never > 1.0 when total > 0."""
        assert _make_verify_result(killed=10, survived=0).kill_score <= 1.0
        assert _make_verify_result(killed=5, survived=5).kill_score <= 1.0

    @pytest.mark.lmtrust(layer="L3", direction="D1")
    def test_blind_spot_counts_never_negative(self):
        """BlindSpotReport counts never negative."""
        for n in [0, 1, 5, 10, 20]:
            report = _make_blind_spot_report(n_assumptions=n)
            assert report.uncovered_count >= 0
            assert report.covered_count >= 0

    @pytest.mark.lmtrust(layer="L3", direction="D1")
    def test_blind_spot_counts_never_negative_with_coverage(self):
        """BlindSpotReport counts never negative even with partial coverage."""
        items = [
            TestItem(name="t1", layer="L4", direction="D1", source="marker",
                     class_name="C", lineno=1),
        ]
        matrix = CoverageMatrix(items=items)
        report = _make_blind_spot_report(n_assumptions=5, coverage_matrix=matrix)
        assert report.uncovered_count >= 0
        assert report.covered_count >= 0


# ═══════════════════════════════════════════════════════════════════════════════
# L3 x D3 — Data integrity invariants
# ═══════════════════════════════════════════════════════════════════════════════


class TestPropertyDataIntegrity:
    """L3: Data integrity property tests — to_dict() always serializable."""

    @pytest.mark.lmtrust(layer="L3", direction="D3")
    @pytest.mark.parametrize("n_items", [0, 1, 10, 110, 200])
    def test_coverage_matrix_to_dict_json_serializable(self, n_items):
        """CoverageMatrix.to_dict() is always JSON-serializable."""
        matrix = CoverageMatrix(items=_make_items(n_items))
        d = matrix.to_dict()
        json.dumps(d)  # raises if not serializable

    @pytest.mark.lmtrust(layer="L3", direction="D3")
    @pytest.mark.parametrize("n_assumptions", [0, 1, 5, 10])
    def test_blind_spot_report_to_dict_json_serializable(self, n_assumptions):
        """BlindSpotReport.to_dict() is always JSON-serializable."""
        report = _make_blind_spot_report(n_assumptions=n_assumptions)
        d = report.to_dict()
        json.dumps(d)

    @pytest.mark.lmtrust(layer="L3", direction="D3")
    def test_generated_tests_to_dict_json_serializable(self):
        """GeneratedTests.to_dict() is always JSON-serializable."""
        gt = _make_generated_tests()
        d = gt.to_dict()
        json.dumps(d)
        # Empty case
        gt2 = GeneratedTests(code="", test_count=0, blind_spots_covered=0)
        json.dumps(gt2.to_dict())

    @pytest.mark.lmtrust(layer="L3", direction="D3")
    @pytest.mark.parametrize("n_assumptions", [0, 1, 5, 10])
    def test_analysis_result_to_dict_json_serializable(self, n_assumptions):
        """AnalysisResult.to_dict() is always JSON-serializable."""
        analysis = _make_analysis_result(
            n_assumptions=n_assumptions, n_invariants=n_assumptions // 2
        )
        d = analysis.to_dict()
        json.dumps(d)

    @pytest.mark.lmtrust(layer="L3", direction="D3")
    def test_verify_result_to_dict_json_serializable(self):
        """VerifyResult.to_dict() is always JSON-serializable."""
        vr = _make_verify_result(killed=8, survived=2)
        d = vr.to_dict()
        json.dumps(d)

    @pytest.mark.lmtrust(layer="L3", direction="D3")
    def test_coverage_matrix_to_dict_round_trip_keys(self):
        """to_dict() round-trip: dict -> json string -> dict -> same keys."""
        matrix = CoverageMatrix(items=_make_items(10))
        d = matrix.to_dict()
        s = json.dumps(d)
        d2 = json.loads(s)
        assert set(d.keys()) == set(d2.keys())

    @pytest.mark.lmtrust(layer="L3", direction="D3")
    def test_blind_spot_report_to_dict_round_trip_keys(self):
        """to_dict() round-trip: dict -> json string -> dict -> same keys."""
        report = _make_blind_spot_report(n_assumptions=5)
        d = report.to_dict()
        s = json.dumps(d)
        d2 = json.loads(s)
        assert set(d.keys()) == set(d2.keys())

    @pytest.mark.lmtrust(layer="L3", direction="D3")
    def test_generated_tests_to_dict_round_trip_keys(self):
        """to_dict() round-trip: dict -> json string -> dict -> same keys."""
        gt = _make_generated_tests()
        d = gt.to_dict()
        s = json.dumps(d)
        d2 = json.loads(s)
        assert set(d.keys()) == set(d2.keys())

    @pytest.mark.lmtrust(layer="L3", direction="D3")
    def test_analysis_result_to_dict_round_trip_keys(self):
        """to_dict() round-trip: dict -> json string -> dict -> same keys."""
        analysis = _make_analysis_result(n_assumptions=5, n_invariants=2)
        d = analysis.to_dict()
        s = json.dumps(d)
        d2 = json.loads(s)
        assert set(d.keys()) == set(d2.keys())

    @pytest.mark.lmtrust(layer="L3", direction="D3")
    def test_verify_result_to_dict_round_trip_keys(self):
        """to_dict() round-trip: dict -> json string -> dict -> same keys."""
        vr = _make_verify_result(killed=8, survived=2)
        d = vr.to_dict()
        s = json.dumps(d)
        d2 = json.loads(s)
        assert set(d.keys()) == set(d2.keys())