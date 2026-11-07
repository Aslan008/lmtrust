"""test_generation_oracles.py — the generator must ask for oracles, not probes.

Provenance: the BugsInPy differential experiment. On PySnooper-3, five of the six
generated blind-spot tests failed on BOTH the buggy and the fixed version:

    def test_type_interface_non_writable_stream(self):
        invalid_output = 12345
        get_write_function(invalid_output)      # no assertion at all

The analysis had identified the right assumption; the prompt was the problem. It
asked for tests that "VIOLATE" the assumption and told the model they were
"EXPECTED TO FAIL", which produces a probe: a test that fails on correct code
too, and therefore cannot tell a working guard from a bug.

An oracle asserts the outcome the code is supposed to produce. These tests pin
that requirement into every language prompt, so it cannot silently regress.
"""

from __future__ import annotations

import pytest

from lmtrust.analyze import Assumption
from lmtrust.generate import _SYSTEM_PROMPT, _build_generation_prompt
from lmtrust.map import BlindSpot
from lmtrust.profiles import get_profile


def _spot() -> BlindSpot:
    return BlindSpot(
        assumption=Assumption(
            type="range",
            function="divide",
            line=2,
            description="divisor is non-zero",
            violation="divisor = 0",
            suggested_layer="L4",
            suggested_direction="D1",
            severity="HIGH",
        ),
        covered=False,
        suggested_test="divide(1, 0)",
    )


# ── the Python system prompt ───────────────────────────────────────────────


def test_prompt_asks_for_an_oracle():
    assert "ORACLE" in _SYSTEM_PROMPT
    assert "never a probe" in _SYSTEM_PROMPT


def test_prompt_explains_why_a_probe_is_worthless():
    """A probe fails on correct code, so it cannot distinguish anything."""
    assert "fails on correct code" in _SYSTEM_PROMPT


def test_prompt_requires_an_assertion():
    assert "at least one assertion" in _SYSTEM_PROMPT


def test_prompt_forbids_a_bare_call():
    assert "NEVER write a test that only calls" in _SYSTEM_PROMPT


def test_prompt_no_longer_says_tests_are_expected_to_fail():
    """The old rule was the direct cause of probe generation."""
    assert "EXPECTED TO FAIL" not in _SYSTEM_PROMPT


def test_prompt_forbids_asserting_accidental_implementation_errors():
    """`pytest.raises(NameError)` locks a bug in as if it were correct."""
    assert "NameError" in _SYSTEM_PROMPT
    assert "AttributeError" in _SYSTEM_PROMPT
    assert "locks the bug in" in _SYSTEM_PROMPT


def test_prompt_says_the_assumption_beats_current_behaviour():
    assert "the assumption wins" in _SYSTEM_PROMPT


def test_example_test_carries_a_real_check():
    """The example must model the wanted shape, not just describe it."""
    example = _SYSTEM_PROMPT.split("Example output:", 1)[1]
    assert "assert " in example or "pytest.raises(ValueError)" in example


# ── the user prompt ────────────────────────────────────────────────────────


def test_user_prompt_asks_for_the_expected_outcome():
    prompt = _build_generation_prompt([_spot()], "def divide(a, b):\n    return a / b\n")
    assert "assert the outcome" in prompt
    assert "cannot tell a working guard from a bug" in prompt


def test_user_prompt_no_longer_asks_only_to_violate():
    prompt = _build_generation_prompt([_spot()], "def divide(a, b):\n    return a / b\n")
    assert "Each test must violate the assumption" not in prompt


def test_user_prompt_keeps_the_marker_instruction():
    prompt = _build_generation_prompt([_spot()], "def divide(a, b):\n    return a / b\n")
    assert "@pytest.mark.lmtrust" in prompt


# ── every language profile ─────────────────────────────────────────────────


@pytest.mark.parametrize("language", ["python", "csharp", "rust", "cpp"])
def test_every_language_profile_demands_an_oracle(language):
    """The defect was cross-language: fixing only Python would be cosmetic."""
    prompt = get_profile(language).system_prompt()
    assert "ORACLE" in prompt
    assert "never a probe" in prompt
    assert "EXPECTED TO FAIL" not in prompt


@pytest.mark.parametrize("language", ["csharp", "rust", "cpp"])
def test_every_language_example_contains_a_check(language):
    prompt = get_profile(language).system_prompt()
    example = prompt.split("Example output:", 1)[1]
    checks = ("EXPECT_", "ASSERT_", "Assert.", "assert!", "assert_eq!", "should_panic")
    assert any(check in example for check in checks), example


def test_python_profile_delegates_to_the_shared_prompt():
    assert get_profile("python").system_prompt() == _SYSTEM_PROMPT


# ── prompt override, so two prompts can be compared through one code path ──


class _RecordingProvider:
    def __init__(self) -> None:
        self.system_prompt: str | None = None

    def complete(self, system_prompt: str, user_prompt: str) -> str:
        self.system_prompt = system_prompt
        return "```python\ndef test_x():\n    assert True\n```"


def test_generate_tests_honours_a_system_prompt_override():
    """A/B testing a prompt must use the real generator, not a copy of it."""
    from lmtrust.generate import generate_tests

    provider = _RecordingProvider()
    generate_tests(
        [_spot()],
        "def divide(a, b):\n    return a / b\n",
        provider,
        system_prompt="CUSTOM LEGACY PROMPT",
    )
    assert provider.system_prompt == "CUSTOM LEGACY PROMPT"


def test_generate_tests_defaults_to_the_product_prompt():
    from lmtrust.generate import generate_tests

    provider = _RecordingProvider()
    generate_tests([_spot()], "def divide(a, b):\n    return a / b\n", provider)
    assert provider.system_prompt == _SYSTEM_PROMPT
