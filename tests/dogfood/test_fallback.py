"""tests/dogfood/test_fallback.py — L4b Fallback tests for the lmtrust framework.

Tests fallback behavior when the primary path is unavailable or fails.
All test methods carry @pytest.mark.lmtrust markers.

Two test classes:
  - TestFallback      (L4b x D4 — error handling fallbacks)
  - TestFallbackChain (L4b x D3 — data fallback chains)
"""

from __future__ import annotations

import json
from unittest.mock import MagicMock

import pytest

from lmtrust.analyze import (
    AnalysisResult,
    AnalyzeError,
    Assumption,
    CallableProvider,
    Invariant,
    _parse_response,
    _strip_fences,
    analyze_source,
)
from lmtrust.coverage import (
    CoverageMatrix,
    TestItem,
    analyze_coverage,
    analyze_coverage_string,
)
from lmtrust.generate import (
    GeneratedTests,
    GenerateError,
    generate_tests,
)
from lmtrust.map import BlindSpot, BlindSpotReport, map_assumptions
from lmtrust.report import ScaffoldInfo, generate_report
from lmtrust.verify import VerifyResult, run_mutmut

# ═══════════════════════════════════════════════════════════════════════════════
# Helpers
# ═══════════════════════════════════════════════════════════════════════════════


_VALID_CODE = '''\
import pytest


class TestBlindSpots:

    @pytest.mark.lmtrust(layer="L4", direction="D1")
    def test_division_by_zero(self):
        result = calculate_damage(base=100, crit_multiplier=0)
        assert result is not None
'''


def _make_assumption(
    function: str = "calculate_damage",
    description: str = "divisor ≠ 0",
    violation: str = "crit_multiplier = 0",
    layer: str = "L4",
    direction: str = "D1",
    severity: str = "HIGH",
) -> Assumption:
    """Build an Assumption with sensible defaults."""
    return Assumption(
        type="range",
        function=function,
        line=10,
        description=description,
        violation=violation,
        suggested_layer=layer,
        suggested_direction=direction,
        severity=severity,
    )


def _make_blind_spot(
    covered: bool = False,
    layer: str = "L4",
    direction: str = "D1",
    function: str = "calculate_damage",
) -> BlindSpot:
    """Build a BlindSpot with sensible defaults."""
    return BlindSpot(
        assumption=_make_assumption(
            function=function, layer=layer, direction=direction
        ),
        covered=covered,
        suggested_test="pass crit_multiplier=0",
    )


def _static_provider(response: str):
    """Wrap a fixed response string in a CallableProvider."""
    return CallableProvider(lambda _s, _u: response)


def _tracking_provider(response: str = _VALID_CODE):
    """Create a CallableProvider that tracks how many times it was called.

    Returns (provider, call_count_list) where call_count_list[0] is the
    number of times provider.complete() was invoked.
    """
    calls = [0]

    def fn(_sys, _usr):
        calls[0] += 1
        return response

    return CallableProvider(fn), calls


def _make_mock_runner_not_installed():
    """Create a mock runner simulating mutmut not being installed.

    The runner returns a process with returncode=1 and stderr containing
    "no command 'run'" — the exact signature run_mutmut checks for.
    """
    runner = MagicMock()
    bad_call = MagicMock()
    bad_call.returncode = 1
    bad_call.stdout = ""
    bad_call.stderr = "no command 'run'"
    runner.side_effect = [bad_call]
    return runner


# ═══════════════════════════════════════════════════════════════════════════════
# TestFallback: L4b x D4 — error handling fallbacks
# ═══════════════════════════════════════════════════════════════════════════════


class TestFallback:
    """L4b x D4 — fallback behavior when the primary path is unavailable."""

    # ── coverage.py fallbacks ─────────────────────────────────────────────────

    @pytest.mark.lmtrust(layer="L4b", direction="D4")
    def test_no_markers_fallback_to_inferred(self):
        """File with NO markers -> fallback to inferred (class name -> layer,
        method name -> direction). Verify source='inferred' in TestItem.
        """
        source = """\
class TestSmoke:
    def test_nan_base(self):
        pass
"""
        matrix = analyze_coverage_string(source)
        assert len(matrix.items) == 1
        item = matrix.items[0]
        assert item.source == "inferred"
        # TestSmoke -> L0, test_nan_base -> "nan" -> D1
        assert item.layer == "L0"
        assert item.direction == "D1"

    @pytest.mark.lmtrust(layer="L4b", direction="D4")
    def test_no_marker_no_inferrable_name_layer_is_none(self):
        """Class with no marker and no inferrable name -> layer is None,
        source='inferred'. The item is NOT collected because the guard
        ``if layer and direction:`` rejects a None layer — no silent
        fallback to a bogus layer value.
        """
        source = """\
class TestFooBar:
    def test_something(self):
        pass
"""
        matrix = analyze_coverage_string(source)
        # TestFooBar is not in _CLASS_TO_LAYER -> layer=None -> not collected
        assert len(matrix.items) == 0

    @pytest.mark.lmtrust(layer="L4b", direction="D4")
    def test_standalone_function_no_marker_not_collected(self):
        """Standalone function with no marker -> NOT collected (no fallback
        exists for layer inference without a class name).
        """
        source = """\
def test_standalone():
    assert True
"""
        matrix = analyze_coverage_string(source)
        assert len(matrix.items) == 0

    # ── verify.py fallbacks ────────────────────────────────────────────────────

    @pytest.mark.lmtrust(layer="L4b", direction="D4")
    def test_mutmut_not_installed_raises_filenotfounderror(self):
        """mutmut not installed -> FileNotFoundError raised (graceful failure,
        not a crash). Uses mock subprocess runner.
        """
        runner = _make_mock_runner_not_installed()
        # use_wsl=False pins the mutmut command path: with WSL auto-detection an
        # ordinary Windows box now takes the built-in engine instead.
        with pytest.raises(FileNotFoundError, match="mutmut is not installed"):
            run_mutmut("mymodule.py", runner=runner, use_wsl=False)

    # ── analyze.py fallbacks ──────────────────────────────────────────────────

    @pytest.mark.lmtrust(layer="L4b", direction="D4")
    def test_malformed_json_raises_analyze_error(self):
        """LLM returns malformed JSON -> AnalyzeError raised (graceful, not
        a crash). Uses CallableProvider.
        """
        provider = _static_provider("this is not json at all")
        with pytest.raises(AnalyzeError):
            analyze_source("x = 1", "test.py", provider=provider)

    @pytest.mark.lmtrust(layer="L4b", direction="D4")
    def test_missing_assumptions_key_defaults_to_empty_list(self):
        """LLM returns valid JSON with missing 'assumptions' key -> defaults
        to empty list (fallback). Uses CallableProvider.
        """
        provider = _static_provider('{"invariants": []}')
        result = analyze_source("x = 1", "test.py", provider=provider)
        assert result.assumptions == []
        assert result.invariants == []

    @pytest.mark.lmtrust(layer="L4b", direction="D4")
    def test_missing_invariants_key_defaults_to_empty_list(self):
        """LLM returns valid JSON with missing 'invariants' key -> defaults
        to empty list (fallback). Uses CallableProvider.
        """
        provider = _static_provider('{"assumptions": []}')
        result = analyze_source("x = 1", "test.py", provider=provider)
        assert result.assumptions == []
        assert result.invariants == []

    @pytest.mark.lmtrust(layer="L4b", direction="D4")
    def test_assumption_missing_severity_defaults_to_medium(self):
        """Assumption dict missing 'severity' -> defaults to 'MEDIUM'
        (fallback). Uses CallableProvider.
        """
        resp = json.dumps({
            "assumptions": [
                {
                    "type": "range",
                    "function": "f",
                    "line": 1,
                    "description": "d",
                    "violation": "v",
                    "suggested_layer": "L4",
                    "suggested_direction": "D1",
                    # severity intentionally omitted
                },
            ],
            "invariants": [],
        })
        provider = _static_provider(resp)
        result = analyze_source("x = 1", "test.py", provider=provider)
        assert len(result.assumptions) == 1
        assert result.assumptions[0].severity == "MEDIUM"

    @pytest.mark.lmtrust(layer="L4b", direction="D4")
    def test_assumption_missing_suggested_layer_defaults_to_l4(self):
        """Assumption dict missing 'suggested_layer' -> defaults to 'L4'
        (fallback). Uses CallableProvider.
        """
        resp = json.dumps({
            "assumptions": [
                {
                    "type": "range",
                    "function": "f",
                    "line": 1,
                    "description": "d",
                    "violation": "v",
                    # suggested_layer intentionally omitted
                    "suggested_direction": "D1",
                    "severity": "HIGH",
                },
            ],
            "invariants": [],
        })
        provider = _static_provider(resp)
        result = analyze_source("x = 1", "test.py", provider=provider)
        assert len(result.assumptions) == 1
        assert result.assumptions[0].suggested_layer == "L4"

    # ── generate.py fallbacks ───────────────────────────────────────────────────

    @pytest.mark.lmtrust(layer="L4b", direction="D4")
    def test_empty_blind_spots_returns_early_no_provider_call(self):
        """Empty blind spots list -> returns early, NO provider call (fallback
        path). Uses tracking provider.
        """
        provider, calls = _tracking_provider()
        result = generate_tests([], "x = 1\n", provider)
        assert calls[0] == 0, "Provider should NOT be called for empty list"
        assert result.test_count == 0
        assert result.blind_spots_covered == 0
        assert "No uncovered blind spots" in result.code

    @pytest.mark.lmtrust(layer="L4b", direction="D4")
    def test_all_blind_spots_covered_returns_early_no_provider_call(self):
        """All blind spots covered -> returns early, NO provider call (fallback
        path). Uses tracking provider.
        """
        spots = [_make_blind_spot(covered=True), _make_blind_spot(covered=True)]
        provider, calls = _tracking_provider()
        result = generate_tests(spots, "x = 1\n", provider)
        assert calls[0] == 0, "Provider should NOT be called when all covered"
        assert result.test_count == 0
        assert result.blind_spots_covered == 0
        assert "already covered" in result.code

    # ── report.py fallbacks ────────────────────────────────────────────────────

    @pytest.mark.lmtrust(layer="L4b", direction="D4")
    def test_no_coverage_matrix_report_still_generated(self):
        """No coverage matrix (None) -> report still generated without
        coverage data section.
        """
        md = generate_report("mymodule", coverage=None)
        assert isinstance(md, str)
        assert "# LMTrust Report" in md
        assert "## Summary" in md
        # No coverage section when coverage is None
        assert "## Coverage Matrix" not in md

    @pytest.mark.lmtrust(layer="L4b", direction="D4")
    def test_no_verify_result_report_still_generated(self):
        """No verify result (None) -> report still generated."""
        md = generate_report("mymodule", verify_result=None)
        assert isinstance(md, str)
        assert "# LMTrust Report" in md
        assert "## Summary" in md
        # No mutmut section when verify_result is None
        assert "kill score" not in md.lower()

    @pytest.mark.lmtrust(layer="L4b", direction="D4")
    def test_no_scaffold_info_report_still_generated(self):
        """No scaffold info -> report still generated."""
        md = generate_report("mymodule", scaffold_info=None)
        assert isinstance(md, str)
        assert "# LMTrust Report" in md
        assert "## Summary" in md
        # No scaffold section when scaffold_info is None
        assert "Source file:" not in md


# ═══════════════════════════════════════════════════════════════════════════════
# TestFallbackChain: L4b x D3 — data fallback chains
# ═══════════════════════════════════════════════════════════════════════════════


class TestFallbackChain:
    """L4b x D3 — data fallback chains: filtering, ignoring, no silent fallback."""

    @pytest.mark.lmtrust(layer="L4b", direction="D3")
    def test_null_assumption_entries_skipped_valid_kept(self):
        """LLM returns JSON with null assumption entries -> skipped, valid
        ones kept (fallback to filtering).
        """
        resp = json.dumps({
            "assumptions": [
                None,
                {
                    "type": "range",
                    "function": "f",
                    "line": 1,
                    "description": "d",
                    "violation": "v",
                    "suggested_layer": "L4",
                    "suggested_direction": "D1",
                    "severity": "HIGH",
                },
                None,
            ],
            "invariants": [],
        })
        provider = _static_provider(resp)
        result = analyze_source("x = 1", "test.py", provider=provider)
        # null entries skipped, valid one kept
        assert len(result.assumptions) == 1
        assert result.assumptions[0].function == "f"

    @pytest.mark.lmtrust(layer="L4b", direction="D3")
    def test_extra_unknown_fields_ignored(self):
        """LLM returns JSON with extra unknown fields -> ignored (fallback to
        known fields only).
        """
        resp = json.dumps({
            "assumptions": [
                {
                    "type": "range",
                    "function": "f",
                    "line": 1,
                    "description": "d",
                    "violation": "v",
                    "suggested_layer": "L4",
                    "suggested_direction": "D1",
                    "severity": "HIGH",
                    "extra_field": "ignored",
                    "another_unknown": 42,
                },
            ],
            "invariants": [],
            "unknown_top_level": "ignored",
        })
        provider = _static_provider(resp)
        result = analyze_source("x = 1", "test.py", provider=provider)
        assert len(result.assumptions) == 1
        a = result.assumptions[0]
        # Known fields are populated correctly
        assert a.type == "range"
        assert a.function == "f"
        assert a.severity == "HIGH"
        # Assumption dataclass has no extra fields
        assert not hasattr(a, "extra_field")
        assert not hasattr(a, "another_unknown")

    @pytest.mark.lmtrust(layer="L4b", direction="D3")
    def test_syntax_error_raises_no_silent_fallback(self):
        """File with syntax error -> raises ValueError (no silent fallback).
        The parser must NOT swallow syntax errors and return empty results.
        """
        with pytest.raises(ValueError):
            analyze_coverage_string("def test_x(:\n    pass\n")

    @pytest.mark.lmtrust(layer="L4b", direction="D3")
    def test_strip_fences_no_fences_returns_as_is(self):
        """_strip_fences with no fences -> returns text as-is (fallback to
        plain text).
        """
        text = '{"assumptions": [], "invariants": []}'
        result = _strip_fences(text)
        # No fences -> returns text.strip()
        assert result == text.strip()
        assert "```" not in result