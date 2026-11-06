"""Blind-spot and coverage tests for lmtrust.coverage.

These tests exercise documented blind spots (B1–B4) plus contract,
boundary, adversarial, and negative-space scenarios for the
Layer × Direction coverage matrix.
"""

from __future__ import annotations

import ast

import pytest

from lmtrust.coverage import (
    LAYERS,
    DIRECTIONS,
    CoverageMatrix,
    TestItem,
    analyze_coverage_string,
    analyze_coverage,
    _parse_test_file,
    _extract_marker,
    _infer_direction,
    _infer_layer,
)


# ── Helpers ────────────────────────────────────────────────────────────────────


def _decorator_node(source: str) -> ast.expr:
    """Parse a single decorator expression and return the Call node.

    Walks the module body to find the first function definition (skipping
    imports and other top-level statements).
    """
    tree = ast.parse(source)
    func = None
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            func = node
            break
    assert func is not None, "No function definition found in source"
    assert len(func.decorator_list) == 1, "Expected exactly one decorator"
    return func.decorator_list[0]


# ── L0 Smoke ───────────────────────────────────────────────────────────────────


class TestSmoke:
    """L0 smoke tests — basic happy-path behaviour."""

    def test_empty_source_returns_empty_matrix(self):
        """analyze_coverage_string with empty source returns an empty CoverageMatrix."""
        matrix = analyze_coverage_string("")
        assert isinstance(matrix, CoverageMatrix)
        assert matrix.items == []
        assert matrix.covered_count() == 0


# ── L1 Contract ────────────────────────────────────────────────────────────────


class TestContract:
    """L1 contract tests — documented public behaviour."""

    def test_marked_test_extracts_layer_and_direction(self):
        """A properly marked test extracts layer/direction correctly."""
        source = '''
import pytest

class TestContract:
    @pytest.mark.lmtrust(layer="L4", direction="D1")
    def test_overflow_behavior(self):
        pass
'''
        matrix = analyze_coverage_string(source)
        assert len(matrix.items) == 1
        item = matrix.items[0]
        assert item.layer == "L4"
        assert item.direction == "D1"
        assert item.source == "marker"
        assert item.name == "TestContract::test_overflow_behavior"

    def test_extract_marker_returns_none_for_non_lmtrust_decorator(self):
        """_extract_marker returns None for non-lmtrust decorators."""
        dec = _decorator_node(
            '''
import pytest

@staticmethod
def foo():
    pass
'''
        )
        assert _extract_marker(dec) is None

    def test_extract_marker_returns_none_for_other_pytest_mark(self):
        """_extract_marker returns None for pytest.mark.skip etc."""
        dec = _decorator_node(
            '''
import pytest

@pytest.mark.skip(reason="wip")
def foo():
    pass
'''
        )
        assert _extract_marker(dec) is None


# ── L2 Boundary ────────────────────────────────────────────────────────────────


class TestEdgeCases:
    """L2 boundary / edge-case tests."""

    def test_extract_marker_layer_only_returns_none(self):
        """_extract_marker with layer only (no direction) returns None."""
        dec = _decorator_node(
            '''
import pytest

@pytest.mark.lmtrust(layer="L4")
def foo():
    pass
'''
        )
        assert _extract_marker(dec) is None

    def test_extract_marker_direction_only_returns_none(self):
        """_extract_marker with direction only (no layer) returns None."""
        dec = _decorator_node(
            '''
import pytest

@pytest.mark.lmtrust(direction="D1")
def foo():
    pass
'''
        )
        assert _extract_marker(dec) is None

    def test_extract_marker_invalid_layer_returns_none(self):
        """_extract_marker with an invalid layer value (e.g. 'L99') returns None."""
        dec = _decorator_node(
            '''
import pytest

@pytest.mark.lmtrust(layer="L99", direction="D1")
def foo():
    pass
'''
        )
        assert _extract_marker(dec) is None

    def test_extract_marker_invalid_direction_returns_none(self):
        """_extract_marker with an invalid direction value (e.g. 'D99') returns None."""
        dec = _decorator_node(
            '''
import pytest

@pytest.mark.lmtrust(layer="L4", direction="D99")
def foo():
    pass
'''
        )
        assert _extract_marker(dec) is None


# ── L4 Adversarial ─────────────────────────────────────────────────────────────


class TestAdversarial:
    """L4 adversarial tests — unusual / hostile inputs."""

    def test_infer_direction_empty_string_returns_d10(self):
        """_infer_direction with empty string returns D10 (default)."""
        assert _infer_direction("") == "D10"

    def test_infer_direction_no_match_returns_d10(self):
        """_infer_direction with a name that matches no substring returns D10."""
        assert _infer_direction("test_something_random") == "D10"

    def test_infer_direction_overflow_returns_d1_first_match(self):
        """B2: 'overflow' maps to both D1 and D8; first match (D1) wins."""
        # 'overflow' appears at index 2 (-> D1) and index 33 (-> D8) in
        # _NAME_TO_DIRECTION.  The loop returns on the first hit.
        assert _infer_direction("test_overflow") == "D1"


# ── L9 Negative Space ──────────────────────────────────────────────────────────


class TestNegativeSpace:
    """L9 negative-space tests — missing data, empty collections, errors."""

    def test_coverage_matrix_empty_layers_returns_zero_pct(self):
        """CoverageMatrix with empty layers list — coverage_pct returns 0.0."""
        matrix = CoverageMatrix(items=[], layers=[], directions=DIRECTIONS)
        assert matrix.total_cells() == 0
        assert matrix.coverage_pct() == 0.0

    def test_coverage_matrix_empty_directions_returns_zero_pct(self):
        """CoverageMatrix with empty directions list — coverage_pct returns 0.0."""
        matrix = CoverageMatrix(items=[], layers=LAYERS, directions=[])
        assert matrix.total_cells() == 0
        assert matrix.coverage_pct() == 0.0

    def test_parse_test_file_unknown_class_no_markers_drops_tests(self):
        """B3: _parse_test_file with a test class NOT in _CLASS_TO_LAYER
        and no markers — tests are silently dropped (items list is empty).
        """
        source = '''
class TestCustom:
    def test_something(self):
        pass

    def test_another(self):
        pass
'''
        items = _parse_test_file(source)
        assert items == []

    def test_analyze_coverage_string_syntax_error_raises_valueerror(self):
        """B1 (FIXED): analyze_coverage_string now wraps SyntaxError into ValueError,
        consistent with analyze_coverage which catches UnicodeDecodeError.
        """
        source = "def test_bad(:\n    pass\n"
        with pytest.raises(ValueError):
            analyze_coverage_string(source)

    def test_analyze_coverage_nonexistent_file_raises_filenotfound(self):
        """B4: analyze_coverage with a non-existent file —
        FileNotFoundError is NOT caught (only UnicodeDecodeError is).
        This documents the blind spot.
        """
        with pytest.raises(FileNotFoundError):
            analyze_coverage("/nonexistent/path/to/test_file.py")