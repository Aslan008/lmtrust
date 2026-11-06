"""Tests for src/lmtrust/sandbox.py — covering blind spots and core contracts.

Blind spots documented:
    B5 (HIGH): parse_pytest_output(None) crashes with AttributeError.
    B6 (MEDIUM): _RE_ERROR_LINE does not match ERROR lines without '::'.
    B7 (LOW): PytestResult with all-zero counts — is_clean True, summary 'no results'.

Also covers smoke, contract, boundary, adversarial, and negative tests.
"""

from __future__ import annotations

import pytest

from lmtrust.sandbox import (
    PytestError,
    PytestResult,
    format_errors_for_prompt,
    parse_pytest_output,
    run_pytest_sandbox,
)


# ─── L0 Smoke ──────────────────────────────────────────────────────────────────


class TestSmoke:
    """Basic smoke tests for parse_pytest_output."""

    def test_empty_string_returns_zero_counts(self):
        """L0: parse_pytest_output('') returns a PytestResult with all-zero counts."""
        result = parse_pytest_output("")
        assert isinstance(result, PytestResult)
        assert result.passed_count == 0
        assert result.failed_count == 0
        assert result.error_count == 0
        assert result.errors == []
        assert result.exit_code == 0


# ─── L1 Contract ───────────────────────────────────────────────────────────────


class TestContract:
    """Contract tests verifying documented parsing behavior."""

    def test_passed_only(self):
        """L1: '5 passed in 0.12s' extracts passed_count=5."""
        result = parse_pytest_output("5 passed in 0.12s")
        assert result.passed_count == 5
        assert result.failed_count == 0
        assert result.error_count == 0

    def test_mixed_counts(self):
        """L1: '1 failed, 4 passed, 2 errors in 0.12s' extracts all counts."""
        result = parse_pytest_output("1 failed, 4 passed, 2 errors in 0.12s")
        assert result.passed_count == 4
        assert result.failed_count == 1
        assert result.error_count == 2

    def test_run_pytest_sandbox_with_mock_runner(self):
        """L1: run_pytest_sandbox uses a mock runner; cmd includes pytest and file_path."""
        captured_cmd: list[str] = []

        class FakeCompletedProcess:
            def __init__(self, returncode, stdout, stderr):
                self.returncode = returncode
                self.stdout = stdout
                self.stderr = stderr

        def fake_runner(cmd, capture_output=True, text=True, timeout=60, **kwargs):
            captured_cmd.extend(cmd)
            return FakeCompletedProcess(
                returncode=0,
                stdout="2 passed in 0.05s",
                stderr="",
            )

        result = run_pytest_sandbox("tests/test_foo.py", runner=fake_runner)

        # cmd should include 'pytest' (via -m) and the file path
        assert "pytest" in captured_cmd
        assert "tests/test_foo.py" in captured_cmd
        # Result should reflect the parsed output
        assert result.passed_count == 2
        assert result.exit_code == 0


# ─── L2 Boundary ───────────────────────────────────────────────────────────────


class TestBoundary:
    """Boundary tests at edge of valid input."""

    def test_zero_passed(self):
        """L2: '0 passed in 0.01s' — passed_count=0, not an error."""
        result = parse_pytest_output("0 passed in 0.01s")
        assert result.passed_count == 0
        assert result.failed_count == 0
        assert result.error_count == 0


# ─── L4 Adversarial ────────────────────────────────────────────────────────────


class TestAdversarial:
    """Adversarial tests with malformed/unexpected input."""

    def test_malformed_output_no_summary_line(self):
        """L4: malformed output with no summary line — all counts 0."""
        result = parse_pytest_output("some random log line\nno summary here")
        assert result.passed_count == 0
        assert result.failed_count == 0
        assert result.error_count == 0
        assert result.errors == []

    def test_error_line_with_double_colon(self):
        """L4: ERROR line containing '::' extracts test_name and error_type."""
        output = (
            "ERROR tests/test_foo.py::test_bar - ImportError: No module named 'foo'\n"
            "1 error in 0.10s"
        )
        result = parse_pytest_output(output)
        assert len(result.errors) == 1
        err = result.errors[0]
        assert err.test_name == "test_bar"
        assert err.error_type == "ImportError"
        assert "No module named 'foo'" in err.error_message


# ─── L9 Negative ───────────────────────────────────────────────────────────────


class TestNegative:
    """Negative tests for format_errors_for_prompt edge cases."""

    def test_empty_list_returns_no_errors_message(self):
        """L9: format_errors_for_prompt([]) returns 'No runtime errors found.'"""
        assert format_errors_for_prompt([]) == "No runtime errors found."

    def test_none_silently_treated_as_empty(self):
        """L9: format_errors_for_prompt(None) does NOT crash.

        Blind spot: ``if not errors:`` evaluates ``not None`` as ``True``,
        so ``None`` is silently treated like an empty list and returns
        the "no errors" message instead of raising ``TypeError``.
        This test documents that silent-acceptance blind spot.
        """
        # Does NOT raise — silently returns the empty-list message.
        result = format_errors_for_prompt(None)  # type: ignore[arg-type]
        assert result == "No runtime errors found."


# ─── B5 (HIGH): parse_pytest_output(None) ──────────────────────────────────────


class TestBlindSpotB5:
    """B5 (HIGH): parse_pytest_output(None) crashes on non-string input.

    The function passes ``output`` directly to ``re.search()`` without
    a type guard.  Passing ``None`` causes a ``TypeError`` ("expected
    string or bytes-like object, got 'NoneType'") from the first
    ``_RE_PASSED.search(output)`` call.

    NOTE: The original blind-spot prediction assumed ``AttributeError``
    from ``output.splitlines()``, but the actual code uses ``re.search``
    which raises ``TypeError``.  This test documents the real behavior.
    """

    def test_none_raises_type_error(self):
        with pytest.raises(TypeError):
            parse_pytest_output(None)  # type: ignore[arg-type]


# ─── B6 (MEDIUM): ERROR line without '::' separator ────────────────────────────


class TestBlindSpotB6:
    """B6 (MEDIUM): _RE_ERROR_LINE requires '::' separator.

    ERROR lines that use a space or dash instead of ``::`` (e.g.
    ``ERROR tests/test_foo.py - ImportError: No module``) are NOT
    matched by the regex.  This test documents that blind spot.
    """

    def test_error_line_without_double_colon_not_matched(self):
        output = (
            "ERROR tests/test_foo.py - ImportError: No module named 'foo'\n"
            "1 error in 0.10s"
        )
        result = parse_pytest_output(output)
        # The _RE_ERROR_LINE regex does not match the ERROR line (no '::'),
        # so no structured PytestError with the real test_name / error_type
        # is extracted.  Because error_count==1 from the summary line, a
        # generic placeholder error (test_name='<unknown>') is created
        # instead — the actual error details are lost.
        assert result.errors != []
        placeholder = result.errors[0]
        assert placeholder.test_name == "<unknown>"
        assert placeholder.error_type == "Unknown"
        # Crucially, the real test name and ImportError type are NOT captured.
        for err in result.errors:
            assert err.test_name != "test_foo.py"
            assert err.error_type != "ImportError"


# ─── B7 (LOW): PytestResult all-zero counts ────────────────────────────────────


class TestBlindSpotB7:
    """B7 (LOW): PytestResult with all-zero counts.

    A result with zero passed, failed, and errors is considered
    "clean" (``is_clean`` returns ``True``) and ``summary()``
    returns ``'no results'``.
    """

    def test_all_zero_is_clean(self):
        result = PytestResult(exit_code=0, output="")
        assert result.is_clean is True
        assert result.has_errors is False

    def test_all_zero_summary_is_no_results(self):
        result = PytestResult(exit_code=0, output="")
        assert result.summary() == "no results"