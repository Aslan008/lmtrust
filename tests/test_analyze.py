"""Unit tests for analyze.py — LLM-based assumption extraction.

All LLM calls are mocked via CallableProvider — no real API calls.
"""

from __future__ import annotations

import json
import os
import warnings
from pathlib import Path

import pytest

from lmtrust.analyze import (
    AnalysisResult,
    AnalyzeError,
    Assumption,
    CallableProvider,
    Invariant,
    LLMProvider,
    OpenAIProvider,
    _build_user_prompt,
    _parse_assumption,
    _parse_invariant,
    _parse_response,
    _strip_fences,
    _SYSTEM_PROMPT,
    analyze_file,
    analyze_source,
)


# ── Fixtures ───────────────────────────────────────────────────────────────────


VALID_RESPONSE = json.dumps({
    "assumptions": [
        {
            "type": "range",
            "function": "calculate_damage",
            "line": 15,
            "description": "divisor ≠ 0 (division by crit_multiplier)",
            "violation": "crit_multiplier = 0",
            "suggested_layer": "L4",
            "suggested_direction": "D1",
            "severity": "HIGH",
        },
        {
            "type": "non_negative",
            "function": "calculate_damage",
            "line": 20,
            "description": "damage ≥ 0",
            "violation": "negative base damage",
            "suggested_layer": "L4",
            "suggested_direction": "D1",
            "severity": "MEDIUM",
        },
    ],
    "invariants": [
        {
            "description": "damage ≥ 0",
            "function": "calculate_damage",
            "line": 25,
            "suggested_layer": "L3",
            "suggested_direction": "D10",
        },
    ],
})

EMPTY_RESPONSE = json.dumps({"assumptions": [], "invariants": []})

SAMPLE_SOURCE = """
def calculate_damage(base, crit_multiplier):
    return base * crit_multiplier / (crit_multiplier + 1)
"""


@pytest.fixture
def mock_provider():
    """Provider that returns a fixed valid response."""
    return CallableProvider(lambda sys, usr: VALID_RESPONSE)


@pytest.fixture
def empty_provider():
    """Provider that returns empty arrays."""
    return CallableProvider(lambda sys, usr: EMPTY_RESPONSE)


# ── Data Structure Tests ───────────────────────────────────────────────────────


class TestAssumptionDataclass:
    def test_required_fields(self):
        a = Assumption(
            type="range", function="f", line=10,
            description="y ≠ 0", violation="y = 0",
            suggested_layer="L4", suggested_direction="D1",
            severity="HIGH",
        )
        assert a.type == "range"
        assert a.function == "f"
        assert a.line == 10
        assert a.severity == "HIGH"

    def test_defaults_not_provided(self):
        """All fields are required — no defaults."""
        with pytest.raises(TypeError):
            Assumption(type="range")  # type: ignore


class TestInvariantDataclass:
    def test_required_fields(self):
        inv = Invariant(
            description="damage ≥ 0", function="f", line=20,
            suggested_layer="L3", suggested_direction="D10",
        )
        assert inv.description == "damage ≥ 0"
        assert inv.suggested_layer == "L3"

    def test_no_defaults(self):
        with pytest.raises(TypeError):
            Invariant(description="x")  # type: ignore


class TestAnalysisResult:
    def test_empty_result(self):
        r = AnalysisResult(source_file="test.py")
        assert r.assumptions == []
        assert r.invariants == []
        assert r.high_severity_count == 0
        assert r.summary() == "Assumptions: 0 (0 HIGH, 0 MEDIUM, 0 LOW) | Invariants: 0"

    def test_severity_counts(self):
        r = AnalysisResult(
            source_file="test.py",
            assumptions=[
                Assumption("range", "f", 1, "d", "v", "L4", "D1", "HIGH"),
                Assumption("range", "f", 2, "d", "v", "L4", "D1", "HIGH"),
                Assumption("range", "f", 3, "d", "v", "L4", "D1", "MEDIUM"),
                Assumption("range", "f", 4, "d", "v", "L4", "D1", "LOW"),
            ],
        )
        assert r.high_severity_count == 2
        assert r.medium_severity_count == 1
        assert r.low_severity_count == 1

    def test_to_markdown_has_assumptions(self):
        r = AnalysisResult(
            source_file="test.py",
            assumptions=[
                Assumption("range", "f", 10, "y ≠ 0", "y = 0", "L4", "D1", "HIGH"),
            ],
        )
        md = r.to_markdown()
        assert "Assumptions" in md
        assert "range" in md
        assert "HIGH" in md
        assert "y ≠ 0" in md

    def test_to_markdown_has_invariants(self):
        r = AnalysisResult(
            source_file="test.py",
            invariants=[
                Invariant("damage ≥ 0", "f", 20, "L3", "D10"),
            ],
        )
        md = r.to_markdown()
        assert "Invariants" in md
        assert "damage ≥ 0" in md

    def test_to_markdown_empty(self):
        r = AnalysisResult(source_file="test.py")
        md = r.to_markdown()
        assert "No assumptions" in md

    def test_to_dict_structure(self):
        r = AnalysisResult(
            source_file="test.py",
            assumptions=[
                Assumption("range", "f", 10, "d", "v", "L4", "D1", "HIGH"),
            ],
            invariants=[
                Invariant("x ≥ 0", "f", 20, "L3", "D10"),
            ],
        )
        d = r.to_dict()
        assert d["source_file"] == "test.py"
        assert len(d["assumptions"]) == 1
        assert len(d["invariants"]) == 1
        assert d["summary"]["total_assumptions"] == 1
        assert d["summary"]["high"] == 1
        assert d["summary"]["total_invariants"] == 1

    def test_to_dict_json_serializable(self):
        r = AnalysisResult(
            source_file="test.py",
            assumptions=[
                Assumption("range", "f", 10, "d", "v", "L4", "D1", "HIGH"),
            ],
        )
        json.dumps(r.to_dict())  # should not raise


# ── Prompt Construction Tests ──────────────────────────────────────────────────


class TestPromptConstruction:
    def test_system_prompt_contains_assumption_table(self):
        assert "Range" in _SYSTEM_PROMPT
        assert "Non-negative" in _SYSTEM_PROMPT
        assert "Non-null" in _SYSTEM_PROMPT
        assert "divisor" in _SYSTEM_PROMPT.lower() or "division" in _SYSTEM_PROMPT.lower()

    def test_system_prompt_contains_layers(self):
        for layer in ["L0", "L1", "L2", "L3", "L4", "L4b", "L5", "L6", "L7", "L8", "L9"]:
            assert layer in _SYSTEM_PROMPT

    def test_system_prompt_contains_directions(self):
        for direction in ["D1", "D2", "D3", "D4", "D5", "D6", "D7", "D8", "D9", "D10"]:
            assert direction in _SYSTEM_PROMPT

    def test_system_prompt_requests_json(self):
        assert "JSON" in _SYSTEM_PROMPT
        assert "json" in _SYSTEM_PROMPT.lower()

    def test_build_user_prompt_contains_filename(self):
        prompt = _build_user_prompt("x = 1", "my_file.py")
        assert "my_file.py" in prompt

    def test_build_user_prompt_contains_source(self):
        prompt = _build_user_prompt("def foo(): pass", "test.py")
        assert "def foo(): pass" in prompt

    def test_build_user_prompt_contains_python_fence(self):
        prompt = _build_user_prompt("x = 1", "test.py")
        assert "```python" in prompt


# ── JSON Parsing Tests ─────────────────────────────────────────────────────────


class TestStripFences:
    def test_no_fences(self):
        assert _strip_fences('{"a": 1}') == '{"a": 1}'

    def test_json_fences(self):
        text = '```json\n{"a": 1}\n```'
        assert _strip_fences(text) == '{"a": 1}'

    def test_plain_fences(self):
        text = '```\n{"a": 1}\n```'
        assert _strip_fences(text) == '{"a": 1}'

    def test_fences_with_extra_text(self):
        text = 'Here is the result:\n```json\n{"a": 1}\n```\nDone.'
        assert _strip_fences(text) == '{"a": 1}'

    def test_nested_backticks(self):
        text = '```json\n{"a": "```"}\n```'
        # Should extract the content between first ```json and last ```
        result = _strip_fences(text)
        assert '"a"' in result

    def test_python_fences(self):
        text = '```python\nx = 1\n```'
        assert _strip_fences(text) == 'x = 1'

    def test_python_fences_with_surrounding_text(self):
        text = 'Here:\n```python\nx = 1\n```\nDone.'
        assert _strip_fences(text) == 'x = 1'


class TestParseAssumption:
    def test_valid_full(self):
        data = {
            "type": "range", "function": "f", "line": 10,
            "description": "y ≠ 0", "violation": "y = 0",
            "suggested_layer": "L4", "suggested_direction": "D1",
            "severity": "HIGH",
        }
        a = _parse_assumption(data)
        assert a is not None
        assert a.type == "range"
        assert a.line == 10

    def test_missing_line_defaults_to_zero(self):
        data = {"type": "range", "function": "f", "description": "d",
                "violation": "v", "suggested_layer": "L4",
                "suggested_direction": "D1", "severity": "HIGH"}
        a = _parse_assumption(data)
        assert a is not None
        assert a.line == 0

    def test_missing_type_defaults_to_unknown(self):
        data = {"function": "f", "line": 1, "description": "d",
                "violation": "v", "suggested_layer": "L4",
                "suggested_direction": "D1", "severity": "HIGH"}
        a = _parse_assumption(data)
        assert a is not None
        assert a.type == "unknown"

    def test_severity_uppercased(self):
        data = {"type": "range", "function": "f", "line": 1,
                "description": "d", "violation": "v",
                "suggested_layer": "L4", "suggested_direction": "D1",
                "severity": "high"}
        a = _parse_assumption(data)
        assert a is not None
        assert a.severity == "HIGH"

    def test_invalid_line_string(self):
        data = {"type": "range", "function": "f", "line": "abc",
                "description": "d", "violation": "v",
                "suggested_layer": "L4", "suggested_direction": "D1",
                "severity": "HIGH"}
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            a = _parse_assumption(data)
        assert a is None


class TestParseInvariant:
    def test_valid_full(self):
        data = {"description": "x ≥ 0", "function": "f", "line": 10,
                "suggested_layer": "L3", "suggested_direction": "D10"}
        inv = _parse_invariant(data)
        assert inv is not None
        assert inv.description == "x ≥ 0"

    def test_missing_line(self):
        data = {"description": "x ≥ 0", "function": "f",
                "suggested_layer": "L3", "suggested_direction": "D10"}
        inv = _parse_invariant(data)
        assert inv is not None
        assert inv.line == 0


class TestParseResponse:
    def test_valid_full(self):
        assumptions, invariants = _parse_response(VALID_RESPONSE)
        assert len(assumptions) == 2
        assert len(invariants) == 1
        assert assumptions[0].type == "range"
        assert invariants[0].description == "damage ≥ 0"

    def test_empty_arrays(self):
        assumptions, invariants = _parse_response(EMPTY_RESPONSE)
        assert assumptions == []
        assert invariants == []

    def test_with_fences(self):
        text = f'```json\n{VALID_RESPONSE}\n```'
        assumptions, invariants = _parse_response(text)
        assert len(assumptions) == 2

    def test_malformed_json_raises(self):
        with pytest.raises(AnalyzeError):
            _parse_response("not json at all")

    def test_empty_string_raises(self):
        with pytest.raises(AnalyzeError):
            _parse_response("")

    def test_non_object_raises(self):
        with pytest.raises(AnalyzeError):
            _parse_response('[1, 2, 3]')

    def test_missing_assumptions_key(self):
        text = json.dumps({"invariants": []})
        assumptions, invariants = _parse_response(text)
        assert assumptions == []
        assert invariants == []

    def test_missing_invariants_key(self):
        text = json.dumps({"assumptions": []})
        assumptions, invariants = _parse_response(text)
        assert assumptions == []
        assert invariants == []

    def test_partial_invalid_entries(self):
        """Some entries valid, some invalid — valid ones kept."""
        data = {
            "assumptions": [
                {"type": "range", "function": "f", "line": 1,
                 "description": "d", "violation": "v",
                 "suggested_layer": "L4", "suggested_direction": "D1",
                 "severity": "HIGH"},
                {"line": "not a number"},  # invalid — skipped
            ],
            "invariants": [],
        }
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            assumptions, invariants = _parse_response(json.dumps(data))
        assert len(assumptions) == 1

    def test_non_dict_entries_skipped(self):
        data = {"assumptions": ["not a dict", 42, None], "invariants": []}
        assumptions, invariants = _parse_response(json.dumps(data))
        assert assumptions == []


# ── Provider Tests ─────────────────────────────────────────────────────────────


class TestCallableProvider:
    def test_wraps_callable(self):
        provider = CallableProvider(lambda s, u: "response")
        assert provider.complete("sys", "usr") == "response"

    def test_receives_both_prompts(self):
        received = []
        def fn(sys, usr):
            received.append((sys, usr))
            return "ok"
        provider = CallableProvider(fn)
        provider.complete("system", "user")
        assert received[0] == ("system", "user")


class TestOpenAIProvider:
    def test_init_defaults(self):
        provider = OpenAIProvider()
        assert provider.model == "gpt-4o-mini"
        assert provider.temperature == 0.2

    def test_init_custom(self):
        provider = OpenAIProvider(model="gpt-4", api_key="key", base_url="http://localhost")
        assert provider.model == "gpt-4"
        assert provider.api_key == "key"
        assert provider.base_url == "http://localhost"

    def test_api_key_from_env(self, monkeypatch):
        monkeypatch.setenv("OPENAI_API_KEY", "env_key")
        provider = OpenAIProvider()
        assert provider.api_key == "env_key"


class TestLLMProviderProtocol:
    def test_callable_provider_is_protocol(self):
        provider = CallableProvider(lambda s, u: "")
        assert isinstance(provider, LLMProvider)


# ── analyze_source / analyze_file Tests ────────────────────────────────────────


class TestAnalyzeSource:
    def test_with_mock_provider(self, mock_provider):
        result = analyze_source(SAMPLE_SOURCE, "test.py", provider=mock_provider)
        assert isinstance(result, AnalysisResult)
        assert result.source_file == "test.py"
        assert len(result.assumptions) == 2
        assert len(result.invariants) == 1

    def test_empty_response(self, empty_provider):
        result = analyze_source("x = 1", "empty.py", provider=empty_provider)
        assert result.assumptions == []
        assert result.invariants == []

    def test_provider_receives_prompts(self):
        received = []
        def fn(sys, usr):
            received.append((sys, usr))
            return EMPTY_RESPONSE
        result = analyze_source("x = 1", "test.py", provider=CallableProvider(fn))
        assert len(received) == 1
        assert "blind spot" in received[0][0].lower()
        assert "test.py" in received[0][1]
        assert "x = 1" in received[0][1]

    def test_malformed_response_raises(self):
        provider = CallableProvider(lambda s, u: "garbage")
        with pytest.raises(AnalyzeError):
            analyze_source("x = 1", "test.py", provider=provider)


class TestAnalyzeFile:
    def test_reads_file_and_analyzes(self, tmp_path, mock_provider):
        src = tmp_path / "example.py"
        src.write_text("def foo(): return 1\n", encoding="utf-8")
        result = analyze_file(src, provider=mock_provider)
        assert isinstance(result, AnalysisResult)
        assert "example.py" in result.source_file
        assert len(result.assumptions) == 2

    def test_nonexistent_file_raises(self):
        with pytest.raises(FileNotFoundError):
            analyze_file("nonexistent_file.py", provider=CallableProvider(lambda s, u: ""))