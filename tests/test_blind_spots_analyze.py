"""Tests for lmtrust.analyze covering blind spots found in audit.

Covers:
- B20 (HIGH): _parse_response(None) raises AnalyzeError (fixed)
- B21 (HIGH): _parse_response with non-list 'assumptions' (int) -> no TypeError (fixed)
- B22 (MEDIUM): _parse_response with non-list 'invariants' (int) -> no TypeError (fixed)
- L0: _parse_response with non-list 'assumptions' (dict) -> silently empty
- L0: _parse_response with non-list 'assumptions' (string) -> silently empty
- L1: _parse_assumption with line as float -> int(15.5) = 15
- L1: _parse_assumption with line as None -> returns None
- L2: _strip_fences with multiple fence blocks -> only first captured
- L4: analyze_source with provider returning None -> AnalyzeError (fixed)
- L9: _parse_response with assumptions=None -> no TypeError, empty (fixed)
"""

import json
import warnings

import pytest

from lmtrust.analyze import (
    AnalyzeError,
    Assumption,
    CallableProvider,
    Invariant,
    _parse_assumption,
    _parse_response,
    _strip_fences,
    analyze_source,
)


class NoneProvider:
    """Provider that always returns None."""

    def complete(self, system_prompt, user_prompt):
        return None


# -- B20: _parse_response(None) -> AnalyzeError -------------------------------


class TestParseResponseNone:
    """B20: None response should raise AnalyzeError, not TypeError."""

    def test_none_response_raises_analyze_error(self):
        with pytest.raises(AnalyzeError, match="None"):
            _parse_response(None)

    def test_none_response_does_not_raise_type_error(self):
        """Must raise AnalyzeError, NOT TypeError."""
        with pytest.raises(AnalyzeError):
            _parse_response(None)

    def test_analyze_source_with_none_provider(self):
        """Full pipeline: provider returns None -> AnalyzeError."""
        with pytest.raises(AnalyzeError, match="None"):
            analyze_source("x = 1\n", provider=NoneProvider())


# -- B21/B22: Non-list assumptions/invariants --------------------------------


class TestParseResponseNonList:
    """B21/B22: Non-list 'assumptions' or 'invariants' should not raise TypeError."""

    def test_assumptions_as_int_no_type_error(self):
        """B21: {"assumptions": 42} should not raise TypeError."""
        text = json.dumps({"assumptions": 42, "invariants": []})
        result = _parse_response(text)
        assert result == ([], [])

    def test_invariants_as_int_no_type_error(self):
        """B22: {"invariants": 42} should not raise TypeError."""
        text = json.dumps({"assumptions": [], "invariants": 42})
        result = _parse_response(text)
        assert result == ([], [])

    def test_assumptions_as_none_no_type_error(self):
        """L9: {"assumptions": null} should not raise TypeError."""
        text = json.dumps({"assumptions": None, "invariants": None})
        result = _parse_response(text)
        assert result == ([], [])

    def test_assumptions_as_dict_silently_empty(self):
        """L0: {"assumptions": {}} -> iterating yields keys (strings), skipped."""
        text = json.dumps({"assumptions": {"key": "val"}, "invariants": []})
        result = _parse_response(text)
        assert result == ([], [])

    def test_assumptions_as_string_silently_empty(self):
        """L0: {"assumptions": "abc"} -> iterating yields chars, skipped."""
        text = json.dumps({"assumptions": "abc", "invariants": []})
        result = _parse_response(text)
        assert result == ([], [])

    def test_invariants_as_dict_silently_empty(self):
        """L0: {"invariants": {}} -> silently empty."""
        text = json.dumps({"assumptions": [], "invariants": {"a": 1}})
        result = _parse_response(text)
        assert result == ([], [])

    def test_valid_assumptions_still_work_after_fix(self):
        """Regression: valid list still parses correctly."""
        text = json.dumps({
            "assumptions": [{"type": "range", "function": "f", "line": 1,
                             "description": "d", "violation": "v",
                             "suggested_layer": "L4", "suggested_direction": "D1",
                             "severity": "HIGH"}],
            "invariants": []
        })
        assumptions, invariants = _parse_response(text)
        assert len(assumptions) == 1
        assert assumptions[0].type == "range"


# -- L1: _parse_assumption edge cases -----------------------------------------


class TestParseAssumptionEdgeCases:
    """L1: Contract tests for _parse_assumption with unusual line values."""

    def test_line_as_float_truncates(self):
        """int(15.7) = 15 -- float line numbers are truncated."""
        a = _parse_assumption({"type": "range", "function": "f", "line": 15.7,
                              "description": "d", "violation": "v",
                              "suggested_layer": "L4", "suggested_direction": "D1",
                              "severity": "HIGH"})
        assert a is not None
        assert a.line == 15

    def test_line_as_none_returns_none(self):
        """int(None) -> TypeError -> returns None with warning."""
        with warnings.catch_warnings(record=True) as w:
            warnings.simplefilter("always")
            a = _parse_assumption({"type": "range", "function": "f", "line": None,
                                  "description": "d", "violation": "v",
                                  "suggested_layer": "L4", "suggested_direction": "D1",
                                  "severity": "HIGH"})
        assert a is None
        assert len(w) == 1

    def test_line_as_string_number(self):
        """int('15') = 15 -- string numbers work."""
        a = _parse_assumption({"type": "range", "function": "f", "line": "15",
                              "description": "d", "violation": "v",
                              "suggested_layer": "L4", "suggested_direction": "D1",
                              "severity": "HIGH"})
        assert a is not None
        assert a.line == 15


# -- L2: _strip_fences boundary ------------------------------------------------


class TestStripFencesBoundary:
    """L2: Boundary tests for _strip_fences."""

    def test_multiple_fence_blocks_only_first_captured(self):
        """When multiple fenced blocks exist, only the first is extracted."""
        text = "```json\n{\"a\": 1}\n```\nSome text\n```python\nprint(1)\n```"
        result = _strip_fences(text)
        assert '{"a": 1}' in result
        assert "print(1)" not in result

    def test_empty_string(self):
        """Empty string -> empty string."""
        assert _strip_fences("") == ""

    def test_only_fences_no_content(self):
        """```\n``` -> empty string."""
        result = _strip_fences("```\n```")
        assert result == ""