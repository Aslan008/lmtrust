"""tests/test_verify.py — dogfood tests for verify.py.

Unit tests mock subprocess (via injectable runner). Integration test
with real mutmut is marked @pytest.mark.slow.
"""

from unittest.mock import MagicMock

import pytest

from lmtrust.verify import (
    VerifyResult,
    _is_windows,
    _to_wsl_path,
    _wsl_available,
    format_result,
    parse_mutmut_results,
    run_mutmut,
)

# ── VerifyResult dataclass ───────────────────────────────────────────────────


class TestVerifyResult:
    def test_kill_score_calculation(self):
        result = VerifyResult(killed=8, survived=2, timeout=0, skipped=0)
        assert result.total == 10
        assert result.kill_score == 0.8

    def test_rating_excellent(self):
        result = VerifyResult(killed=9, survived=1)
        assert result.rating == "excellent"

    def test_rating_acceptable(self):
        result = VerifyResult(killed=6, survived=4)
        assert result.rating == "acceptable"

    def test_rating_weak(self):
        result = VerifyResult(killed=3, survived=7)
        assert result.rating == "weak"

    def test_zero_mutations(self):
        result = VerifyResult()
        assert result.kill_score == 0.0
        assert result.total == 0

    def test_to_dict(self):
        result = VerifyResult(killed=8, survived=2)
        d = result.to_dict()
        assert d["killed"] == 8
        assert d["survived"] == 2
        assert d["kill_score"] == 0.8
        assert d["kill_pct"] == 80.0


# ── parse_mutmut_results ─────────────────────────────────────────────────────


class TestParseMutmutResults:
    def test_standard_format(self):
        output = """
Killed 13 mutations
Survived 2 mutations
Timeout 0 mutations
"""
        result = parse_mutmut_results(output)
        assert result.killed == 13
        assert result.survived == 2
        assert result.timeout == 0
        assert result.total == 15
        assert result.kill_score == 13 / 15

    def test_with_skipped(self):
        output = """
Killed 10 mutations
Survived 3 mutations
Timeout 1 mutations
Skipped 2 mutations
"""
        result = parse_mutmut_results(output)
        assert result.killed == 10
        assert result.survived == 3
        assert result.timeout == 1
        assert result.skipped == 2
        assert result.total == 16

    def test_empty_output(self):
        result = parse_mutmut_results("")
        assert result.killed == 0
        assert result.survived == 0
        assert result.kill_score == 0.0

    def test_case_insensitive(self):
        output = """
killed: 5
survived: 3
"""
        result = parse_mutmut_results(output)
        assert result.killed == 5
        assert result.survived == 3

    def test_survived_ids_extracted(self):
        output = """
Killed 10 mutations
Survived 2 mutations

    42: src/mymodule.py:123
    43: src/mymodule.py:456
"""
        result = parse_mutmut_results(output)
        assert result.survived == 2
        assert "42" in result.survived_ids
        assert "43" in result.survived_ids


# ── run_mutmut (mocked) ──────────────────────────────────────────────────────


class TestRunMutmut:
    """Unit tests with mocked subprocess runner."""

    def _make_mock_runner(self, run_stdout="", results_stdout=""):
        """Create a mock runner that returns preset output."""
        runner = MagicMock()

        # First call: mutmut run
        run_call = MagicMock()
        run_call.returncode = 0
        run_call.stdout = run_stdout
        run_call.stderr = ""

        # Second call: mutmut results
        results_call = MagicMock()
        results_call.returncode = 0
        results_call.stdout = results_stdout
        results_call.stderr = ""

        runner.side_effect = [run_call, results_call]
        return runner

    def test_successful_run(self):
        results_output = """
Killed 8 mutations
Survived 2 mutations
Timeout 0 mutations
"""
        runner = self._make_mock_runner(results_stdout=results_output)
        result = run_mutmut("mymodule.py", runner=runner, use_wsl=False)

        assert result.killed == 8
        assert result.survived == 2
        assert result.kill_score == 0.8
        assert result.rating == "excellent"

    def test_all_killed(self):
        results_output = """
Killed 10 mutations
Survived 0 mutations
Timeout 0 mutations
"""
        runner = self._make_mock_runner(results_stdout=results_output)
        result = run_mutmut("mymodule.py", runner=runner, use_wsl=False)

        assert result.killed == 10
        assert result.survived == 0
        assert result.kill_score == 1.0

    def test_mutmut_not_installed(self):
        runner = MagicMock()
        bad_call = MagicMock()
        bad_call.returncode = 1
        bad_call.stdout = ""
        bad_call.stderr = "no command 'run'"
        runner.side_effect = [bad_call]
        with pytest.raises(FileNotFoundError, match="mutmut is not installed"):
            run_mutmut("mymodule.py", runner=runner, use_wsl=False)

    def test_runner_called_with_correct_args(self):
        runner = self._make_mock_runner(
            results_stdout="Killed 5 mutations\nSurvived 0 mutations"
        )
        # No test path: that is what selects the mutmut backend. Naming tests routes
        # to the built-in engine, which can honour them (see the routing test).
        run_mutmut("src/mymodule.py", runner=runner, use_wsl=False)


        # First call should be mutmut run with --paths-to-mutate
        first_call = runner.call_args_list[0]
        cmd = first_call.args[0]
        assert "mutmut" in cmd
        assert "run" in cmd
        assert "--paths-to-mutate=src/mymodule.py" in cmd


# ── format_result ────────────────────────────────────────────────────────────


class TestFormatResult:
    def test_format_contains_score(self):
        result = VerifyResult(killed=8, survived=2)
        text = format_result(result)
        assert "80.0%" in text
        assert "8/10" in text

    def test_format_contains_rating(self):
        result = VerifyResult(killed=8, survived=2)
        text = format_result(result)
        assert "excellent" in text.lower() or "Отлично" in text


# ── Integration test (real mutmut) ───────────────────────────────────────────


@pytest.mark.slow
class TestVerifyIntegration:
    """Integration tests requiring real mutmut installation.

    Run with: pytest -m slow
    """

    def test_mutmut_on_templates(self):
        """Run mutmut on a template file and verify we get a real kill score."""
        if _is_windows() and not _wsl_available():
            # mutmut refuses to start natively. Waiting for the built-in engine to
            # time out on a whole-suite baseline would cost two minutes per run
            # for a test that exists only to check the mutmut integration.
            pytest.skip("mutmut needs WSL on Windows; the built-in engine is covered by test_mutation.py")
        try:
            result = run_mutmut("templates/l4_adversarial.py")
        except FileNotFoundError:
            pytest.skip("mutmut not installed")
        except RuntimeError as exc:
            # No WSL and no usable measurement here. The built-in engine has its
            # own tests; this one exists to check the mutmut integration.
            pytest.skip(f"mutation measurement unavailable here: {exc}")

        # mutmut on native Windows requires WSL — skip if unsupported
        if "WSL" in result.raw_output or result.total == 0:
            pytest.skip("mutmut does not support native Windows (requires WSL)")

        # Templates have real assertions, so kill score should be > 0
        assert result.total > 0
        assert result.kill_score > 0.0
# ── WSL helper tests ───────────────────────────────────────────────────────────


class TestWSLHelpers:
    """Tests for WSL detection and path conversion helpers."""

    def test_is_windows_returns_bool(self):
        """_is_windows() returns a boolean."""
        result = _is_windows()
        assert isinstance(result, bool)

    def test_wsl_available_with_mock_true(self):
        """_wsl_available returns True when wsl --status succeeds."""
        from unittest.mock import MagicMock
        runner = MagicMock()
        proc = MagicMock()
        proc.returncode = 0
        runner.return_value = proc
        assert _wsl_available(runner=runner) is True

    def test_wsl_available_with_mock_false(self):
        """_wsl_available returns False when wsl --status fails."""
        from unittest.mock import MagicMock
        runner = MagicMock()
        proc = MagicMock()
        proc.returncode = 1
        runner.return_value = proc
        assert _wsl_available(runner=runner) is False

    def test_wsl_available_file_not_found(self):
        """_wsl_available returns False when wsl is not in PATH."""
        def raising_runner(cmd, **kw):
            raise FileNotFoundError("wsl not found")
        assert _wsl_available(runner=raising_runner) is False

    def test_to_wsl_path_with_mock(self):
        """_to_wsl_path converts a Windows path via wslpath."""
        from unittest.mock import MagicMock
        runner = MagicMock()
        proc = MagicMock()
        proc.returncode = 0
        proc.stdout = "/mnt/c/Users/project\n"
        runner.return_value = proc
        result = _to_wsl_path("C:\\Users\\project", runner=runner)
        assert result == "/mnt/c/Users/project"

    def test_to_wsl_path_fallback_manual_conversion(self):
        """_to_wsl_path falls back to manual conversion when wslpath fails."""
        from unittest.mock import MagicMock
        runner = MagicMock()
        proc = MagicMock()
        proc.returncode = 1
        proc.stdout = ""
        runner.return_value = proc
        result = _to_wsl_path("C:\\Users\\project", runner=runner)
        assert result == "/mnt/c/Users/project"

    def test_to_wsl_path_fallback_no_drive_letter(self):
        """_to_wsl_path returns original path if no drive letter."""
        from unittest.mock import MagicMock
        runner = MagicMock()
        proc = MagicMock()
        proc.returncode = 1
        proc.stdout = ""
        runner.return_value = proc
        result = _to_wsl_path("relative/path", runner=runner)
        assert result == "relative/path"


class TestRunMutmutWSL:
    """Tests for WSL routing in run_mutmut."""

    def _make_mock_runner(self, run_stdout="", results_stdout="", returncode=0):
        """Create a mock runner with preset output for mutmut commands."""
        runner = MagicMock()
        run_call = MagicMock()
        run_call.returncode = returncode
        run_call.stdout = run_stdout
        run_call.stderr = ""
        results_call = MagicMock()
        results_call.returncode = returncode
        results_call.stdout = results_stdout
        results_call.stderr = ""
        runner.side_effect = [run_call, results_call]
        return runner

    def test_use_wsl_false_uses_direct_python(self):
        """When use_wsl=False, commands use sys.executable (no wsl prefix)."""
        runner = self._make_mock_runner(
            results_stdout="Killed 5 mutations\nSurvived 0 mutations"
        )
        run_mutmut("mymodule.py", runner=runner, use_wsl=False)
        first_cmd = runner.call_args_list[0].args[0]
        assert "wsl" not in first_cmd
        assert "python" in first_cmd[0].lower() or "python" in first_cmd[2].lower()

    def test_use_wsl_true_uses_wsl_prefix(self):
        """When use_wsl=True, commands start with 'wsl python3'."""
        runner = self._make_mock_runner(
            results_stdout="Killed 5 mutations\nSurvived 0 mutations"
        )
        # Mock _to_wsl_path to avoid actual WSL calls
        import unittest.mock as mock
        with mock.patch("lmtrust.verify._to_wsl_path", side_effect=lambda p, **kw: f"/mnt/c/{p}"):
            run_mutmut("mymodule.py", runner=runner, use_wsl=True)
        first_cmd = runner.call_args_list[0].args[0]
        assert first_cmd[0] == "wsl"
        assert first_cmd[1] == "python3"
        assert "mutmut" in first_cmd

    def test_use_wsl_true_mutmut_not_installed_in_wsl(self):
        """When WSL is used but mutmut not installed in WSL, FileNotFoundError."""
        runner = MagicMock()
        bad_call = MagicMock()
        bad_call.returncode = 1
        bad_call.stdout = ""
        bad_call.stderr = "No module named mutmut"
        runner.side_effect = [bad_call]
        import unittest.mock as mock
        with mock.patch("lmtrust.verify._to_wsl_path", side_effect=lambda p, **kw: f"/mnt/c/{p}"):
            with pytest.raises(FileNotFoundError, match="not installed inside WSL"):
                run_mutmut("mymodule.py", runner=runner, use_wsl=True)

    def test_windows_no_wsl_refuses_to_invent_a_score(self):
        """On Windows with no WSL the built-in engine runs; if it cannot measure,
        it raises instead of returning an empty result that reads as 0.0%."""
        import unittest.mock as mock
        with mock.patch("lmtrust.verify._is_windows", return_value=True), \
             mock.patch("lmtrust.verify._wsl_available", return_value=False):
            with pytest.raises(RuntimeError, match="mutation testing unavailable"):
                run_mutmut("mymodule.py", use_wsl=None)

    def test_non_windows_uses_direct_commands(self):
        """On non-Windows, commands use sys.executable directly."""
        runner = self._make_mock_runner(
            results_stdout="Killed 8 mutations\nSurvived 2 mutations"
        )
        import unittest.mock as mock
        with mock.patch("lmtrust.verify._is_windows", return_value=False):
            result = run_mutmut("mymodule.py", runner=runner, use_wsl=None)
        assert result.killed == 8
        first_cmd = runner.call_args_list[0].args[0]
        assert "wsl" not in first_cmd