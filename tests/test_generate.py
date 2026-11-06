"""tests/test_generate.py — unit tests for lmtrust.generate module.

Tests the test-generation pipeline (Step 3) with **no real LLM calls**.
All LLM interaction is mocked via ``CallableProvider`` wrapping a plain
Python callable that returns canned Python test-code strings.

Each test is tagged with a ``@pytest.mark.lmtrust(layer=…, direction=…)``
marker so this file is itself a dogfood example of the LMTrust coverage
matrix.
"""

from __future__ import annotations

import textwrap
from pathlib import Path

import pytest

from lmtrust.analyze import (
    AnalysisResult,
    Assumption,
    CallableProvider,
    Invariant,
)
from lmtrust.generate import (
    GenerateError,
    GeneratedTests,
    _build_generation_prompt,
    _build_retry_prompt,
    _build_runtime_retry_prompt,
    _check_undefined_names,
    _count_test_functions,
    _extract_markers,
    _parse_generated_code,
    _runtime_heal_loop,
    generate_file,
    generate_tests,
    MAX_RETRIES,
)
from lmtrust.sandbox import PytestError
from lmtrust.map import BlindSpot


# ── Helper builders ───────────────────────────────────────────────────────────
#
# Small factory functions so every test builds real dataclass instances
# instead of relying on mocks.


def make_assumption(
    *,
    type: str = "range",
    function: str = "calculate_damage",
    line: int = 10,
    description: str = "divisor ≠ 0 (division by crit_multiplier)",
    violation: str = "crit_multiplier = 0",
    suggested_layer: str = "L4",
    suggested_direction: str = "D1",
    severity: str = "HIGH",
) -> Assumption:
    """Build a single ``Assumption`` with sensible defaults."""
    return Assumption(
        type=type,
        function=function,
        line=line,
        description=description,
        violation=violation,
        suggested_layer=suggested_layer,
        suggested_direction=suggested_direction,
        severity=severity,
    )


def make_invariant(
    *,
    description: str = "damage ≥ 0",
    function: str = "calculate_damage",
    line: int = 12,
    suggested_layer: str = "L3",
    suggested_direction: str = "D10",
) -> Invariant:
    """Build a single ``Invariant`` with sensible defaults."""
    return Invariant(
        description=description,
        function=function,
        line=line,
        suggested_layer=suggested_layer,
        suggested_direction=suggested_direction,
    )


def make_blind_spot(
    *,
    covered: bool = False,
    suggested_test: str = "Pass crit_multiplier=0 and assert ZeroDivisionError",
    assumption: Assumption | None = None,
) -> BlindSpot:
    """Build a single ``BlindSpot`` with sensible defaults."""
    return BlindSpot(
        assumption=assumption or make_assumption(),
        covered=covered,
        suggested_test=suggested_test,
    )


def make_analysis(
    assumptions: list[Assumption] | None = None,
    invariants: list[Invariant] | None = None,
    source_file: str = "src/damage.py",
) -> AnalysisResult:
    """Build an ``AnalysisResult`` from lists of assumptions / invariants."""
    return AnalysisResult(
        source_file=source_file,
        assumptions=assumptions or [],
        invariants=invariants or [],
    )


# A representative valid Python test-file string returned by a "mock LLM".
_VALID_TEST_CODE = textwrap.dedent('''\
    import pytest
    from source_module import calculate_damage


    class TestBlindSpots:

        @pytest.mark.lmtrust(layer="L4", direction="D1")
        def test_range_division_by_zero(self):
            # Assumption: divisor ≠ 0 (division by crit_multiplier)
            # Violation: crit_multiplier = 0
            result = calculate_damage(base=100, crit_multiplier=0)
            assert result is not None

        @pytest.mark.lmtrust(layer="L2", direction="D1")
        def test_boundary_negative_base(self):
            result = calculate_damage(base=-10, crit_multiplier=1.0)
            assert result >= 0
''')

# Same code but wrapped in markdown fences — simulates a chatty LLM.
# _strip_fences matches any language tag (json, python, etc.) or plain fences.
_FENCED_TEST_CODE = (
    "Here are the tests:\n\n"
    "```\n"
    + _VALID_TEST_CODE
    + "```\n\n"
    "Hope this helps!"
)

# Invalid Python — missing closing paren.
_INVALID_PYTHON = "def test_broken(:\n    pass\n"

# Source code snippet used across prompt-building tests.
_SAMPLE_SOURCE = textwrap.dedent('''\
    def calculate_damage(base, armor, crit_multiplier):
        damage = base - armor * 0.5
        if crit_multiplier > 1:
            damage *= crit_multiplier
        return damage
''')


def _mock_provider(response: str) -> CallableProvider:
    """Build a ``CallableProvider`` that always returns *response*."""
    return CallableProvider(lambda system, user: response)


# ── GeneratedTests dataclass ──────────────────────────────────────────────────


class TestGeneratedTests:
    """Property tests for the ``GeneratedTests`` dataclass."""

    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_is_valid_python_true_for_valid_code(self):
        """``is_valid_python`` returns True for syntactically valid code."""
        gt = GeneratedTests(
            code=_VALID_TEST_CODE,
            test_count=2,
            blind_spots_covered=2,
            markers=[("L4", "D1"), ("L2", "D1")],
        )
        assert gt.is_valid_python is True

    @pytest.mark.lmtrust(layer="L4", direction="D1")
    def test_is_valid_python_false_for_invalid_code(self):
        """``is_valid_python`` returns False for a syntax error."""
        gt = GeneratedTests(
            code=_INVALID_PYTHON,
            test_count=0,
            blind_spots_covered=0,
        )
        assert gt.is_valid_python is False

    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_summary_format(self):
        """``summary()`` returns the expected one-line string."""
        gt = GeneratedTests(
            code="pass\n",
            test_count=5,
            blind_spots_covered=3,
        )
        s = gt.summary()
        assert "5" in s
        assert "3" in s
        assert "test" in s.lower()
        assert "blind spot" in s.lower()

    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_summary_contract_contains_counts(self):
        """``summary()`` must mention both the test count and blind-spot count."""
        gt = GeneratedTests(code="pass\n", test_count=7, blind_spots_covered=4)
        s = gt.summary()
        assert "7" in s
        assert "4" in s

    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_to_dict_keys(self):
        """``to_dict()`` returns all expected keys."""
        gt = GeneratedTests(
            code="x = 1\n",
            test_count=1,
            blind_spots_covered=1,
            markers=[("L4", "D1")],
        )
        d = gt.to_dict()
        assert set(d.keys()) == {
            "code",
            "test_count",
            "blind_spots_covered",
            "markers",
            "is_valid_python",
        }

    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_to_dict_contract_values_match_fields(self):
        """``to_dict()`` values must match the dataclass fields."""
        gt = GeneratedTests(
            code="x = 1\n",
            test_count=2,
            blind_spots_covered=3,
            markers=[("L0", "D7"), ("L4", "D1")],
        )
        d = gt.to_dict()
        assert d["code"] == "x = 1\n"
        assert d["test_count"] == 2
        assert d["blind_spots_covered"] == 3
        assert d["markers"] == [("L0", "D7"), ("L4", "D1")]
        assert d["is_valid_python"] is True

    @pytest.mark.lmtrust(layer="L2", direction="D1")
    def test_to_dict_is_valid_python_boundary(self):
        """``to_dict()['is_valid_python']`` reflects the boundary truth value."""
        gt_valid = GeneratedTests(code="pass\n", test_count=0, blind_spots_covered=0)
        gt_invalid = GeneratedTests(code="def broken(:\n", test_count=0, blind_spots_covered=0)
        assert gt_valid.to_dict()["is_valid_python"] is True
        assert gt_invalid.to_dict()["is_valid_python"] is False

    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_default_markers_is_empty_list(self):
        """``markers`` defaults to an empty list."""
        gt = GeneratedTests(code="pass\n", test_count=0, blind_spots_covered=0)
        assert gt.markers == []


# ── _build_generation_prompt ──────────────────────────────────────────────────


class TestBuildGenerationPrompt:
    """Tests for the prompt-construction helper."""

    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_prompt_contains_source_code(self):
        """The prompt must embed the original source code."""
        bs = [make_blind_spot()]
        prompt = _build_generation_prompt(bs, _SAMPLE_SOURCE, "damage.py")
        assert "def calculate_damage" in prompt
        assert "crit_multiplier" in prompt

    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_prompt_contains_source_filename(self):
        """The prompt must mention the provided filename."""
        bs = [make_blind_spot()]
        prompt = _build_generation_prompt(bs, _SAMPLE_SOURCE, "damage.py")
        assert "damage.py" in prompt

    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_prompt_contains_blind_spot_table_header(self):
        """The prompt must include the markdown table header."""
        bs = [make_blind_spot()]
        prompt = _build_generation_prompt(bs, _SAMPLE_SOURCE)
        assert "| Severity |" in prompt
        assert "| Layer |" in prompt
        assert "| Dir |" in prompt
        assert "| Assumption |" in prompt
        assert "| Violation |" in prompt

    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_prompt_contains_blind_spot_row(self):
        """The prompt must include a table row for each blind spot."""
        a = make_assumption(
            function="calculate_damage",
            description="divisor ≠ 0",
            violation="crit_multiplier = 0",
            suggested_layer="L4",
            suggested_direction="D1",
            severity="HIGH",
        )
        bs = [make_blind_spot(assumption=a)]
        prompt = _build_generation_prompt(bs, _SAMPLE_SOURCE)
        assert "calculate_damage" in prompt
        assert "divisor ≠ 0" in prompt
        assert "crit_multiplier = 0" in prompt
        assert "HIGH" in prompt
        assert "L4" in prompt
        assert "D1" in prompt

    @pytest.mark.lmtrust(layer="L2", direction="D1")
    def test_prompt_blind_spot_count_boundary(self):
        """The prompt header reports the exact count of blind spots."""
        bsp = [make_blind_spot(), make_blind_spot(), make_blind_spot()]
        prompt = _build_generation_prompt(bsp, _SAMPLE_SOURCE)
        assert "3" in prompt

    @pytest.mark.lmtrust(layer="L9", direction="D3")
    def test_prompt_empty_blind_spots(self):
        """An empty blind-spot list still produces a valid prompt with count 0."""
        prompt = _build_generation_prompt([], _SAMPLE_SOURCE)
        assert "0" in prompt
        assert "| Severity |" in prompt  # table header still present

    @pytest.mark.lmtrust(layer="L4", direction="D1")
    def test_prompt_multiple_blind_spots_all_appear(self):
        """Every blind spot must appear in the prompt table."""
        a1 = make_assumption(function="func_a", description="assumption A", violation="viol A")
        a2 = make_assumption(function="func_b", description="assumption B", violation="viol B")
        bsp = [make_blind_spot(assumption=a1), make_blind_spot(assumption=a2)]
        prompt = _build_generation_prompt(bsp, _SAMPLE_SOURCE)
        assert "func_a" in prompt
        assert "func_b" in prompt
        assert "assumption A" in prompt
        assert "assumption B" in prompt


# ── _parse_generated_code ──────────────────────────────────────────────────────


class TestParseGeneratedCode:
    """Tests for the response-parsing helper."""

    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_parses_plain_valid_code(self):
        """Valid Python without fences is returned as-is."""
        result = _parse_generated_code(_VALID_TEST_CODE)
        assert "def test_range_division_by_zero" in result
        assert result == _VALID_TEST_CODE.strip()

    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_strips_markdown_fences(self):
        """Code wrapped in ```python fences is extracted correctly."""
        result = _parse_generated_code(_FENCED_TEST_CODE)
        assert result == _VALID_TEST_CODE.strip()
        assert "```" not in result
        assert "Hope this helps" not in result

    @pytest.mark.lmtrust(layer="L4", direction="D1")
    def test_invalid_python_raises_generate_error(self):
        """A syntax error in the response raises ``GenerateError``."""
        with pytest.raises(GenerateError, match="syntax errors"):
            _parse_generated_code(_INVALID_PYTHON)

    @pytest.mark.lmtrust(layer="L9", direction="D3")
    def test_garbage_text_raises_generate_error(self):
        """A response with no valid Python raises ``GenerateError``."""
        with pytest.raises(GenerateError):
            _parse_generated_code("This is just prose, not Python code at all.")

    @pytest.mark.lmtrust(layer="L2", direction="D1")
    def test_strips_plain_fences_without_language(self):
        """Fences without a language tag are also stripped."""
        code = "```\nx = 1\n```"
        result = _parse_generated_code(code)
        assert result == "x = 1"

    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_parsed_code_is_valid_python(self):
        """The output of ``_parse_generated_code`` must itself be valid Python."""
        result = _parse_generated_code(_FENCED_TEST_CODE)
        gt = GeneratedTests(code=result, test_count=0, blind_spots_covered=0)
        assert gt.is_valid_python is True


# ── _count_test_functions ──────────────────────────────────────────────────────


class TestCountTestFunctions:
    """Tests for the AST-based test-function counter."""

    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_counts_two_test_functions(self):
        """Two ``def test_*`` functions are counted correctly."""
        assert _count_test_functions(_VALID_TEST_CODE) == 2

    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_counts_zero_when_no_tests(self):
        """Code with no test functions returns 0."""
        code = "def helper():\n    return 42\n"
        assert _count_test_functions(code) == 0

    @pytest.mark.lmtrust(layer="L2", direction="D1")
    def test_counts_boundary_single(self):
        """Exactly one test function returns 1."""
        code = "def test_one():\n    pass\n"
        assert _count_test_functions(code) == 1

    @pytest.mark.lmtrust(layer="L4", direction="D1")
    def test_ignores_non_test_functions(self):
        """Functions not starting with ``test_`` are not counted."""
        code = textwrap.dedent('''\
            def test_real():
                pass

            def helper():
                pass

            def test_also_real():
                pass
        ''')
        assert _count_test_functions(code) == 2

    @pytest.mark.lmtrust(layer="L9", direction="D3")
    def test_invalid_syntax_returns_zero(self):
        """A SyntaxError yields 0 rather than raising."""
        assert _count_test_functions(_INVALID_PYTHON) == 0

    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_counts_methods_inside_class(self):
        """Test methods inside a class are counted."""
        code = textwrap.dedent('''\
            class TestBlindSpots:
                def test_a(self):
                    pass
                def test_b(self):
                    pass
                def helper(self):
                    pass
        ''')
        assert _count_test_functions(code) == 2


# ── _extract_markers ───────────────────────────────────────────────────────────


class TestExtractMarkers:
    """Tests for the regex-based marker extractor."""

    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_extracts_two_markers(self):
        """Both (layer, direction) pairs are extracted from valid test code."""
        markers = _extract_markers(_VALID_TEST_CODE)
        assert ("L4", "D1") in markers
        assert ("L2", "D1") in markers
        assert len(markers) == 2

    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_extracts_single_marker(self):
        """A single marker is extracted as a one-element list."""
        code = '@pytest.mark.lmtrust(layer="L0", direction="D7")\ndef test_x():\n    pass\n'
        markers = _extract_markers(code)
        assert markers == [("L0", "D7")]

    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_no_markers_returns_empty(self):
        """Code with no markers returns an empty list."""
        code = "def test_x():\n    pass\n"
        assert _extract_markers(code) == []

    @pytest.mark.lmtrust(layer="L2", direction="D1")
    def test_single_quotes_also_matched(self):
        """Markers using single quotes are also extracted."""
        code = "@pytest.mark.lmtrust(layer='L4', direction='D1')\ndef test_x():\n    pass\n"
        markers = _extract_markers(code)
        assert ("L4", "D1") in markers

    @pytest.mark.lmtrust(layer="L4", direction="D1")
    def test_extracts_various_layer_direction_combos(self):
        """Different layer/direction combos are all extracted."""
        code = textwrap.dedent('''\
            @pytest.mark.lmtrust(layer="L0", direction="D7")
            def test_a():
                pass

            @pytest.mark.lmtrust(layer="L1", direction="D7")
            def test_b():
                pass

            @pytest.mark.lmtrust(layer="L9", direction="D3")
            def test_c():
                pass
        ''')
        markers = _extract_markers(code)
        assert ("L0", "D7") in markers
        assert ("L1", "D7") in markers
        assert ("L9", "D3") in markers
        assert len(markers) == 3

    @pytest.mark.lmtrust(layer="L2", direction="D1")
    def test_whitespace_tolerance(self):
        """Extra whitespace inside the marker call is tolerated."""
        code = '@pytest.mark.lmtrust(  layer = "L4" ,  direction = "D1"  )\ndef test_x():\n    pass\n'
        markers = _extract_markers(code)
        assert ("L4", "D1") in markers


# ── generate_tests ────────────────────────────────────────────────────────────


class TestGenerateTests:
    """Tests for the public ``generate_tests`` function with a mock provider."""

    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_generates_valid_tests(self):
        """A mock provider returning valid code produces a correct ``GeneratedTests``."""
        provider = _mock_provider(_VALID_TEST_CODE)
        bsp = [make_blind_spot()]
        result = generate_tests(bsp, _SAMPLE_SOURCE, provider)
        assert isinstance(result, GeneratedTests)
        assert result.is_valid_python is True
        assert result.test_count == 2
        assert result.blind_spots_covered == 1
        assert ("L4", "D1") in result.markers

    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_generated_code_matches_parsed_response(self):
        """The ``code`` field equals the fence-stripped LLM response."""
        provider = _mock_provider(_FENCED_TEST_CODE)
        bsp = [make_blind_spot()]
        result = generate_tests(bsp, _SAMPLE_SOURCE, provider)
        assert result.code == _VALID_TEST_CODE.strip()

    @pytest.mark.lmtrust(layer="L9", direction="D3")
    def test_empty_blind_spots_returns_empty_result(self):
        """An empty blind-spot list short-circuits with a no-op result."""
        provider = _mock_provider(_VALID_TEST_CODE)
        result = generate_tests([], _SAMPLE_SOURCE, provider)
        assert result.test_count == 0
        assert result.blind_spots_covered == 0
        assert result.markers == []
        assert "No uncovered" in result.code

    @pytest.mark.lmtrust(layer="L9", direction="D3")
    def test_all_covered_blind_spots_returns_empty_result(self):
        """When every blind spot is already covered, no tests are generated."""
        provider = _mock_provider(_VALID_TEST_CODE)
        bsp = [make_blind_spot(covered=True), make_blind_spot(covered=True)]
        result = generate_tests(bsp, _SAMPLE_SOURCE, provider)
        assert result.test_count == 0
        assert result.blind_spots_covered == 0
        assert result.markers == []
        assert "already covered" in result.code

    @pytest.mark.lmtrust(layer="L4", direction="D1")
    def test_invalid_response_raises_generate_error(self):
        """An LLM response with invalid Python raises ``GenerateError``."""
        provider = _mock_provider(_INVALID_PYTHON)
        bsp = [make_blind_spot()]
        with pytest.raises(GenerateError, match="syntax errors"):
            generate_tests(bsp, _SAMPLE_SOURCE, provider)

    @pytest.mark.lmtrust(layer="L2", direction="D1")
    def test_only_uncovered_blind_spots_counted(self):
        """``blind_spots_covered`` counts only uncovered blind spots."""
        provider = _mock_provider(_VALID_TEST_CODE)
        bsp = [
            make_blind_spot(covered=False),
            make_blind_spot(covered=True),
            make_blind_spot(covered=False),
        ]
        result = generate_tests(bsp, _SAMPLE_SOURCE, provider)
        assert result.blind_spots_covered == 2

    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_provider_receives_system_and_user_prompt(self):
        """The mock provider's callable receives both prompts."""
        received: dict = {}

        def capture(system, user):
            received["system"] = system
            received["user"] = user
            return _VALID_TEST_CODE

        provider = CallableProvider(capture)
        bsp = [make_blind_spot()]
        generate_tests(bsp, _SAMPLE_SOURCE, provider)
        assert "system" in received
        assert "user" in received
        assert "blind spot test generator" in received["system"]
        assert "calculate_damage" in received["user"]

    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_source_filename_appears_in_prompt(self):
        """The custom ``source_filename`` is passed through to the prompt."""
        received: dict = {}

        def capture(system, user):
            received["user"] = user
            return _VALID_TEST_CODE

        provider = CallableProvider(capture)
        bsp = [make_blind_spot()]
        generate_tests(bsp, _SAMPLE_SOURCE, provider, source_filename="my_module.py")
        assert "my_module.py" in received["user"]


# ── generate_file ──────────────────────────────────────────────────────────────


class TestGenerateFile:
    """End-to-end tests for ``generate_file`` with a mock provider and temp dir."""

    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_writes_output_file(self, tmp_path):
        """``generate_file`` writes a test file to the output directory."""
        # Write a dummy source file
        src = tmp_path / "damage.py"
        src.write_text(_SAMPLE_SOURCE, encoding="utf-8")

        # Build an analysis result with one uncovered assumption
        analysis = make_analysis(assumptions=[make_assumption()])

        provider = _mock_provider(_VALID_TEST_CODE)
        out_dir = tmp_path / "generated_tests"

        result = generate_file(
            source_path=src,
            analysis_result=analysis,
            provider=provider,
            output_dir=out_dir,
        )

        expected_file = out_dir / "test_blind_spots_damage.py"
        assert expected_file.exists()
        written = expected_file.read_text(encoding="utf-8")
        assert written == result.code
        assert "def test_range_division_by_zero" in written

    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_returns_generated_tests_object(self, tmp_path):
        """``generate_file`` returns a ``GeneratedTests`` with correct counts."""
        src = tmp_path / "damage.py"
        src.write_text(_SAMPLE_SOURCE, encoding="utf-8")
        analysis = make_analysis(assumptions=[make_assumption()])

        provider = _mock_provider(_VALID_TEST_CODE)
        result = generate_file(
            source_path=src,
            analysis_result=analysis,
            provider=provider,
            output_dir=tmp_path / "out",
        )
        assert isinstance(result, GeneratedTests)
        assert result.test_count == 2
        assert result.blind_spots_covered == 1

    @pytest.mark.lmtrust(layer="L9", direction="D3")
    def test_no_assumptions_writes_placeholder(self, tmp_path):
        """When there are no assumptions, the output file contains a no-op comment."""
        src = tmp_path / "damage.py"
        src.write_text(_SAMPLE_SOURCE, encoding="utf-8")
        analysis = make_analysis(assumptions=[])

        provider = _mock_provider(_VALID_TEST_CODE)
        out_dir = tmp_path / "out"
        result = generate_file(
            source_path=src,
            analysis_result=analysis,
            provider=provider,
            output_dir=out_dir,
        )
        assert result.test_count == 0
        expected_file = out_dir / "test_blind_spots_damage.py"
        assert expected_file.exists()
        content = expected_file.read_text(encoding="utf-8")
        assert "No uncovered" in content

    @pytest.mark.lmtrust(layer="L4", direction="D1")
    def test_missing_provider_raises_value_error(self, tmp_path):
        """Calling ``generate_file`` without a provider raises ``ValueError``."""
        src = tmp_path / "damage.py"
        src.write_text(_SAMPLE_SOURCE, encoding="utf-8")
        analysis = make_analysis(assumptions=[make_assumption()])

        with pytest.raises(ValueError, match="provider is required"):
            generate_file(
                source_path=src,
                analysis_result=analysis,
                provider=None,
                output_dir=tmp_path / "out",
            )

    @pytest.mark.lmtrust(layer="L2", direction="D1")
    def test_output_dir_created_if_missing(self, tmp_path):
        """The output directory is created if it does not yet exist."""
        src = tmp_path / "damage.py"
        src.write_text(_SAMPLE_SOURCE, encoding="utf-8")
        analysis = make_analysis(assumptions=[make_assumption()])

        provider = _mock_provider(_VALID_TEST_CODE)
        nested = tmp_path / "deeply" / "nested" / "out"
        generate_file(
            source_path=src,
            analysis_result=analysis,
            provider=provider,
            output_dir=nested,
        )
        assert nested.exists()
        assert (nested / "test_blind_spots_damage.py").exists()

    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_filename_uses_source_stem(self, tmp_path):
        """The output filename is derived from the source file's stem."""
        src = tmp_path / "combat_math.py"
        src.write_text(_SAMPLE_SOURCE, encoding="utf-8")
        analysis = make_analysis(assumptions=[make_assumption()])

        provider = _mock_provider(_VALID_TEST_CODE)
        out_dir = tmp_path / "out"
        generate_file(
            source_path=src,
            analysis_result=analysis,
            provider=provider,
            output_dir=out_dir,
        )
        assert (out_dir / "test_blind_spots_combat_math.py").exists()

    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_coverage_matrix_filters_covered(self, tmp_path):
        """A coverage matrix marking the cell as covered prevents generation."""
        from lmtrust.coverage import CoverageMatrix, TestItem

        src = tmp_path / "damage.py"
        src.write_text(_SAMPLE_SOURCE, encoding="utf-8")
        # Assumption at L4/D1 — coverage says L4/D1 is already covered
        analysis = make_analysis(assumptions=[make_assumption(suggested_layer="L4", suggested_direction="D1")])
        coverage = CoverageMatrix(items=[
            TestItem(
                name="TestExisting::test_x",
                layer="L4",
                direction="D1",
                source="marker",
                class_name="TestExisting",
                lineno=5,
            ),
        ])

        provider = _mock_provider(_VALID_TEST_CODE)
        result = generate_file(
            source_path=src,
            analysis_result=analysis,
            coverage_matrix=coverage,
            provider=provider,
            output_dir=tmp_path / "out",
        )
        assert result.test_count == 0
        assert result.blind_spots_covered == 0
        # When all blind spots are covered, generate_tests receives an empty
        # uncovered list and short-circuits with a no-op comment.
        assert "No uncovered" in result.code or "already covered" in result.code

# ── Self-Healing Tests ──────────────────────────────────────────────────────────


class TestSelfHealing:
    """Tests for the self-healing retry loop in ``generate_tests``."""

    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_self_healing_succeeds_on_retry(self):
        """Provider returns invalid code first, valid code second — succeeds."""
        responses = [_INVALID_PYTHON, _VALID_TEST_CODE]
        call_count = [0]

        def fn(system, user):
            idx = min(call_count[0], len(responses) - 1)
            call_count[0] += 1
            return responses[idx]

        provider = CallableProvider(fn)
        bsp = [make_blind_spot()]
        result = generate_tests(bsp, _SAMPLE_SOURCE, provider)
        assert result.is_valid_python is True
        assert call_count[0] == 2, "Provider should be called twice (1 fail + 1 success)"

    @pytest.mark.lmtrust(layer="L4", direction="D1")
    def test_self_healing_exhausts_retries(self):
        """Provider always returns invalid code — raises after MAX_RETRIES."""
        provider = _mock_provider(_INVALID_PYTHON)
        bsp = [make_blind_spot()]
        with pytest.raises(GenerateError, match="Failed to generate valid code"):
            generate_tests(bsp, _SAMPLE_SOURCE, provider)

    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_self_healing_max_retries_constant(self):
        """``MAX_RETRIES`` is 3."""
        from lmtrust.generate import MAX_RETRIES
        assert MAX_RETRIES == 3

    @pytest.mark.lmtrust(layer="L4", direction="D3")
    def test_self_healing_calls_provider_max_retries_times(self):
        """Provider is called exactly MAX_RETRIES times when all fail."""
        call_count = [0]

        def fn(system, user):
            call_count[0] += 1
            return _INVALID_PYTHON

        provider = CallableProvider(fn)
        bsp = [make_blind_spot()]
        with pytest.raises(GenerateError):
            generate_tests(bsp, _SAMPLE_SOURCE, provider)
        from lmtrust.generate import MAX_RETRIES
        assert call_count[0] == MAX_RETRIES

    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_valid_first_try_no_retry(self):
        """Valid code on first attempt does not trigger retry."""
        call_count = [0]

        def fn(system, user):
            call_count[0] += 1
            return _VALID_TEST_CODE

        provider = CallableProvider(fn)
        bsp = [make_blind_spot()]
        result = generate_tests(bsp, _SAMPLE_SOURCE, provider)
        assert result.is_valid_python is True
        assert call_count[0] == 1, "Provider should be called only once"

    @pytest.mark.lmtrust(layer="L1", direction="D3")
    def test_retry_prompt_contains_error_message(self):
        """The retry prompt sent to the LLM includes the SyntaxError text."""
        received_prompts: list[str] = []

        def fn(system, user):
            received_prompts.append(user)
            if len(received_prompts) == 1:
                return _INVALID_PYTHON
            return _VALID_TEST_CODE

        provider = CallableProvider(fn)
        bsp = [make_blind_spot()]
        generate_tests(bsp, _SAMPLE_SOURCE, provider)
        assert len(received_prompts) == 2
        # The retry prompt should contain error context
        assert "SyntaxError" in received_prompts[1] or "syntax errors" in received_prompts[1]

    @pytest.mark.lmtrust(layer="L4", direction="D1")
    def test_cache_invalidation_called_on_retry(self):
        """When provider has ``invalidate``, it is called on failed attempts."""
        from lmtrust.cache import CacheProvider

        invalidate_calls: list[tuple] = []
        inner = CallableProvider(lambda s, u: _INVALID_PYTHON)
        cache = CacheProvider(inner, cache_dir=Path("/tmp/_test_invalidate"))

        # Track invalidate calls
        original_invalidate = cache.invalidate
        def tracking_invalidate(sys_prompt, usr_prompt):
            invalidate_calls.append((sys_prompt, usr_prompt))
            return original_invalidate(sys_prompt, usr_prompt)
        cache.invalidate = tracking_invalidate

        bsp = [make_blind_spot()]
        with pytest.raises(GenerateError):
            generate_tests(bsp, _SAMPLE_SOURCE, cache)
        # Should have been called for each failed attempt (all 3 fail)
        assert len(invalidate_calls) == 3

    @pytest.mark.lmtrust(layer="L2", direction="D1")
    def test_retry_prompt_differs_from_original(self):
        """The retry prompt is different from the original prompt."""
        received_prompts: list[str] = []

        def fn(system, user):
            received_prompts.append(user)
            return _INVALID_PYTHON

        provider = CallableProvider(fn)
        bsp = [make_blind_spot()]
        with pytest.raises(GenerateError):
            generate_tests(bsp, _SAMPLE_SOURCE, provider)
        # First prompt is the original, second is a retry prompt
        assert len(received_prompts) == 3
        assert received_prompts[0] != received_prompts[1]
        # Retry prompts contain the error context
        assert "error" in received_prompts[1].lower() or "syntax" in received_prompts[1].lower()

    @pytest.mark.lmtrust(layer="L9", direction="D3")
    def test_empty_response_triggers_retry(self):
        """An empty LLM response also triggers the retry loop."""
        call_count = [0]

        def fn(system, user):
            call_count[0] += 1
            if call_count[0] == 1:
                return ""
            return _VALID_TEST_CODE

        provider = CallableProvider(fn)
        bsp = [make_blind_spot()]
        result = generate_tests(bsp, _SAMPLE_SOURCE, provider)
        assert result.is_valid_python is True
        assert call_count[0] == 2


class TestBuildRetryPrompt:
    """Tests for the ``_build_retry_prompt`` helper."""

    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_contains_error_message(self):
        prompt = _build_retry_prompt("SyntaxError: invalid syntax", "def x(:\n", "original")
        assert "SyntaxError: invalid syntax" in prompt

    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_contains_previous_code(self):
        prompt = _build_retry_prompt("error", "def broken(:\n    pass\n", "original")
        assert "def broken" in prompt

    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_contains_original_prompt(self):
        prompt = _build_retry_prompt("error", "code", "Generate tests for foo")
        assert "Generate tests for foo" in prompt

    @pytest.mark.lmtrust(layer="L2", direction="D1")
    def test_truncates_long_code(self):
        long_code = "x = 1\n" * 200
        prompt = _build_retry_prompt("error", long_code, "original")
        # The snippet should be truncated to 500 chars
        assert len(prompt) < len(long_code) + 500

    @pytest.mark.lmtrust(layer="L9", direction="D3")
    def test_empty_code_shows_placeholder(self):
        prompt = _build_retry_prompt("error", "", "original")
        assert "(empty)" in prompt


class TestCheckUndefinedNames:
    """Tests for the ``_check_undefined_names`` helper."""

    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_no_warnings_for_valid_code(self):
        code = "import pytest\nx = 1\nprint(x)\n"
        warnings = _check_undefined_names(code)
        assert warnings == []

    @pytest.mark.lmtrust(layer="L4", direction="D1")
    def test_detects_undefined_name(self):
        code = "result = undefined_function()\n"
        warnings = _check_undefined_names(code)
        assert any("undefined_function" in w for w in warnings)

    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_ignores_builtins(self):
        code = "x = len([1, 2, 3])\nprint(x)\n"
        warnings = _check_undefined_names(code)
        assert "len" not in " ".join(warnings)

    @pytest.mark.lmtrust(layer="L2", direction="D1")
    def test_syntax_error_returns_empty(self):
        warnings = _check_undefined_names("def broken(:\n")
        assert warnings == []

    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_imported_names_not_flagged(self):
        code = "import os\nos.path.join('a', 'b')\n"
        warnings = _check_undefined_names(code)
        assert "os" not in " ".join(warnings)

    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_function_params_not_flagged(self):
        code = "def test_foo(x):\n    return x + 1\n"
        warnings = _check_undefined_names(code)
        assert "x" not in " ".join(warnings)
# ── Runtime Healing: _build_runtime_retry_prompt ─────────────────────────────


class TestBuildRuntimeRetryPrompt:
    """Tests for ``_build_runtime_retry_prompt``."""

    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_contains_error_summary(self):
        errors = [
            PytestError("test_foo", "ImportError", "No module named 'bar'"),
        ]
        prompt = _build_runtime_retry_prompt(
            "pytest output", errors, "previous code", "original prompt",
        )
        assert "1 runtime error" in prompt
        assert "test_foo" in prompt
        assert "ImportError" in prompt

    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_contains_pytest_output(self):
        pytest_output = "========================= 2 errors in 0.12s ========================="
        prompt = _build_runtime_retry_prompt(
            pytest_output, [], "code", "original",
        )
        assert pytest_output in prompt

    @pytest.mark.lmtrust(layer="L2", direction="D1")
    def test_contains_previous_code(self):
        code = "def test_foo():\n    pass\n"
        prompt = _build_runtime_retry_prompt(
            "output", [], code, "original",
        )
        assert "def test_foo" in prompt

    @pytest.mark.lmtrust(layer="L2", direction="D1")
    def test_contains_original_prompt(self):
        prompt = _build_runtime_retry_prompt(
            "output", [], "code", "ANALYZE_THIS_SOURCE",
        )
        assert "ANALYZE_THIS_SOURCE" in prompt

    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_includes_fix_instruction(self):
        prompt = _build_runtime_retry_prompt(
            "output", [], "code", "original",
        )
        assert "fix" in prompt.lower()
        assert "ONLY Python code" in prompt

    @pytest.mark.lmtrust(layer="L9", direction="D3")
    def test_empty_code_uses_placeholder(self):
        prompt = _build_runtime_retry_prompt(
            "output", [], "", "original",
        )
        assert "(empty)" in prompt

    @pytest.mark.lmtrust(layer="L2", direction="D1")
    def test_code_truncated(self):
        long_code = "x = 1\n" * 1000
        prompt = _build_runtime_retry_prompt(
            "output", [], long_code, "original",
        )
        # Code is truncated to 2000 chars
        assert len(prompt) < 5000  # prompt + overhead < 5000

    @pytest.mark.lmtrust(layer="L2", direction="D1")
    def test_pytest_output_truncated(self):
        long_output = "line\n" * 2000
        prompt = _build_runtime_retry_prompt(
            long_output, [], "code", "original",
        )
        # Output is truncated to 3000 chars
        assert len(prompt) < 6000


# ── Runtime Healing: _runtime_heal_loop ───────────────────────────────────────


def _make_completed(returncode: int, stdout: str, stderr: str = ""):
    """Build a CompletedProcess-like object for mock sandbox runner."""
    from subprocess import CompletedProcess
    return CompletedProcess(
        args=[], returncode=returncode, stdout=stdout, stderr=stderr,
    )


def _clean_runner(*args, **kwargs):
    """Mock runner that returns a clean pytest result (all passed)."""
    return _make_completed(0, "5 passed in 0.12s\n")


def _error_runner(*args, **kwargs):
    """Mock runner that always returns ERROR entries."""
    return _make_completed(
        1,
        "2 errors in 0.12s\n"
        "ERROR tests/test_foo.py::test_a - ImportError: No module named 'bar'\n"
        "ERROR tests/test_foo.py::test_b - fixture 'x' not found\n",
    )


class _SequenceRunner:
    """Mock runner that returns a sequence of results.

    First call returns errors, subsequent calls return clean.
    """

    def __init__(self, n_errors: int = 1):
        self.n_errors = n_errors
        self.calls = 0

    def __call__(self, *args, **kwargs):
        self.calls += 1
        if self.calls <= self.n_errors:
            return _make_completed(
                1,
                "1 errors in 0.12s\n"
                "ERROR tests/test_foo.py::test_a - ImportError: bad\n",
            )
        return _make_completed(0, "1 passed in 0.12s\n")


class TestRuntimeHealLoop:
    """Tests for ``_runtime_heal_loop``."""

    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_clean_on_first_try(self):
        """No errors → returns original code immediately."""
        provider = _mock_provider(_VALID_TEST_CODE)
        result = _runtime_heal_loop(
            _VALID_TEST_CODE, provider, "original", 3,
            sandbox_runner=_clean_runner,
        )
        assert result == _VALID_TEST_CODE

    @pytest.mark.lmtrust(layer="L4", direction="D1")
    def test_heals_after_one_error(self):
        """Error on first run, clean on second → returns healed code."""
        seq = _SequenceRunner(n_errors=1)
        healed_code = textwrap.dedent('''\
            import pytest
            from correct_module import calculate_damage

            class TestBlindSpots:
                @pytest.mark.lmtrust(layer="L4", direction="D1")
                def test_fixed(self):
                    assert True
        ''')
        # Provider returns healed code on retry
        call_count = [0]

        def mock_complete(system, user):
            call_count[0] += 1
            if call_count[0] == 1:
                return healed_code
            return _VALID_TEST_CODE

        provider = CallableProvider(mock_complete)
        result = _runtime_heal_loop(
            _VALID_TEST_CODE, provider, "original", 3,
            sandbox_runner=seq,
        )
        assert result.strip() == healed_code.strip()
        assert seq.calls == 2  # First error, second clean

    @pytest.mark.lmtrust(layer="L4", direction="D1")
    def test_all_retries_exhausted(self):
        """All retries fail → returns best-effort code."""
        provider = _mock_provider(_VALID_TEST_CODE)
        result = _runtime_heal_loop(
            _VALID_TEST_CODE, provider, "original", 2,
            sandbox_runner=_error_runner,
        )
        # Returns the last code from provider (best effort)
        assert "import pytest" in result

    @pytest.mark.lmtrust(layer="L2", direction="D1")
    def test_zero_retries(self):
        """max_retries=0 → loop doesn't run, returns original code."""
        provider = _mock_provider(_VALID_TEST_CODE)
        result = _runtime_heal_loop(
            _VALID_TEST_CODE, provider, "original", 0,
            sandbox_runner=_error_runner,
        )
        assert result == _VALID_TEST_CODE

    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_invalidate_called_on_provider(self):
        """CacheProvider.invalidate is called when errors are found."""
        from lmtrust.cache import CacheProvider

        inner = _mock_provider(_VALID_TEST_CODE)
        cache = CacheProvider(inner, cache_dir="/tmp/test_lmtrust_cache")
        # Track invalidate calls
        invalidated = []
        original_invalidate = cache.invalidate

        def tracking_invalidate(system, user):
            invalidated.append((system, user))
            return original_invalidate(system, user)

        cache.invalidate = tracking_invalidate

        seq = _SequenceRunner(n_errors=1)
        _runtime_heal_loop(
            _VALID_TEST_CODE, cache, "original", 3,
            sandbox_runner=seq,
        )
        assert len(invalidated) > 0

    @pytest.mark.lmtrust(layer="L9", direction="D3")
    def test_syntax_error_in_retry_skipped(self):
        """If LLM returns broken syntax in retry, loop continues."""
        seq = _SequenceRunner(n_errors=2)
        call_count = [0]

        def mock_complete(system, user):
            call_count[0] += 1
            if call_count[0] == 1:
                return "def broken(:\n"  # Syntax error
            return _VALID_TEST_CODE

        provider = CallableProvider(mock_complete)
        result = _runtime_heal_loop(
            _VALID_TEST_CODE, provider, "original", 3,
            sandbox_runner=seq,
        )
        # After syntax error is skipped, second retry succeeds
        assert "import pytest" in result


# ── Runtime Healing: generate_tests integration ──────────────────────────────


class TestGenerateTestsWithRuntimeHeal:
    """Integration tests for ``generate_tests`` with ``runtime_heal=True``."""

    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_runtime_heal_disabled_by_default(self):
        """Without runtime_heal, no sandbox calls are made."""
        bs = [make_blind_spot()]
        provider = _mock_provider(_VALID_TEST_CODE)
        result = generate_tests(bs, _SAMPLE_SOURCE, provider)
        assert result.code.strip() == _VALID_TEST_CODE.strip()
        assert result.test_count == 2

    @pytest.mark.lmtrust(layer="L4", direction="D1")
    def test_runtime_heal_clean_first_try(self):
        """Runtime heal with clean sandbox → same code returned."""
        bs = [make_blind_spot()]
        provider = _mock_provider(_VALID_TEST_CODE)
        result = generate_tests(
            bs, _SAMPLE_SOURCE, provider,
            runtime_heal=True,
            sandbox_runner=_clean_runner,
        )
        assert result.code.strip() == _VALID_TEST_CODE.strip()
        assert result.test_count == 2

    @pytest.mark.lmtrust(layer="L4", direction="D1")
    def test_runtime_heal_with_errors(self):
        """Runtime heal with errors → LLM called again for fix."""
        bs = [make_blind_spot()]
        healed = textwrap.dedent('''\
            import pytest
            from correct import calculate_damage

            class TestBlindSpots:
                @pytest.mark.lmtrust(layer="L4", direction="D1")
                def test_healed(self):
                    assert True
        ''')
        call_count = [0]

        def mock_complete(system, user):
            call_count[0] += 1
            if call_count[0] == 1:
                return _VALID_TEST_CODE
            return healed

        provider = CallableProvider(mock_complete)
        seq = _SequenceRunner(n_errors=1)
        result = generate_tests(
            bs, _SAMPLE_SOURCE, provider,
            runtime_heal=True,
            sandbox_runner=seq,
        )
        assert call_count[0] >= 2  # Initial + at least 1 retry
        assert "import pytest" in result.code

    @pytest.mark.lmtrust(layer="L2", direction="D1")
    def test_runtime_heal_max_retries(self):
        """Runtime heal respects max_retries."""
        bs = [make_blind_spot()]
        provider = _mock_provider(_VALID_TEST_CODE)
        result = generate_tests(
            bs, _SAMPLE_SOURCE, provider,
            runtime_heal=True,
            runtime_max_retries=1,
            sandbox_runner=_error_runner,
        )
        # Returns best-effort code after 1 retry
        assert "import pytest" in result.code

    @pytest.mark.lmtrust(layer="L9", direction="D3")
    def test_runtime_heal_empty_blind_spots(self):
        """Empty blind spots → no generation, no sandbox call."""
        provider = _mock_provider(_VALID_TEST_CODE)
        result = generate_tests(
            [], _SAMPLE_SOURCE, provider,
            runtime_heal=True,
            sandbox_runner=_error_runner,
        )
        assert result.test_count == 0
        assert "No uncovered" in result.code

    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_runtime_heal_all_covered(self):
        """All blind spots covered → no generation, no sandbox call."""
        bs = [make_blind_spot(covered=True)]
        provider = _mock_provider(_VALID_TEST_CODE)
        result = generate_tests(
            bs, _SAMPLE_SOURCE, provider,
            runtime_heal=True,
            sandbox_runner=_error_runner,
        )
        assert result.test_count == 0
        assert "already covered" in result.code


# ── Runtime Healing: generate_file integration ────────────────────────────────


class TestGenerateFileWithRuntimeHeal:
    """Integration tests for ``generate_file`` with ``runtime_heal=True``."""

    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_generate_file_passes_runtime_heal(self, tmp_path):
        """generate_file passes runtime_heal through to generate_tests."""
        source = tmp_path / "source.py"
        source.write_text(_SAMPLE_SOURCE)
        analysis = make_analysis(assumptions=[make_assumption()])
        provider = _mock_provider(_VALID_TEST_CODE)
        output = tmp_path / "output"

        result = generate_file(
            source, analysis, None, provider, output,
            runtime_heal=True,
            sandbox_runner=_clean_runner,
        )
        assert result.code.strip() == _VALID_TEST_CODE.strip()
        assert (output / "test_blind_spots_source.py").exists()

    @pytest.mark.lmtrust(layer="L4", direction="D1")
    def test_generate_file_with_heal_retries(self, tmp_path):
        """generate_file passes runtime_max_retries through."""
        source = tmp_path / "source.py"
        source.write_text(_SAMPLE_SOURCE)
        analysis = make_analysis(assumptions=[make_assumption()])
        provider = _mock_provider(_VALID_TEST_CODE)
        output = tmp_path / "output"

        result = generate_file(
            source, analysis, None, provider, output,
            runtime_heal=True,
            runtime_max_retries=1,
            sandbox_runner=_error_runner,
        )
        assert "import pytest" in result.code