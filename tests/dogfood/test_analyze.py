"""Dogfood blind-spot tests for analyze.py — testing the framework's own code.

Layers used: L0, L1, L2, L4, L9
All LLM calls mocked — no real API calls.
"""

from __future__ import annotations

import json
import warnings
from pathlib import Path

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


# ── L0: Smoke ──────────────────────────────────────────────────────────────────


@pytest.mark.lmtrust(layer="L0", direction="D1")
class TestSmoke:
    """L0 — does it run at all?"""

    def test_analyze_source_callable(self):
        """analyze_source can be called and returns AnalysisResult."""
        provider = CallableProvider(lambda s, u: '{"assumptions":[],"invariants":[]}')
        result = analyze_source("x = 1", "test.py", provider=provider)
        assert isinstance(result, AnalysisResult)

    def test_parse_response_callable(self):
        """_parse_response can be called and returns a tuple."""
        result = _parse_response('{"assumptions":[],"invariants":[]}')
        assert isinstance(result, tuple)
        assert len(result) == 2

    def test_strip_fences_callable(self):
        """_strip_fences can be called and returns a string."""
        assert isinstance(_strip_fences("hello"), str)


# ── L1: Contract ───────────────────────────────────────────────────────────────


@pytest.mark.lmtrust(layer="L1", direction="D7")
class TestContract:
    """L1 — does it honor its documented interface?"""

    def test_assumption_has_all_required_fields(self):
        a = Assumption(
            type="range", function="f", line=1,
            description="d", violation="v",
            suggested_layer="L4", suggested_direction="D1",
            severity="HIGH",
        )
        for field in ["type", "function", "line", "description",
                       "violation", "suggested_layer", "suggested_direction",
                       "severity"]:
            assert hasattr(a, field), f"Missing field: {field}"

    def test_invariant_has_all_required_fields(self):
        inv = Invariant(
            description="d", function="f", line=1,
            suggested_layer="L3", suggested_direction="D10",
        )
        for field in ["description", "function", "line",
                       "suggested_layer", "suggested_direction"]:
            assert hasattr(inv, field), f"Missing field: {field}"

    def test_analysis_result_summary_format(self):
        r = AnalysisResult(source_file="test.py")
        s = r.summary()
        assert "Assumptions:" in s
        assert "Invariants:" in s
        assert "HIGH" in s

    def test_to_dict_returns_dict(self):
        r = AnalysisResult(source_file="test.py")
        assert isinstance(r.to_dict(), dict)

    def test_to_markdown_returns_str(self):
        r = AnalysisResult(source_file="test.py")
        assert isinstance(r.to_markdown(), str)


# ── L2: Boundary ───────────────────────────────────────────────────────────────


@pytest.mark.lmtrust(layer="L2", direction="D1")
class TestBoundary:
    """L2 — edge cases and boundary conditions."""

    def test_empty_source(self):
        """Empty source string should still work."""
        provider = CallableProvider(lambda s, u: '{"assumptions":[],"invariants":[]}')
        result = analyze_source("", "empty.py", provider=provider)
        assert result.assumptions == []

    def test_single_line_source(self):
        provider = CallableProvider(lambda s, u: '{"assumptions":[],"invariants":[]}')
        result = analyze_source("x = 1", "one.py", provider=provider)
        assert result.source_file == "one.py"

    def test_large_source(self):
        """Large source (1000 lines) should not crash."""
        source = "\n".join(f"x_{i} = {i}" for i in range(1000))
        provider = CallableProvider(lambda s, u: '{"assumptions":[],"invariants":[]}')
        result = analyze_source(source, "big.py", provider=provider)
        assert isinstance(result, AnalysisResult)

    def test_unicode_in_source(self):
        """Unicode in source should not crash."""
        source = 'name = "café résumé naïve"'
        provider = CallableProvider(lambda s, u: '{"assumptions":[],"invariants":[]}')
        result = analyze_source(source, "unicode.py", provider=provider)
        assert isinstance(result, AnalysisResult)

    def test_empty_json_response(self):
        """Completely empty response string should raise AnalyzeError."""
        provider = CallableProvider(lambda s, u: "")
        with pytest.raises(AnalyzeError):
            analyze_source("x = 1", "test.py", provider=provider)

    def test_response_with_only_whitespace(self):
        """Whitespace-only response should raise AnalyzeError."""
        provider = CallableProvider(lambda s, u: "   \n  \t  ")
        with pytest.raises(AnalyzeError):
            analyze_source("x = 1", "test.py", provider=provider)


# ── L4: Adversarial ────────────────────────────────────────────────────────────


@pytest.mark.lmtrust(layer="L4", direction="D4")
class TestAdversarial:
    """L4 — what if the LLM returns garbage?"""

    def test_malformed_json_raises_analyze_error(self):
        provider = CallableProvider(lambda s, u: "this is not json")
        with pytest.raises(AnalyzeError):
            analyze_source("x = 1", "test.py", provider=provider)

    def test_json_array_not_object_raises(self):
        provider = CallableProvider(lambda s, u: '[1, 2, 3]')
        with pytest.raises(AnalyzeError):
            analyze_source("x = 1", "test.py", provider=provider)

    def test_missing_both_keys(self):
        """JSON object without assumptions or invariants keys."""
        provider = CallableProvider(lambda s, u: '{"other": "value"}')
        result = analyze_source("x = 1", "test.py", provider=provider)
        assert result.assumptions == []
        assert result.invariants == []

    def test_extra_fields_ignored(self):
        """Extra fields in JSON should be ignored."""
        resp = json.dumps({
            "assumptions": [],
            "invariants": [],
            "extra_field": "ignored",
            "metadata": {"version": 1},
        })
        provider = CallableProvider(lambda s, u: resp)
        result = analyze_source("x = 1", "test.py", provider=provider)
        assert result.assumptions == []

    def test_assumption_with_wrong_types(self):
        """Assumption with wrong types should be skipped, not crash."""
        resp = json.dumps({
            "assumptions": [
                {"type": 123, "function": [], "line": "abc"},  # all wrong
            ],
            "invariants": [],
        })
        provider = CallableProvider(lambda s, u: resp)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            result = analyze_source("x = 1", "test.py", provider=provider)
        # Should have 0 valid assumptions (all skipped)
        assert len(result.assumptions) == 0

    def test_fenced_json_with_surrounding_text(self):
        """LLM wraps JSON in fences with commentary before/after."""
        resp = (
            'Here is my analysis:\n'
            '```json\n{"assumptions":[],"invariants":[]}\n```\n'
            'Let me know if you need more details.'
        )
        provider = CallableProvider(lambda s, u: resp)
        result = analyze_source("x = 1", "test.py", provider=provider)
        assert result.assumptions == []

    def test_deeply_nested_invalid_entry(self):
        """Nested dict where a string is expected — should skip gracefully."""
        resp = json.dumps({
            "assumptions": [
                {"type": {"nested": "dict"}, "function": "f", "line": 1,
                 "description": "d", "violation": "v",
                 "suggested_layer": "L4", "suggested_direction": "D1",
                 "severity": "HIGH"},
            ],
            "invariants": [],
        })
        provider = CallableProvider(lambda s, u: resp)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            result = analyze_source("x = 1", "test.py", provider=provider)
        # type=str(dict) will work but produce "{'nested': 'dict'}" — not a crash
        # The entry is technically valid because str() accepts anything
        assert len(result.assumptions) <= 1

    def test_null_entries_skipped(self):
        """null entries in arrays should be skipped."""
        resp = json.dumps({
            "assumptions": [None, None, None],
            "invariants": [None],
        })
        provider = CallableProvider(lambda s, u: resp)
        result = analyze_source("x = 1", "test.py", provider=provider)
        assert result.assumptions == []
        assert result.invariants == []


# ── L9: Negative Space ─────────────────────────────────────────────────────────


@pytest.mark.lmtrust(layer="L9", direction="D3")
class TestNegativeSpace:
    """L9 — what should NOT happen?"""

    def test_no_false_data_on_garbage(self):
        """Garbage response should not produce fake assumptions."""
        provider = CallableProvider(lambda s, u: "The quick brown fox")
        with pytest.raises(AnalyzeError):
            analyze_source("x = 1", "test.py", provider=provider)

    def test_no_crash_on_very_long_response(self):
        """Very long response should not crash (even if invalid)."""
        long_text = "x" * 100000
        provider = CallableProvider(lambda s, u: long_text)
        with pytest.raises(AnalyzeError):
            analyze_source("x = 1", "test.py", provider=provider)

    def test_empty_result_markdown_says_no_assumptions(self):
        """Empty result markdown should explicitly say no assumptions found."""
        r = AnalysisResult(source_file="test.py")
        md = r.to_markdown()
        assert "No assumptions" in md

    def test_summary_does_not_contain_none(self):
        """Summary should never contain 'None' text."""
        r = AnalysisResult(source_file="test.py")
        assert "None" not in r.summary()

    def test_to_dict_does_not_contain_none_values(self):
        """to_dict should not have None values in summary."""
        r = AnalysisResult(source_file="test.py")
        d = r.to_dict()
        assert d["summary"]["total_assumptions"] == 0
        assert d["summary"]["total_invariants"] == 0
        # No None values in summary
        for v in d["summary"].values():
            assert v is not None