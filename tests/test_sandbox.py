"""tests/test_sandbox.py — unit tests for lmtrust.sandbox module.

Tests the pytest sandbox runner and output parser with **no real pytest
calls** — all subprocess invocations are mocked.
"""

from __future__ import annotations

import subprocess
from subprocess import CompletedProcess
from unittest.mock import MagicMock

import pytest

from lmtrust.sandbox import (
    PytestError,
    PytestResult,
    format_errors_for_prompt,
    parse_pytest_output,
    run_pytest_sandbox,
)

# ── PytestError dataclass ─────────────────────────────────────────────────────


class TestPytestError:
    """Tests for the ``PytestError`` dataclass."""

    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_creation(self):
        err = PytestError(
            test_name="test_foo",
            error_type="ImportError",
            error_message="No module named 'foo'",
        )
        assert err.test_name == "test_foo"
        assert err.error_type == "ImportError"
        assert err.error_message == "No module named 'foo'"
        assert err.traceback == ""

    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_str_representation(self):
        err = PytestError(
            test_name="test_bar",
            error_type="TypeError",
            error_message="wrong type",
        )
        assert str(err) == "test_bar: TypeError: wrong type"

    @pytest.mark.lmtrust(layer="L2", direction="D1")
    def test_with_traceback(self):
        err = PytestError(
            test_name="test_baz",
            error_type="RuntimeError",
            error_message="boom",
            traceback="Traceback:\n  File x\n  File y",
        )
        assert "Traceback" in err.traceback


# ── PytestResult dataclass ────────────────────────────────────────────────────


class TestPytestResult:
    """Tests for the ``PytestResult`` dataclass."""

    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_clean_result(self):
        result = PytestResult(
            exit_code=0,
            output="5 passed in 0.12s",
            errors=[],
            failed_count=0,
            passed_count=5,
            error_count=0,
        )
        assert result.is_clean is True
        assert result.has_errors is False

    @pytest.mark.lmtrust(layer="L4", direction="D1")
    def test_failed_only_is_clean(self):
        """FAILED without ERROR is clean (blind spots found — OK)."""
        result = PytestResult(
            exit_code=1,
            output="1 failed in 0.12s",
            errors=[],
            failed_count=1,
            passed_count=0,
            error_count=0,
        )
        assert result.is_clean is True
        assert result.has_errors is False

    @pytest.mark.lmtrust(layer="L4", direction="D1")
    def test_errors_not_clean(self):
        """ERROR entries mean the test is broken — not clean."""
        result = PytestResult(
            exit_code=1,
            output="2 errors in 0.12s",
            errors=[
                PytestError("test_a", "ImportError", "no module"),
            ],
            failed_count=0,
            passed_count=0,
            error_count=2,
        )
        assert result.is_clean is False
        assert result.has_errors is True

    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_summary_with_all_counts(self):
        result = PytestResult(
            exit_code=1,
            output="",
            errors=[],
            failed_count=2,
            passed_count=3,
            error_count=1,
        )
        summary = result.summary()
        assert "3 passed" in summary
        assert "2 failed" in summary
        assert "1 errors" in summary

    @pytest.mark.lmtrust(layer="L9", direction="D3")
    def test_summary_no_results(self):
        result = PytestResult(exit_code=0, output="")
        assert result.summary() == "no results"


# ── parse_pytest_output ───────────────────────────────────────────────────────


class TestParsePytestOutput:
    """Tests for ``parse_pytest_output``."""

    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_all_passed(self):
        output = "========================= 5 passed in 0.12s =========================\n"
        result = parse_pytest_output(output)
        assert result.passed_count == 5
        assert result.failed_count == 0
        assert result.error_count == 0
        assert result.errors == []
        assert result.is_clean is True

    @pytest.mark.lmtrust(layer="L4", direction="D1")
    def test_failed_only(self):
        output = (
            "========================= 1 failed in 0.12s =========================\n"
            "FAILED tests/test_foo.py::test_bar - assert 1 == 2\n"
        )
        result = parse_pytest_output(output)
        assert result.failed_count == 1
        assert result.error_count == 0
        assert result.is_clean is True  # FAILED is OK

    @pytest.mark.lmtrust(layer="L4", direction="D1")
    def test_errors_only(self):
        output = (
            "========================= 2 errors in 0.12s =========================\n"
            "ERROR tests/test_foo.py::test_bar - ImportError: No module named 'foo'\n"
            "ERROR tests/test_foo.py::test_baz - fixture 'mock_obj' not found\n"
        )
        result = parse_pytest_output(output)
        assert result.error_count == 2
        assert len(result.errors) == 2
        assert result.is_clean is False

    @pytest.mark.lmtrust(layer="L4", direction="D1")
    def test_mixed_passed_failed_errors(self):
        output = (
            "1 failed, 3 passed, 2 errors in 0.50s\n"
            "ERROR tests/test_foo.py::test_a - ImportError: No module named 'bar'\n"
            "ERROR tests/test_foo.py::test_b - fixture 'x' not found\n"
            "FAILED tests/test_foo.py::test_c - assert 1 == 2\n"
        )
        result = parse_pytest_output(output)
        assert result.passed_count == 3
        assert result.failed_count == 1
        assert result.error_count == 2
        assert len(result.errors) == 2
        assert result.is_clean is False

    @pytest.mark.lmtrust(layer="L2", direction="D1")
    def test_error_type_extraction(self):
        output = (
            "1 errors in 0.12s\n"
            "ERROR tests/test_foo.py::test_bar - ImportError: No module named 'foo'\n"
        )
        result = parse_pytest_output(output)
        assert result.errors[0].error_type == "ImportError"
        assert "No module named 'foo'" in result.errors[0].error_message

    @pytest.mark.lmtrust(layer="L2", direction="D1")
    def test_error_type_attribute_error(self):
        output = (
            "1 errors in 0.12s\n"
            "ERROR tests/test_foo.py::test_bar - AttributeError: 'NoneType' object has no attribute 'x'\n"
        )
        result = parse_pytest_output(output)
        assert result.errors[0].error_type == "AttributeError"

    @pytest.mark.lmtrust(layer="L2", direction="D1")
    def test_error_type_fixture_not_found(self):
        """Non-exception errors (fixture not found) get 'Unknown' type."""
        output = (
            "1 errors in 0.12s\n"
            "ERROR tests/test_foo.py::test_bar - fixture 'mock_obj' not found\n"
        )
        result = parse_pytest_output(output)
        assert result.errors[0].error_type == "Unknown"
        assert "fixture" in result.errors[0].error_message

    @pytest.mark.lmtrust(layer="L9", direction="D3")
    def test_empty_output(self):
        result = parse_pytest_output("")
        assert result.passed_count == 0
        assert result.failed_count == 0
        assert result.error_count == 0
        assert result.errors == []
        assert result.is_clean is True

    @pytest.mark.lmtrust(layer="L9", direction="D3")
    def test_no_summary_line(self):
        """Output with ERROR section headers but no summary line."""
        output = (
            "==================================== ERRORS ====================================\n"
            "ERROR at setup of test_foo.test_bar\n"
            "E   fixture 'mock_obj' not found\n"
        )
        result = parse_pytest_output(output)
        # No summary line → counts are 0, but error section parsed
        assert result.error_count >= 1 or len(result.errors) >= 1

    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_test_name_extraction(self):
        output = (
            "1 errors in 0.12s\n"
            "ERROR tests/test_foo.py::TestClass::test_bar - ImportError: bad\n"
        )
        result = parse_pytest_output(output)
        assert result.errors[0].test_name == "TestClass::test_bar"

    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_multiple_error_types(self):
        output = (
            "3 errors in 0.12s\n"
            "ERROR tests/test_foo.py::test_a - ImportError: No module\n"
            "ERROR tests/test_foo.py::test_b - TypeError: wrong type\n"
            "ERROR tests/test_foo.py::test_c - fixture 'x' not found\n"
        )
        result = parse_pytest_output(output)
        types = [e.error_type for e in result.errors]
        assert "ImportError" in types
        assert "TypeError" in types
        assert "Unknown" in types


# ── run_pytest_sandbox ─────────────────────────────────────────────────────────


class TestRunPytestSandbox:
    """Tests for ``run_pytest_sandbox`` with mocked subprocess."""

    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_clean_run(self):
        """All tests pass → exit_code=0, is_clean=True."""
        mock_runner = MagicMock(return_value=CompletedProcess(
            args=[], returncode=0,
            stdout="5 passed in 0.12s\n",
            stderr="",
        ))
        result = run_pytest_sandbox("test_foo.py", runner=mock_runner)
        assert result.exit_code == 0
        assert result.is_clean is True
        assert result.passed_count == 5

    @pytest.mark.lmtrust(layer="L4", direction="D1")
    def test_failed_run_is_clean(self):
        """FAILED only → is_clean=True (blind spots found)."""
        mock_runner = MagicMock(return_value=CompletedProcess(
            args=[], returncode=1,
            stdout="1 failed in 0.12s\nFAILED test_foo.py::test_bar - assert 1 == 2\n",
            stderr="",
        ))
        result = run_pytest_sandbox("test_foo.py", runner=mock_runner)
        assert result.exit_code == 1
        assert result.is_clean is True
        assert result.failed_count == 1

    @pytest.mark.lmtrust(layer="L4", direction="D1")
    def test_error_run_not_clean(self):
        """ERROR entries → is_clean=False."""
        mock_runner = MagicMock(return_value=CompletedProcess(
            args=[], returncode=1,
            stdout=(
                "2 errors in 0.12s\n"
                "ERROR test_foo.py::test_a - ImportError: No module named 'bar'\n"
                "ERROR test_foo.py::test_b - fixture 'x' not found\n"
            ),
            stderr="",
        ))
        result = run_pytest_sandbox("test_foo.py", runner=mock_runner)
        assert result.exit_code == 1
        assert result.is_clean is False
        assert len(result.errors) == 2

    @pytest.mark.lmtrust(layer="L2", direction="D1")
    def test_stderr_included(self):
        """stderr output is included in the parsed result."""
        mock_runner = MagicMock(return_value=CompletedProcess(
            args=[], returncode=2,
            stdout="",
            stderr="1 errors in 0.12s\nERROR test_foo.py::test_a - ImportError: bad\n",
        ))
        result = run_pytest_sandbox("test_foo.py", runner=mock_runner)
        assert result.is_clean is False
        assert len(result.errors) == 1

    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_extra_args_passed(self):
        """Extra args are appended to the pytest command."""
        mock_runner = MagicMock(return_value=CompletedProcess(
            args=[], returncode=0,
            stdout="1 passed in 0.12s\n",
            stderr="",
        ))
        run_pytest_sandbox(
            "test_foo.py",
            runner=mock_runner,
            extra_args=["-x", "--tb=long"],
        )
        cmd = mock_runner.call_args[0][0]
        assert "-x" in cmd
        assert "--tb=long" in cmd

    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_uses_sys_executable(self):
        """The command uses ``sys.executable -m pytest``."""
        import sys
        mock_runner = MagicMock(return_value=CompletedProcess(
            args=[], returncode=0,
            stdout="1 passed in 0.12s\n",
            stderr="",
        ))
        run_pytest_sandbox("test_foo.py", runner=mock_runner)
        cmd = mock_runner.call_args[0][0]
        assert cmd[0] == sys.executable
        assert "pytest" in " ".join(cmd)

    @pytest.mark.lmtrust(layer="L9", direction="D3")
    def test_none_stdout(self):
        """Runner returning None for stdout doesn't crash."""
        mock_runner = MagicMock(return_value=CompletedProcess(
            args=[], returncode=1,
            stdout=None,
            stderr=None,
        ))
        result = run_pytest_sandbox("test_foo.py", runner=mock_runner)
        assert result.is_clean is True  # No errors parsed

    @pytest.mark.lmtrust(layer="L4", direction="D4")
    def test_timeout_handled(self):
        """Runner raising TimeoutExpired returns a clean PytestResult with error_type=TimeoutExpired."""
        mock_runner = MagicMock(
            side_effect=subprocess.TimeoutExpired(
                cmd=["pytest"], timeout=5, output="partial stdout", stderr="err"
            )
        )
        result = run_pytest_sandbox("test_slow.py", runner=mock_runner, timeout=5)
        assert result.exit_code == 124
        assert result.has_errors is True
        assert result.error_count == 1
        assert result.errors[0].error_type == "TimeoutExpired"
        assert "timed out after 5 seconds" in result.errors[0].error_message
        assert "partial stdout" in result.output


# ── format_errors_for_prompt ──────────────────────────────────────────────────


class TestFormatErrorsForPrompt:
    """Tests for ``format_errors_for_prompt``."""

    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_empty_list(self):
        result = format_errors_for_prompt([])
        assert "No runtime errors" in result

    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_single_error(self):
        errors = [
            PytestError("test_foo", "ImportError", "No module named 'bar'"),
        ]
        result = format_errors_for_prompt(errors)
        assert "1 runtime error" in result
        assert "test_foo" in result
        assert "ImportError" in result
        assert "No module named 'bar'" in result

    @pytest.mark.lmtrust(layer="L2", direction="D1")
    def test_multiple_errors(self):
        errors = [
            PytestError("test_a", "ImportError", "no module"),
            PytestError("test_b", "TypeError", "wrong type"),
        ]
        result = format_errors_for_prompt(errors)
        assert "2 runtime error" in result
        assert "test_a" in result
        assert "test_b" in result

    @pytest.mark.lmtrust(layer="L2", direction="D1")
    def test_max_errors_truncation(self):
        errors = [
            PytestError(f"test_{i}", "ImportError", f"error {i}")
            for i in range(15)
        ]
        result = format_errors_for_prompt(errors, max_errors=5)
        assert "10 more error" in result
        # Only first 5 errors included
        assert "test_0" in result
        assert "test_4" in result
        assert "test_5" not in result

    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_traceback_included(self):
        err = PytestError(
            "test_foo", "RuntimeError", "boom",
            traceback="Traceback:\n  File a\n  File b\n  File c",
        )
        result = format_errors_for_prompt([err])
        assert "Traceback" in result
        assert "File" in result


def test_parse_pytest_output_ignores_numbers_in_tracebacks_and_strips_crlf():
    raw = (
        "AssertionError: expected 99 passed items\r\n"
        "ERROR tests/a.py::test_x - ImportError: foo\r\n"
        "=== 1 failed, 1 error in 0.10s ===\r\n"
    )
    res = parse_pytest_output(raw)
    assert res.passed_count == 0
    assert res.failed_count == 1
    assert res.error_count == 1
    assert res.errors[0].error_message == "ImportError: foo"


def test_parse_pytest_output_handles_minute_duration_summary():
    raw = "AssertionError: expected 99 passed\n=== 1 failed in 1m 05s ===\n"
    res = parse_pytest_output(raw)
    assert res.passed_count == 0
    assert res.failed_count == 1