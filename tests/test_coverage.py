"""tests/test_coverage.py — dogfood tests for coverage.py."""

import pytest

from lmtrust.coverage import (
    CoverageMatrix,
    TestItem,
    analyze_coverage_string,
    _extract_marker,
    _infer_layer,
    _infer_direction,
)
import ast


# ── Marker extraction ────────────────────────────────────────────────────────


class TestExtractMarker:
    """Tests for _extract_marker — the AST marker parser."""

    def _parse_decorator(self, code):
        tree = ast.parse(code)
        func = tree.body[0]
        return func.decorator_list[0]

    def test_extracts_layer_and_direction(self):
        code = '''
@pytest.mark.lmtrust(layer="L4", direction="D1")
def test_foo():
    pass
'''
        dec = self._parse_decorator(code)
        result = _extract_marker(dec)
        assert result == ("L4", "D1")

    def test_returns_none_for_non_lmtrust_marker(self):
        code = '''
@pytest.mark.skip
def test_foo():
    pass
'''
        dec = self._parse_decorator(code)
        result = _extract_marker(dec)
        assert result is None

    def test_returns_none_for_no_decorator(self):
        code = '''
def test_foo():
    pass
'''
        tree = ast.parse(code)
        func = tree.body[0]
        assert func.decorator_list == []
        # No decorator -> _extract_marker not called

    def test_returns_none_if_layer_missing(self):
        code = '''
@pytest.mark.lmtrust(direction="D1")
def test_foo():
    pass
'''
        dec = self._parse_decorator(code)
        result = _extract_marker(dec)
        assert result is None

    def test_returns_none_if_direction_missing(self):
        code = '''
@pytest.mark.lmtrust(layer="L4")
def test_foo():
    pass
'''
        dec = self._parse_decorator(code)
        result = _extract_marker(dec)
        assert result is None


# ── Fallback inference ───────────────────────────────────────────────────────


class TestInferLayer:
    def test_smoke(self):
        assert _infer_layer("TestSmoke") == "L0"

    def test_adversarial(self):
        assert _infer_layer("TestAdversarial") == "L4"

    def test_unknown_class(self):
        assert _infer_layer("TestCustom") is None


class TestInferDirection:
    def test_nan_infers_d1(self):
        assert _infer_direction("test_nan_crit") == "D1"

    def test_state_infers_d2(self):
        assert _infer_direction("test_state_transition") == "D2"

    def test_invariant_infers_d10(self):
        assert _infer_direction("test_invariant_nonnegative") == "D10"

    def test_unknown_defaults_to_d10(self):
        assert _infer_direction("test_something_random") == "D10"


# ── Full coverage analysis ───────────────────────────────────────────────────


class TestAnalyzeCoverage:
    """Integration: parse a full test file."""

    def test_with_markers(self, sample_test_with_markers):
        matrix = analyze_coverage_string(sample_test_with_markers)

        assert len(matrix.items) == 3
        # All items should be from markers
        assert all(item.source == "marker" for item in matrix.items)

        # Check specific items
        items_by_name = {item.name: item for item in matrix.items}
        assert items_by_name["TestAdversarial::test_nan_crit_produces_nan"].layer == "L4"
        assert items_by_name["TestAdversarial::test_nan_crit_produces_nan"].direction == "D1"
        assert items_by_name["TestAdversarial::test_negative_armor"].direction == "D2"
        assert items_by_name["TestSmoke::test_callable"].layer == "L0"

    def test_without_markers_uses_fallback(self, sample_test_without_markers):
        matrix = analyze_coverage_string(sample_test_without_markers)

        assert len(matrix.items) == 3
        # All items should be inferred
        assert all(item.source == "inferred" for item in matrix.items)

        # TestSmoke -> L0
        smoke_items = [i for i in matrix.items if i.class_name == "TestSmoke"]
        assert all(i.layer == "L0" for i in smoke_items)

        # TestEdgeCases -> L2
        edge_items = [i for i in matrix.items if i.class_name == "TestEdgeCases"]
        assert all(i.layer == "L2" for i in edge_items)

        # TestState -> L5
        state_items = [i for i in matrix.items if i.class_name == "TestState"]
        assert all(i.layer == "L5" for i in state_items)

    def test_mixed_markers_and_fallback(self):
        """Some tests have markers, some don't."""
        source = '''\
import pytest

class TestAdversarial:
    @pytest.mark.lmtrust(layer="L4", direction="D1")
    def test_with_marker(self):
        pass

    def test_without_marker_nan(self):
        pass
'''
        matrix = analyze_coverage_string(source)
        assert len(matrix.items) == 2

        marker_item = next(i for i in matrix.items if i.name.endswith("test_with_marker"))
        assert marker_item.source == "marker"
        assert marker_item.layer == "L4"
        assert marker_item.direction == "D1"

        inferred_item = next(i for i in matrix.items if i.name.endswith("test_without_marker_nan"))
        assert inferred_item.source == "inferred"
        assert inferred_item.layer == "L4"  # from class name

    def test_empty_file(self):
        matrix = analyze_coverage_string("")
        assert len(matrix.items) == 0
        assert matrix.covered_count() == 0

    def test_non_test_functions_ignored(self):
        source = '''\
class TestSmoke:
    def helper_method(self):
        pass

    def test_actual(self):
        pass

def standalone_function():
    pass
'''
        matrix = analyze_coverage_string(source)
        assert len(matrix.items) == 1
        assert matrix.items[0].name == "TestSmoke::test_actual"


# ── CoverageMatrix queries ───────────────────────────────────────────────────


class TestCoverageMatrix:
    def _make_matrix(self, items):
        return CoverageMatrix(items=items)

    def test_covered_cells(self):
        items = [
            TestItem(name="t1", layer="L0", direction="D1", source="marker", class_name="C", lineno=1),
            TestItem(name="t2", layer="L4", direction="D2", source="marker", class_name="C", lineno=2),
        ]
        matrix = self._make_matrix(items)
        assert matrix.covered_cells() == {("L0", "D1"), ("L4", "D2")}

    def test_uncovered(self):
        items = [
            TestItem(name="t1", layer="L0", direction="D1", source="marker", class_name="C", lineno=1),
        ]
        matrix = self._make_matrix(items)
        uncovered = matrix.uncovered()
        assert ("L0", "D1") not in uncovered
        assert ("L4", "D2") in uncovered
        assert len(uncovered) == matrix.total_cells() - 1

    def test_coverage_pct(self):
        items = [
            TestItem(name="t1", layer="L0", direction="D1", source="marker", class_name="C", lineno=1),
        ]
        matrix = self._make_matrix(items)
        expected_pct = 1 / (11 * 10) * 100
        assert abs(matrix.coverage_pct() - expected_pct) < 0.01

    def test_to_markdown_contains_layers(self):
        items = [
            TestItem(name="t1", layer="L0", direction="D1", source="marker", class_name="C", lineno=1),
        ]
        matrix = self._make_matrix(items)
        md = matrix.to_markdown()
        assert "L0" in md
        assert "D1" in md
        assert "Coverage:" in md

    def test_to_dict(self):
        items = [
            TestItem(name="t1", layer="L0", direction="D1", source="marker", class_name="C", lineno=1),
        ]
        matrix = self._make_matrix(items)
        d = matrix.to_dict()
        assert d["covered_count"] == 1
        assert d["total_cells"] == 110
        assert len(d["items"]) == 1
        assert d["items"][0]["name"] == "t1"

    def test_marker_and_inferred_counts(self):
        items = [
            TestItem(name="t1", layer="L0", direction="D1", source="marker", class_name="C", lineno=1),
            TestItem(name="t2", layer="L4", direction="D2", source="inferred", class_name="C", lineno=2),
        ]
        matrix = self._make_matrix(items)
        assert matrix.marker_count() == 1
        assert matrix.inferred_count() == 1