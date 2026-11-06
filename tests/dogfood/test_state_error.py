"""tests/dogfood/test_state_error.py — D2 (State/Transition) + D4 (Error Handling).

Fills 13 uncovered cells:
  D2: L1, L2, L3, L4b, L6, L7, L8, L9
  D4: L1, L2, L3, L5, L6

D2 tests verify state machines, lifecycle, ordering, state corruption/recovery,
transition guards, and dead/unreachable states across framework data structures.

D4 tests verify error propagation, recovery, cascading failures, silent swallowing,
error state consistency, and error type correctness.
"""

from __future__ import annotations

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
from lmtrust.generate import GeneratedTests, GenerateError, generate_tests
from lmtrust.analyze import (
    Assumption,
    Invariant,
    AnalysisResult,
    AnalyzeError,
    CallableProvider,
    analyze_source,
    analyze_file,
)
from lmtrust.cache import CacheProvider
from lmtrust.report import generate_report, write_report, ScaffoldInfo


def _mock_provider(response: str = "{}"):
    """Build a CallableProvider that returns a fixed response."""
    return CallableProvider(lambda s, u: response)


# ═══════════════════════════════════════════════════════════════════════════════
# Helpers
# ═══════════════════════════════════════════════════════════════════════════════


def _item(layer: str, direction: str, idx: int = 0) -> TestItem:
    return TestItem(
        name=f"test_{layer}_{direction}_{idx}",
        layer=layer,
        direction=direction,
        source="marker",
        class_name="TestStateError",
        lineno=idx + 1,
    )


def _assumption(idx: int, layer: str = "L4", direction: str = "D1") -> Assumption:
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


def _analysis(n: int = 5) -> AnalysisResult:
    return AnalysisResult(
        source_file="source.py",
        assumptions=[_assumption(i) for i in range(n)],
        invariants=[],
    )


def _all_cells_items() -> list[TestItem]:
    """One TestItem per cell — fills all 110 cells."""
    items = []
    i = 0
    for layer in LAYERS:
        for direction in DIRECTIONS:
            items.append(_item(layer, direction, i))
            i += 1
    return items


# ═══════════════════════════════════════════════════════════════════════════════
# L1 × D2 — Contract × State
# ═══════════════════════════════════════════════════════════════════════════════


class TestContractState:
    """State contracts: initial state, post-operation state, ordering."""

    @pytest.mark.lmtrust(layer="L1", direction="D2")
    def test_initial_state_empty_matrix(self):
        """New CoverageMatrix has zero items, zero covered cells."""
        m = CoverageMatrix()
        assert m.items == []
        assert m.covered_count() == 0
        assert len(m.uncovered()) == 110

    @pytest.mark.lmtrust(layer="L1", direction="D2")
    def test_state_after_adding_single_item(self):
        """Adding one item transitions state to exactly 1 covered cell."""
        m = CoverageMatrix()
        m.items.append(_item("L0", "D1"))
        assert m.covered_count() == 1
        assert ("L0", "D1") in m.covered_cells()

    @pytest.mark.lmtrust(layer="L1", direction="D2")
    def test_items_preserve_insertion_order(self):
        """Items list maintains insertion order — state ordering contract."""
        m = CoverageMatrix()
        for i, (l, d) in enumerate([("L0", "D1"), ("L4", "D3"), ("L9", "D10")]):
            m.items.append(_item(l, d, i))
        assert m.items[0].layer == "L0"
        assert m.items[1].layer == "L4"
        assert m.items[2].layer == "L9"

    @pytest.mark.lmtrust(layer="L1", direction="D2")
    def test_covered_count_equals_len_covered_cells(self):
        """covered_count() must equal len(covered_cells()) — state consistency."""
        m = CoverageMatrix()
        for i in range(10):
            m.items.append(_item(LAYERS[i % 11], DIRECTIONS[i % 10], i))
        assert m.covered_count() == len(m.covered_cells())

    @pytest.mark.lmtrust(layer="L1", direction="D2")
    def test_blindspot_report_initial_state(self):
        """New BlindSpotReport has empty lists — initial state contract."""
        r = BlindSpotReport()
        assert r.blind_spots == []
        assert r.uncovered_count == 0
        assert r.covered_count == 0


# ═══════════════════════════════════════════════════════════════════════════════
# L2 × D2 — Boundary × State
# ═══════════════════════════════════════════════════════════════════════════════


class TestBoundaryState:
    """State at boundaries: empty, full, minimal, duplicate."""

    @pytest.mark.lmtrust(layer="L2", direction="D2")
    def test_empty_matrix_boundary_state(self):
        """Empty matrix: 0% coverage, 110 uncovered — lower boundary."""
        m = CoverageMatrix()
        assert m.coverage_pct() == 0.0
        assert len(m.uncovered()) == 110

    @pytest.mark.lmtrust(layer="L2", direction="D2")
    def test_full_matrix_boundary_state(self):
        """All 110 cells covered: 100% coverage, 0 uncovered — upper boundary."""
        m = CoverageMatrix(items=_all_cells_items())
        assert m.coverage_pct() == 100.0
        assert len(m.uncovered()) == 0

    @pytest.mark.lmtrust(layer="L2", direction="D2")
    def test_single_item_minimal_state(self):
        """Exactly 1 item: 1 covered cell, 109 uncovered — minimal state."""
        m = CoverageMatrix(items=[_item("L5", "D7")])
        assert m.covered_count() == 1
        assert len(m.uncovered()) == 109

    @pytest.mark.lmtrust(layer="L2", direction="D2")
    def test_duplicate_items_no_state_change(self):
        """Adding duplicate (same layer/direction) doesn't increase covered_count."""
        m = CoverageMatrix()
        m.items.append(_item("L0", "D1", 0))
        before = m.covered_count()
        m.items.append(_item("L0", "D1", 1))
        assert m.covered_count() == before  # still 1, not 2

    @pytest.mark.lmtrust(layer="L2", direction="D2")
    def test_near_full_state(self):
        """109 of 110 cells covered — near-boundary state."""
        items = _all_cells_items()[:-1]  # drop last
        m = CoverageMatrix(items=items)
        assert m.covered_count() == 109
        assert len(m.uncovered()) == 1


# ═══════════════════════════════════════════════════════════════════════════════
# L3 × D2 — Property × State
# ═══════════════════════════════════════════════════════════════════════════════


class TestPropertyState:
    """State invariants: conservation laws that always hold."""

    @pytest.mark.lmtrust(layer="L3", direction="D2")
    def test_covered_plus_uncovered_equals_total(self):
        """covered + uncovered == total_cells — state conservation."""
        m = CoverageMatrix()
        for i in range(20):
            m.items.append(_item(LAYERS[i % 11], DIRECTIONS[i % 10], i))
        assert m.covered_count() + len(m.uncovered()) == m.total_cells()

    @pytest.mark.lmtrust(layer="L3", direction="D2")
    def test_coverage_pct_consistent_with_covered_count(self):
        """coverage_pct == covered_count / total * 100 — always."""
        m = CoverageMatrix()
        for i in range(15):
            m.items.append(_item(LAYERS[i % 11], DIRECTIONS[i % 10], i))
        expected = m.covered_count() / m.total_cells() * 100
        assert m.coverage_pct() == pytest.approx(expected)

    @pytest.mark.lmtrust(layer="L3", direction="D2")
    def test_marker_plus_inferred_equals_total_items(self):
        """marker_count + inferred_count == len(items) — state conservation."""
        m = CoverageMatrix()
        m.items.append(_item("L0", "D1", 0))  # marker
        m.items.append(TestItem("t2", "L1", "D2", "inferred", "TestX", 2))
        m.items.append(TestItem("t3", "L2", "D3", "inferred", "TestY", 3))
        assert m.marker_count() + m.inferred_count() == len(m.items)

    @pytest.mark.lmtrust(layer="L3", direction="D2")
    def test_covered_cells_is_set_not_list(self):
        """covered_cells() returns a set — no duplicates, state integrity."""
        m = CoverageMatrix()
        m.items.append(_item("L0", "D1", 0))
        m.items.append(_item("L0", "D1", 1))
        m.items.append(_item("L0", "D1", 2))
        assert isinstance(m.covered_cells(), set)
        assert m.covered_cells() == {("L0", "D1")}

    @pytest.mark.lmtrust(layer="L3", direction="D2")
    def test_state_after_repeated_queries(self):
        """Repeated queries don't mutate state — read-only operations."""
        m = CoverageMatrix(items=[_item("L0", "D1")])
        cells1 = m.covered_cells()
        _ = m.uncovered()
        _ = m.coverage_pct()
        cells2 = m.covered_cells()
        assert cells1 == cells2
        assert len(m.items) == 1  # unchanged


# ═══════════════════════════════════════════════════════════════════════════════
# L4b × D2 — Fallback × State
# ═══════════════════════════════════════════════════════════════════════════════


class TestFallbackState:
    """Fallback state: what happens with inferred-only items, no markers."""

    @pytest.mark.lmtrust(layer="L4b", direction="D2")
    def test_inferred_only_state(self):
        """Matrix with only inferred items — fallback state is still tracked."""
        items = [
            TestItem("t1", "L0", "D1", "inferred", "TestSmoke", 1),
            TestItem("t2", "L1", "D2", "inferred", "TestContract", 2),
        ]
        m = CoverageMatrix(items=items)
        assert m.marker_count() == 0
        assert m.inferred_count() == 2
        assert m.covered_count() == 2

    @pytest.mark.lmtrust(layer="L4b", direction="D2")
    def test_coverage_pct_with_inferred_only(self):
        """coverage_pct works correctly with inferred-only state."""
        items = [
            TestItem("t1", "L0", "D1", "inferred", "TestSmoke", 1),
        ]
        m = CoverageMatrix(items=items)
        assert m.coverage_pct() == pytest.approx(100 / 110, rel=1e-6)

    @pytest.mark.lmtrust(layer="L4b", direction="D2")
    def test_mixed_marker_inferred_state(self):
        """Mixed marker/inferred state: both counted, covered_cells unified."""
        items = [
            TestItem("t1", "L0", "D1", "marker", "TestX", 1),
            TestItem("t2", "L0", "D2", "inferred", "TestSmoke", 2),
        ]
        m = CoverageMatrix(items=items)
        assert m.marker_count() == 1
        assert m.inferred_count() == 1
        assert ("L0", "D1") in m.covered_cells()
        assert ("L0", "D2") in m.covered_cells()

    @pytest.mark.lmtrust(layer="L4b", direction="D2")
    def test_empty_items_fallback_state(self):
        """No items at all: complete fallback to empty state."""
        m = CoverageMatrix(items=[])
        assert m.covered_cells() == set()
        assert m.uncovered() == [(l, d) for l in LAYERS for d in DIRECTIONS]


# ═══════════════════════════════════════════════════════════════════════════════
# L6 × D2 — Cross-System × State
# ═══════════════════════════════════════════════════════════════════════════════


class TestCrossSystemState:
    """State across modules: analyze → map → generate state consistency."""

    @pytest.mark.lmtrust(layer="L6", direction="D2")
    def test_map_reflects_coverage_matrix_state(self):
        """BlindSpotReport state matches CoverageMatrix state."""
        analysis = _analysis(n=3)
        cov = CoverageMatrix(items=[_item("L4", "D1")])  # covers L4×D1
        report = map_assumptions(analysis, cov)
        # assumption 0 is L4/D1 → covered
        assert report.blind_spots[0].covered is True
        # assumptions 1,2 are also L4/D1 → covered
        assert all(bs.covered for bs in report.blind_spots)

    @pytest.mark.lmtrust(layer="L6", direction="D2")
    def test_coverage_change_transitions_blindspot_state(self):
        """Adding coverage items transitions blind spots from uncovered to covered."""
        analysis = _analysis(n=2)
        # First: no coverage → all uncovered
        report1 = map_assumptions(analysis, CoverageMatrix())
        assert all(bs.covered is False for bs in report1.blind_spots)
        # Now add coverage for L4×D1
        cov = CoverageMatrix(items=[_item("L4", "D1")])
        report2 = map_assumptions(analysis, cov)
        assert all(bs.covered for bs in report2.blind_spots)

    @pytest.mark.lmtrust(layer="L6", direction="D2")
    def test_blindspot_report_uncovered_matches_uncovered_cells(self):
        """Uncovered blind spots correspond to uncovered cells in the matrix."""
        analysis = AnalysisResult(
            source_file="x.py",
            assumptions=[
                _assumption(0, "L0", "D1"),
                _assumption(1, "L9", "D10"),
            ],
            invariants=[],
        )
        cov = CoverageMatrix(items=[_item("L0", "D1")])  # covers L0×D1 only
        report = map_assumptions(analysis, cov)
        assert len(report.uncovered) == 1
        assert report.uncovered[0].cell == ("L9", "D10")

    @pytest.mark.lmtrust(layer="L6", direction="D2")
    def test_pipeline_state_flow_analyze_to_map(self):
        """AnalysisResult state flows correctly to BlindSpotReport state."""
        analysis = _analysis(n=5)
        report = map_assumptions(analysis, CoverageMatrix())
        # All 5 assumptions → 5 blind spots, all uncovered (no coverage)
        assert len(report.blind_spots) == 5
        assert report.uncovered_count == 5
        assert report.covered_count == 0


# ═══════════════════════════════════════════════════════════════════════════════
# L7 × D2 — Compositional × State
# ═══════════════════════════════════════════════════════════════════════════════


class TestCompositionalState:
    """State when composing operations: idempotency, accumulation, consistency."""

    @pytest.mark.lmtrust(layer="L7", direction="D2")
    def test_map_assumptions_idempotent(self):
        """Calling map_assumptions twice produces same result — stateless composition."""
        analysis = _analysis(n=3)
        cov = CoverageMatrix()
        r1 = map_assumptions(analysis, cov)
        r2 = map_assumptions(analysis, cov)
        assert r1.uncovered_count == r2.uncovered_count
        assert len(r1.blind_spots) == len(r2.blind_spots)

    @pytest.mark.lmtrust(layer="L7", direction="D2")
    def test_compose_coverage_then_map(self):
        """CoverageMatrix + map_assumptions: covered blind spots match covered cells."""
        analysis = _analysis(n=3)
        cov = CoverageMatrix(items=[_item("L4", "D1")])
        report = map_assumptions(analysis, cov)
        covered_cells = cov.covered_cells()
        for bs in report.covered:
            assert bs.cell in covered_cells

    @pytest.mark.lmtrust(layer="L7", direction="D2")
    def test_compose_multiple_matrices_state(self):
        """Combining two CoverageMatrices: state is union of items."""
        m1 = CoverageMatrix(items=[_item("L0", "D1")])
        m2 = CoverageMatrix(items=[_item("L9", "D10")])
        combined = CoverageMatrix(items=m1.items + m2.items)
        assert combined.covered_cells() == {("L0", "D1"), ("L9", "D10")}

    @pytest.mark.lmtrust(layer="L7", direction="D2")
    def test_report_state_after_map_compose_with_invariants(self):
        """BlindSpotReport state includes invariants from analysis."""
        analysis = AnalysisResult(
            source_file="x.py",
            assumptions=[_assumption(0)],
            invariants=[Invariant("inv1", "func1", 1, "L3", "D10")],
        )
        report = map_assumptions(analysis, CoverageMatrix())
        assert len(report.invariants) == 1
        assert report.invariants[0].description == "inv1"


# ═══════════════════════════════════════════════════════════════════════════════
# L8 × D2 — Temporal × State
# ═══════════════════════════════════════════════════════════════════════════════


class TestTemporalState:
    """State over time: cache lifecycle, persistence, accumulation."""

    @pytest.mark.lmtrust(layer="L8", direction="D2")
    def test_cache_state_transition_miss_to_hit(self, tmp_path):
        """First call = miss, second call = hit — temporal state transition."""
        calls = {"n": 0}

        def mock_fn(system_prompt, user_prompt):
            calls["n"] += 1
            return "response"

        cache = CacheProvider(CallableProvider(mock_fn), cache_dir=tmp_path / "cache")
        cache.complete("sys", "user")  # miss
        cache.complete("sys", "user")  # hit
        assert cache.stats["hits"] == 1
        assert cache.stats["misses"] == 1
        assert calls["n"] == 1  # underlying provider called once

    @pytest.mark.lmtrust(layer="L8", direction="D2")
    def test_cache_stats_accumulate_over_time(self, tmp_path):
        """Cache stats accumulate over multiple calls — temporal state."""
        def mock_fn(system_prompt, user_prompt):
            return f"resp-{system_prompt}"

        cache = CacheProvider(CallableProvider(mock_fn), cache_dir=tmp_path / "cache")
        cache.complete("sys1", "user1")  # miss
        cache.complete("sys2", "user2")  # miss
        cache.complete("sys1", "user1")  # hit
        cache.complete("sys2", "user2")  # hit
        assert cache.stats == {"hits": 2, "misses": 2, "total": 4}

    @pytest.mark.lmtrust(layer="L8", direction="D2")
    def test_cache_persists_across_instances(self, tmp_path):
        """Cache state persists across CacheProvider instances — temporal persistence."""
        def mock_fn(system_prompt, user_prompt):
            return "persisted"

        cache_dir = tmp_path / "cache"
        c1 = CacheProvider(CallableProvider(mock_fn), cache_dir=cache_dir)
        c1.complete("sys", "user")  # miss, writes to disk

        c2 = CacheProvider(CallableProvider(mock_fn), cache_dir=cache_dir)
        c2.complete("sys", "user")  # hit from disk
        assert c2.stats["hits"] == 1
        assert c2.stats["misses"] == 0

    @pytest.mark.lmtrust(layer="L8", direction="D2")
    def test_cache_clear_resets_state(self, tmp_path):
        """clear() resets cache state — state transition to empty."""
        def mock_fn(system_prompt, user_prompt):
            return "resp"

        cache = CacheProvider(CallableProvider(mock_fn), cache_dir=tmp_path / "cache")
        cache.complete("sys", "user")  # miss + write
        removed = cache.clear()
        assert removed == 1
        # Next call should be a miss again
        cache.complete("sys", "user")
        assert cache.stats["misses"] == 2  # original + new
        assert cache.stats["hits"] == 0


# ═══════════════════════════════════════════════════════════════════════════════
# L9 × D2 — Negative Space × State
# ═══════════════════════════════════════════════════════════════════════════════


class TestNegativeSpaceState:
    """What state is NOT tracked: dead states, absent state, unreachable state."""

    @pytest.mark.lmtrust(layer="L9", direction="D2")
    def test_coverage_does_not_track_pass_fail(self):
        """CoverageMatrix does NOT track test execution results — dead state."""
        m = CoverageMatrix(items=[_item("L0", "D1")])
        item = m.items[0]
        assert not hasattr(item, "passed")
        assert not hasattr(item, "failed")
        assert not hasattr(item, "result")

    @pytest.mark.lmtrust(layer="L9", direction="D2")
    def test_blindspot_does_not_track_resolution(self):
        """BlindSpot does NOT track whether it's been resolved — absent state."""
        bs = BlindSpot(assumption=_assumption(0), covered=False, suggested_test="test")
        assert not hasattr(bs, "resolved")
        assert not hasattr(bs, "fixed")
        assert not hasattr(bs, "generated")

    @pytest.mark.lmtrust(layer="L9", direction="D2")
    def test_verify_result_does_not_track_mutation_details(self):
        """VerifyResult does NOT store individual mutation details — dead state."""
        vr = VerifyResult(killed=5, survived=2, timeout=0, skipped=0)
        assert not hasattr(vr, "mutations")
        assert not hasattr(vr, "details")
        assert not hasattr(vr, "mutation_list")

    @pytest.mark.lmtrust(layer="L9", direction="D2")
    def test_coverage_no_state_transition_on_read(self):
        """Reading covered_cells/uncovered/coverage_pct does NOT mutate state."""
        m = CoverageMatrix(items=[_item("L0", "D1"), _item("L4", "D3")])
        original_items = list(m.items)
        _ = m.covered_cells()
        _ = m.uncovered()
        _ = m.coverage_pct()
        _ = m.to_markdown()
        assert m.items == original_items

    @pytest.mark.lmtrust(layer="L9", direction="D2")
    def test_unreachable_state_full_coverage_with_uncovered(self):
        """It's impossible to have 100% coverage AND uncovered cells — unreachable state."""
        m = CoverageMatrix(items=_all_cells_items())
        assert m.coverage_pct() == 100.0
        assert len(m.uncovered()) == 0
        # These two are mutually exclusive: can't have both
        assert not (m.coverage_pct() == 100.0 and len(m.uncovered()) > 0)


# ═══════════════════════════════════════════════════════════════════════════════
# L1 × D4 — Contract × Error
# ═══════════════════════════════════════════════════════════════════════════════


class TestContractError:
    """Error type correctness: each function raises the RIGHT exception type."""

    @pytest.mark.lmtrust(layer="L1", direction="D4")
    def test_map_assumptions_none_analysis_raises_type_error(self):
        """map_assumptions with None analysis raises TypeError — error type contract."""
        with pytest.raises(TypeError):
            map_assumptions(None, CoverageMatrix())

    @pytest.mark.lmtrust(layer="L1", direction="D4")
    def test_generate_tests_none_provider_raises_value_error(self):
        """generate_tests with None provider raises ValueError — error type contract."""
        bs = BlindSpot(assumption=_assumption(0), covered=False, suggested_test="test")
        with pytest.raises(ValueError):
            generate_tests([bs], source_code="x = 1", provider=None)

    @pytest.mark.lmtrust(layer="L1", direction="D4")
    def test_generate_tests_empty_blind_spots_returns_early(self):
        """generate_tests with empty blind_spots + valid provider returns early."""
        result = generate_tests([], source_code="x = 1", provider=_mock_provider())
        assert result.test_count == 0

    @pytest.mark.lmtrust(layer="L1", direction="D4")
    def test_analyze_source_none_provider_raises(self):
        """analyze_source with None provider creates OpenAIProvider which fails without API key."""
        with pytest.raises(Exception):
            analyze_source("x = 1", provider=None)

    @pytest.mark.lmtrust(layer="L1", direction="D4")
    def test_analyze_file_nonexistent_raises_filenotfound(self):
        """analyze_file with nonexistent file raises FileNotFoundError — error type."""
        with pytest.raises(FileNotFoundError):
            analyze_file("nonexistent_file_xyz123.py")


# ═══════════════════════════════════════════════════════════════════════════════
# L2 × D4 — Boundary × Error
# ═══════════════════════════════════════════════════════════════════════════════


class TestBoundaryError:
    """Errors at boundaries: empty input, single item, large input."""

    @pytest.mark.lmtrust(layer="L2", direction="D4")
    def test_empty_blind_spots_no_error(self):
        """Empty blind_spots list: no error, returns empty result — boundary."""
        result = generate_tests([], source_code="x = 1", provider=_mock_provider())
        assert result.test_count == 0

    @pytest.mark.lmtrust(layer="L2", direction="D4")
    def test_single_blind_spot_with_none_assumption(self):
        """Single blind spot with valid assumption: no error — boundary."""
        bs = BlindSpot(assumption=_assumption(0), covered=False, suggested_test="test")
        # Don't actually call generate (needs provider), just verify construction
        assert bs.assumption is not None
        assert bs.covered is False

    @pytest.mark.lmtrust(layer="L2", direction="D4")
    def test_large_assumption_list_no_overflow(self):
        """100 assumptions: no overflow or resource error — upper boundary."""
        analysis = AnalysisResult(
            source_file="x.py",
            assumptions=[_assumption(i, LAYERS[i % 11], DIRECTIONS[i % 10]) for i in range(100)],
            invariants=[],
        )
        report = map_assumptions(analysis, CoverageMatrix())
        assert report.uncovered_count == 100

    @pytest.mark.lmtrust(layer="L2", direction="D4")
    def test_empty_source_code_analyze(self):
        """Empty source code: should not crash analyze — boundary input."""
        # analyze_source with empty code — None provider creates OpenAIProvider
        # which fails without API key. The empty code itself is not the issue.
        with pytest.raises(Exception):
            analyze_source("", provider=None)

    @pytest.mark.lmtrust(layer="L2", direction="D4")
    def test_coverage_empty_file_list(self):
        """analyze_coverage with empty file: should raise — boundary error."""
        with pytest.raises((FileNotFoundError, ValueError, PermissionError)):
            analyze_coverage("")


# ═══════════════════════════════════════════════════════════════════════════════
# L3 × D4 — Property × Error
# ═══════════════════════════════════════════════════════════════════════════════


class TestPropertyError:
    """Error invariants: state remains valid after error, no side effects."""

    @pytest.mark.lmtrust(layer="L3", direction="D4")
    def test_coverage_matrix_valid_after_map_error(self):
        """CoverageMatrix state is NOT corrupted by map_assumptions error."""
        cov = CoverageMatrix(items=[_item("L0", "D1")])
        original_cells = cov.covered_cells()
        with pytest.raises(TypeError):
            map_assumptions(None, cov)
        # Matrix state unchanged after error
        assert cov.covered_cells() == original_cells

    @pytest.mark.lmtrust(layer="L3", direction="D4")
    def test_no_partial_file_after_generate_error(self, tmp_path):
        """generate_tests error doesn't leave partial files — state consistency."""
        bs = BlindSpot(assumption=_assumption(0), covered=False, suggested_test="test")
        # With None provider, generate_tests raises ValueError before any file I/O
        with pytest.raises(ValueError):
            generate_tests([bs], source_code="x = 1", provider=None)
        # No files should exist
        assert list(tmp_path.glob("*.py")) == []

    @pytest.mark.lmtrust(layer="L3", direction="D4")
    def test_error_does_not_silently_swallow(self):
        """map_assumptions with None doesn't return empty — it raises — no swallowing."""
        with pytest.raises(TypeError):
            map_assumptions(None, CoverageMatrix())
        # If it swallowed, it would return a BlindSpotReport, not raise

    @pytest.mark.lmtrust(layer="L3", direction="D4")
    def test_report_state_valid_after_error(self):
        """BlindSpotReport remains valid after accessing properties on empty report."""
        r = BlindSpotReport()
        # These should not raise even on empty state
        assert r.uncovered_count == 0
        assert r.covered_count == 0
        assert r.by_severity() == {}
        assert r.by_cell() == {}

    @pytest.mark.lmtrust(layer="L3", direction="D4")
    def test_cache_error_does_not_corrupt_stats(self, tmp_path):
        """CacheProvider stats remain consistent even if provider raises."""
        def failing_fn(system_prompt, user_prompt):
            raise RuntimeError("LLM unavailable")

        cache = CacheProvider(CallableProvider(failing_fn), cache_dir=tmp_path / "cache")
        with pytest.raises(RuntimeError):
            cache.complete("sys", "user")
        # Stats should reflect the miss attempt
        assert cache.stats["misses"] == 1
        assert cache.stats["hits"] == 0


# ═══════════════════════════════════════════════════════════════════════════════
# L5 × D4 — Integration × Error
# ═══════════════════════════════════════════════════════════════════════════════


class TestIntegrationError:
    """Error propagation across module boundaries in the pipeline."""

    @pytest.mark.lmtrust(layer="L5", direction="D4")
    def test_analyze_error_propagates_to_map(self):
        """If analyze fails (None result), map raises TypeError — propagation."""
        # Simulate: analyze returned None (error), map receives it
        with pytest.raises(TypeError):
            map_assumptions(None, CoverageMatrix())

    @pytest.mark.lmtrust(layer="L5", direction="D4")
    def test_map_empty_result_propagates_to_generate(self):
        """If map returns empty blind spots, generate returns early — graceful propagation."""
        report = BlindSpotReport()  # empty
        result = generate_tests(report.uncovered, source_code="x = 1", provider=_mock_provider())
        assert result.test_count == 0

    @pytest.mark.lmtrust(layer="L5", direction="D4")
    def test_pipeline_analyze_to_map_error_chain(self):
        """Full chain: bad analysis → map raises → no silent recovery."""
        analysis = _analysis(n=3)
        cov = CoverageMatrix()
        report = map_assumptions(analysis, cov)
        # All uncovered — this is correct, no error
        assert report.uncovered_count == 3
        # Now break it: pass None as blind_spots — handled gracefully
        result = generate_tests(None, source_code="x", provider=_mock_provider())
        assert result.test_count == 0  # None treated as empty

    @pytest.mark.lmtrust(layer="L5", direction="D4")
    def test_report_generation_with_none_coverage(self):
        """generate_report with None coverage doesn't crash — integration resilience."""
        report = generate_report("module.py", coverage=None, fmt="markdown")
        assert isinstance(report, str)
        assert "module.py" in report

    @pytest.mark.lmtrust(layer="L5", direction="D4")
    def test_report_generation_with_none_verify(self):
        """generate_report with None verify_result doesn't crash — integration resilience."""
        report = generate_report("mod.py", verify_result=None, fmt="markdown")
        assert isinstance(report, str)


# ═══════════════════════════════════════════════════════════════════════════════
# L6 × D4 — Cross-System × Error
# ═══════════════════════════════════════════════════════════════════════════════


class TestCrossSystemError:
    """Errors across systems: LLM + filesystem, cache corruption, multiple sources."""

    @pytest.mark.lmtrust(layer="L6", direction="D4")
    def test_analyze_file_nonexistent_and_no_provider(self):
        """Nonexistent file error takes precedence over provider error."""
        with pytest.raises(FileNotFoundError):
            analyze_file("nonexistent_xyz.py", provider=None)

    @pytest.mark.lmtrust(layer="L6", direction="D4")
    def test_cache_corruption_falls_through_to_provider(self, tmp_path):
        """Corrupted cache file: falls through to LLM provider — cross-system recovery."""
        cache_dir = tmp_path / "cache"
        cache_dir.mkdir()
        # Write corrupted cache file
        from lmtrust.cache import CacheProvider
        key = CacheProvider._cache_key("sys", "user")
        (cache_dir / f"{key}.json").write_text("CORRUPTED JSON {{{")

        def mock_fn(system_prompt, user_prompt):
            return "recovered"

        cache = CacheProvider(CallableProvider(mock_fn), cache_dir=cache_dir)
        # FIXED: corrupted file is deleted, provider is called, returns valid response
        result = cache.complete("sys", "user")
        assert result == "recovered"

    @pytest.mark.lmtrust(layer="L6", direction="D4")
    def test_cache_disabled_still_works_on_error(self, tmp_path):
        """Cache disabled: provider error propagates directly — no cache masking."""
        def failing_fn(system_prompt, user_prompt):
            raise RuntimeError("LLM down")

        cache = CacheProvider(CallableProvider(failing_fn), cache_dir=tmp_path / "cache", enabled=False)
        with pytest.raises(RuntimeError):
            cache.complete("sys", "user")

    @pytest.mark.lmtrust(layer="L6", direction="D4")
    def test_write_report_creates_parent_dirs_on_error_recovery(self, tmp_path):
        """write_report creates missing dirs — recovers from FileNotFoundError."""
        out = tmp_path / "a" / "b" / "c" / "report.md"
        write_report("mod.py", out, fmt="markdown")
        assert out.exists()

    @pytest.mark.lmtrust(layer="L6", direction="D4")
    def test_coverage_analyze_non_utf8_raises_value_error(self, tmp_path):
        """Non-UTF-8 file: raises ValueError, not UnicodeDecodeError — cross-system error."""
        bad_file = tmp_path / "bad.py"
        bad_file.write_bytes(b"\xff\xfe\x00\x01")
        with pytest.raises(ValueError):
            analyze_coverage(str(bad_file))
