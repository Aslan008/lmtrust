"""Tests for lmtrust.map covering blind spots found in audit.

Covers:
- L0: map_assumptions with None -> TypeError
- L0: map_assumptions with coverage_matrix lacking covered_cells -> TypeError
- L1: BlindSpotReport.summary with unknown severity -> 'other' count
- L2: BlindSpotReport.to_dict with None layer/direction -> filtered from by_cell
- L4: map_assumptions with assumption having None suggested_layer
- L9: BlindSpotReport.by_severity with lowercase severity -> not grouped with HIGH
"""

import pytest

from lmtrust.analyze import AnalysisResult, Assumption, Invariant
from lmtrust.coverage import CoverageMatrix, TestItem
from lmtrust.map import BlindSpot, BlindSpotReport, map_assumptions


def _make_assumption(layer="L4", direction="D1", severity="HIGH", function="f"):
    return Assumption(
        type="range", function=function, line=1,
        description="d", violation="v",
        suggested_layer=layer, suggested_direction=direction,
        severity=severity,
    )


def _make_analysis(assumptions=None, invariants=None):
    return AnalysisResult(
        source_file="test.py",
        assumptions=assumptions or [],
        invariants=invariants or [],
    )


def _make_coverage(cells=None):
    items = []
    for layer, direction in (cells or []):
        items.append(TestItem(
            function_name="test_x",
            layer=layer,
            direction=direction,
            class_name="TestX",
            marker_type="explicit",
        ))
    return CoverageMatrix(items=items)


# -- L0: map_assumptions error handling ---------------------------------------


class TestMapAssumptionsErrors:
    """L0: Error handling for invalid inputs."""

    def test_none_analysis_result_raises_type_error(self):
        with pytest.raises(TypeError, match="must not be None"):
            map_assumptions(None)

    def test_coverage_matrix_without_covered_cells_raises(self):
        """Coverage matrix must have covered_cells() method."""
        analysis = _make_analysis([_make_assumption()])
        fake_matrix = object()  # no covered_cells method
        with pytest.raises(TypeError, match="covered_cells"):
            map_assumptions(analysis, fake_matrix)


# -- L1: summary with unknown severity ----------------------------------------


class TestSummaryUnknownSeverity:
    """L1: Unknown severity values counted as 'other' in summary."""

    def test_unknown_severity_in_summary(self):
        analysis = _make_analysis([
            _make_assumption(severity="HIGH"),
            _make_assumption(severity="CRITICAL"),
        ])
        report = map_assumptions(analysis)
        summary = report.summary()
        assert "1 HIGH" in summary
        assert "1 other" in summary

    def test_multiple_unknown_severities_grouped(self):
        analysis = _make_analysis([
            _make_assumption(severity="CRITICAL"),
            _make_assumption(severity="BLOCKER"),
        ])
        report = map_assumptions(analysis)
        summary = report.summary()
        assert "2 other" in summary

    def test_no_other_when_all_known(self):
        analysis = _make_analysis([
            _make_assumption(severity="HIGH"),
            _make_assumption(severity="MEDIUM"),
            _make_assumption(severity="LOW"),
        ])
        report = map_assumptions(analysis)
        summary = report.summary()
        assert "other" not in summary


# -- L2: to_dict with None layer/direction ------------------------------------


class TestToDictNoneLayerDirection:
    """L2: None layer/direction filtered from by_cell in to_dict."""

    def test_none_layer_filtered_from_by_cell(self):
        analysis = _make_analysis([
            _make_assumption(layer=None, direction="D1"),
            _make_assumption(layer="L4", direction="D1"),
        ])
        report = map_assumptions(analysis)
        d = report.to_dict()
        # Only the non-None cell should appear
        assert "L4_D1" in d["by_cell"]
        # None_D1 should be filtered out
        assert "None_D1" not in d["by_cell"]

    def test_none_direction_filtered_from_by_cell(self):
        analysis = _make_analysis([
            _make_assumption(layer="L4", direction=None),
        ])
        report = map_assumptions(analysis)
        d = report.to_dict()
        assert "L4_None" not in d["by_cell"]

    def test_both_none_filtered(self):
        analysis = _make_analysis([
            _make_assumption(layer=None, direction=None),
        ])
        report = map_assumptions(analysis)
        d = report.to_dict()
        assert d["by_cell"] == {}


# -- L4: assumption with None suggested_layer ---------------------------------


class TestNoneSuggestedLayer:
    """L4: Assumptions with None layer/direction should be handled."""

    def test_none_layer_cell_is_none_tuple(self):
        analysis = _make_analysis([
            _make_assumption(layer=None, direction="D1"),
        ])
        report = map_assumptions(analysis)
        bs = report.blind_spots[0]
        assert bs.cell == (None, "D1")
        assert not bs.covered  # (None, D1) not in covered_cells

    def test_none_direction_not_covered(self):
        analysis = _make_analysis([
            _make_assumption(layer="L4", direction=None),
        ])
        report = map_assumptions(analysis)
        bs = report.blind_spots[0]
        assert not bs.covered


# -- L9: lowercase severity not grouped with uppercase ------------------------


class TestLowercaseSeverity:
    """L9: Severity comparison is case-sensitive -- 'high' != 'HIGH'."""

    def test_lowercase_severity_counted_as_other(self):
        analysis = _make_analysis([
            _make_assumption(severity="high"),  # lowercase
        ])
        report = map_assumptions(analysis)
        assert len(report.high_severity_uncovered) == 0
        assert len(report.uncovered) == 1  # still uncovered, just not HIGH

    def test_lowercase_not_in_high_group(self):
        analysis = _make_analysis([
            _make_assumption(severity="high"),
            _make_assumption(severity="HIGH"),
        ])
        report = map_assumptions(analysis)
        by_sev = report.by_severity()
        assert "HIGH" in by_sev
        assert "high" in by_sev  # separate group
        assert len(by_sev["HIGH"]) == 1
        assert len(by_sev["high"]) == 1