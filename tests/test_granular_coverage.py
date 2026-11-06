"""test_granular_coverage.py — Tests for function-level coverage (Phase 2).

Tests that target_functions are correctly extracted from test bodies,
that covered_cells_with_functions returns triples, and that map_assumptions
uses function-level matching to avoid false "covered" results.
"""

from __future__ import annotations

import textwrap

import pytest

from lmtrust.coverage import (
    CoverageMatrix,
    TestItem,
    analyze_coverage_string,
    _extract_target_functions,
)
from lmtrust.analyze import AnalysisResult, Assumption, Invariant
from lmtrust.map import map_assumptions, BlindSpotReport


# ── Helpers ────────────────────────────────────────────────────────────────


def _make_assumption(
    function: str = "calculate_damage",
    layer: str = "L4",
    direction: str = "D1",
    severity: str = "HIGH",
) -> Assumption:
    return Assumption(
        type="range",
        function=function,
        line=10,
        description="divisor != 0",
        violation="divisor = 0",
        suggested_layer=layer,
        suggested_direction=direction,
        severity=severity,
    )


def _make_analysis(assumptions: list[Assumption]) -> AnalysisResult:
    return AnalysisResult(source_file="test.py", assumptions=assumptions)


def _parse_ast_func(source: str):
    """Parse a single function from source and return its AST node."""
    import ast
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            return node
    raise ValueError("No function found in source")


# ── L0: Smoke ────────────────────────────────────────────────────────────────


class TestSmoke:
    """L0: Basic functionality."""

    def test_target_functions_default_empty(self):
        """TestItem with no target_functions defaults to empty tuple."""
        item = TestItem(
            name="test_foo", layer="L0", direction="D1",
            source="marker", class_name="TestX", lineno=1,
        )
        assert item.target_functions == ()

    def test_covered_cells_with_functions_exists(self):
        """CoverageMatrix has covered_cells_with_functions method."""
        matrix = CoverageMatrix(items=[])
        assert hasattr(matrix, "covered_cells_with_functions")

    def test_extract_target_functions_exists(self):
        """_extract_target_functions is callable."""
        assert callable(_extract_target_functions)


# ── L1: Contract ────────────────────────────────────────────────────────────


class TestContract:
    """L1: Does it return what it promises?"""

    def test_extract_direct_call(self):
        """Direct function call: calculate_damage(100, 0) → ('calculate_damage',)."""
        node = _parse_ast_func(textwrap.dedent("""\
            def test_foo():
                result = calculate_damage(100, 0)
                assert result == 100
        """))
        result = _extract_target_functions(node)
        assert "calculate_damage" in result

    def test_extract_attribute_call(self):
        """Attribute call: module.helper() → 'helper' extracted."""
        node = _parse_ast_func(textwrap.dedent("""\
            def test_foo():
                result = module.helper(42)
                assert result is not None
        """))
        result = _extract_target_functions(node)
        assert "helper" in result

    def test_extract_method_call(self):
        """Method call: obj.method() → 'method' extracted."""
        node = _parse_ast_func(textwrap.dedent("""\
            def test_foo():
                obj = Calculator()
                result = obj.add(1, 2)
                assert result == 3
        """))
        result = _extract_target_functions(node)
        assert "add" in result

    def test_builtins_filtered(self):
        """Builtins like print, len, str are NOT included."""
        node = _parse_ast_func(textwrap.dedent("""\
            def test_foo():
                print("hello")
                x = len([1, 2, 3])
                y = str(42)
                result = calculate_damage(100, 0)
                assert result == 100
        """))
        result = _extract_target_functions(node)
        assert "print" not in result
        assert "len" not in result
        assert "str" not in result
        assert "calculate_damage" in result

    def test_multiple_functions_extracted(self):
        """Multiple function calls → all extracted."""
        node = _parse_ast_func(textwrap.dedent("""\
            def test_foo():
                a = calculate_damage(100, 0)
                b = process_payment(50)
                assert a + b == 150
        """))
        result = _extract_target_functions(node)
        assert "calculate_damage" in result
        assert "process_payment" in result

    def test_no_calls_returns_empty(self):
        """Test with no function calls → empty tuple."""
        node = _parse_ast_func(textwrap.dedent("""\
            def test_foo():
                x = 1 + 2
                assert x == 3
        """))
        result = _extract_target_functions(node)
        assert result == ()

    def test_covered_cells_with_functions_returns_triples(self):
        """covered_cells_with_functions returns (layer, direction, function) triples."""
        item = TestItem(
            name="test_foo", layer="L4", direction="D1",
            source="marker", class_name="TestX", lineno=1,
            target_functions=("calculate_damage",),
        )
        matrix = CoverageMatrix(items=[item])
        result = matrix.covered_cells_with_functions()
        assert ("L4", "D1", "calculate_damage") in result

    def test_covered_cells_with_functions_wildcard(self):
        """Empty target_functions → wildcard '*' triple."""
        item = TestItem(
            name="test_foo", layer="L4", direction="D1",
            source="marker", class_name="TestX", lineno=1,
            target_functions=(),
        )
        matrix = CoverageMatrix(items=[item])
        result = matrix.covered_cells_with_functions()
        assert ("L4", "D1", "*") in result

    def test_to_dict_includes_target_functions(self):
        """to_dict() includes target_functions in items."""
        item = TestItem(
            name="test_foo", layer="L4", direction="D1",
            source="marker", class_name="TestX", lineno=1,
            target_functions=("foo", "bar"),
        )
        matrix = CoverageMatrix(items=[item])
        d = matrix.to_dict()
        assert d["items"][0]["target_functions"] == ["foo", "bar"]


# ── L2: Boundary ────────────────────────────────────────────────────────────


class TestBoundary:
    """L2: Edge cases."""

    def test_empty_matrix_covered_cells_with_functions(self):
        """Empty matrix → empty set of triples."""
        matrix = CoverageMatrix(items=[])
        assert matrix.covered_cells_with_functions() == set()

    def test_multiple_functions_in_one_test(self):
        """One test calling multiple functions → multiple triples."""
        item = TestItem(
            name="test_foo", layer="L4", direction="D1",
            source="marker", class_name="TestX", lineno=1,
            target_functions=("foo", "bar", "baz"),
        )
        matrix = CoverageMatrix(items=[item])
        result = matrix.covered_cells_with_functions()
        assert ("L4", "D1", "foo") in result
        assert ("L4", "D1", "bar") in result
        assert ("L4", "D1", "baz") in result

    def test_extract_from_async_function(self):
        """Async test functions work."""
        node = _parse_ast_func(textwrap.dedent("""\
            async def test_foo():
                result = await fetch_data()
                assert result is not None
        """))
        result = _extract_target_functions(node)
        assert "fetch_data" in result


# ── L4: Adversarial ─────────────────────────────────────────────────────────


class TestAdversarial:
    """L4: Adversarial — does granular coverage prevent false positives?"""

    def test_same_cell_different_function_not_covered(self):
        """Assumption for 'foo' is NOT covered by test for 'bar' in same cell."""
        # Test covers L4×D1 for function 'bar'
        test_item = TestItem(
            name="test_bar", layer="L4", direction="D1",
            source="marker", class_name="TestX", lineno=1,
            target_functions=("bar",),
        )
        matrix = CoverageMatrix(items=[test_item])

        # Assumption about 'foo' in L4×D1
        analysis = _make_analysis([_make_assumption(function="foo")])
        report = map_assumptions(analysis, matrix)

        # 'foo' is NOT covered by a test for 'bar'
        assert report.uncovered_count == 1
        assert report.covered_count == 0

    def test_same_cell_same_function_covered(self):
        """Assumption for 'foo' IS covered by test for 'foo' in same cell."""
        test_item = TestItem(
            name="test_foo", layer="L4", direction="D1",
            source="marker", class_name="TestX", lineno=1,
            target_functions=("foo",),
        )
        matrix = CoverageMatrix(items=[test_item])

        analysis = _make_analysis([_make_assumption(function="foo")])
        report = map_assumptions(analysis, matrix)

        assert report.covered_count == 1
        assert report.uncovered_count == 0

    def test_wildcard_covers_any_function(self):
        """Test with no target_functions (wildcard '*') covers any function."""
        test_item = TestItem(
            name="test_foo", layer="L4", direction="D1",
            source="marker", class_name="TestX", lineno=1,
            target_functions=(),  # wildcard
        )
        matrix = CoverageMatrix(items=[test_item])

        analysis = _make_analysis([_make_assumption(function="anything")])
        report = map_assumptions(analysis, matrix)

        # Wildcard covers any function in the cell
        assert report.covered_count == 1
        assert report.uncovered_count == 0

    def test_no_coverage_matrix_all_uncovered(self):
        """No coverage matrix → all assumptions uncovered."""
        analysis = _make_analysis([_make_assumption(function="foo")])
        report = map_assumptions(analysis, None)
        assert report.uncovered_count == 1

    def test_different_cell_not_covered(self):
        """Assumption in L4×D1, test in L0×D1 → not covered."""
        test_item = TestItem(
            name="test_foo", layer="L0", direction="D1",
            source="marker", class_name="TestX", lineno=1,
            target_functions=("foo",),
        )
        matrix = CoverageMatrix(items=[test_item])

        analysis = _make_analysis([_make_assumption(function="foo", layer="L4")])
        report = map_assumptions(analysis, matrix)

        assert report.uncovered_count == 1


# ── L9: Negative Space ──────────────────────────────────────────────────────


class TestNegativeSpace:
    """L9: What should NOT happen?"""

    def test_backward_compatibility_no_target_functions(self):
        """Old tests without target_functions still work with cell-level coverage."""
        test_item = TestItem(
            name="test_foo", layer="L4", direction="D1",
            source="marker", class_name="TestX", lineno=1,
            # No target_functions — defaults to ()
        )
        matrix = CoverageMatrix(items=[test_item])

        # Cell-level coverage still works
        assert ("L4", "D1") in matrix.covered_cells()
        # Wildcard in function-level
        assert ("L4", "D1", "*") in matrix.covered_cells_with_functions()

    def test_covered_cells_unchanged(self):
        """covered_cells() still returns (layer, direction) pairs only."""
        item = TestItem(
            name="test_foo", layer="L4", direction="D1",
            source="marker", class_name="TestX", lineno=1,
            target_functions=("foo",),
        )
        matrix = CoverageMatrix(items=[item])
        cells = matrix.covered_cells()
        assert cells == {("L4", "D1")}
        # No triples in covered_cells
        for cell in cells:
            assert len(cell) == 2

    def test_integration_analyze_coverage_string_extracts_functions(self):
        """Full pipeline: analyze_coverage_string extracts target_functions from real test code."""
        source = textwrap.dedent("""\
            import pytest

            class TestAdversarial:
                @pytest.mark.lmtrust(layer="L4", direction="D1")
                def test_division_by_zero(self):
                    result = calculate_damage(100, 0)
                    assert result is not None
        """)
        matrix = analyze_coverage_string(source)
        assert len(matrix.items) == 1
        item = matrix.items[0]
        assert "calculate_damage" in item.target_functions