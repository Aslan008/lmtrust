"""test_cli.py — Unit tests for the LMTrust CLI (click).

Tests cover all CLI commands with focus on the `run` end-to-end command.
LLM calls are mocked via CallableProvider; mutmut is mocked via subprocess.
"""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

from click.testing import CliRunner

from lmtrust.analyze import CallableProvider
from lmtrust.cli import cli

# ── Helpers ────────────────────────────────────────────────────────────────────

_VALID_PYTHON = '''\
import pytest


class TestBlindSpots:

    @pytest.mark.lmtrust(layer="L4", direction="D1")
    def test_division_by_zero(self):
        result = 10 / 0
'''

_LLM_JSON = json.dumps({
    "assumptions": [
        {
            "function": "calculate_damage",
            "description": "divisor != 0",
            "violation": "pass divisor=0",
            "suggested_layer": "L4",
            "suggested_direction": "D1",
            "severity": "HIGH",
        },
    ],
    "invariants": [
        {
            "description": "result >= 0",
            "property": "non-negative",
            "suggested_layer": "L3",
            "suggested_direction": "D10",
        },
    ],
})

_LLM_CODE = _VALID_PYTHON


def _make_provider(json_response: str = _LLM_JSON, code_response: str = _LLM_CODE):
    """Create a CallableProvider that returns JSON for analyze, code for generate."""
    call_count = [0]

    def _complete(system_prompt: str, user_prompt: str) -> str:
        call_count[0] += 1
        # Generate system prompt starts with "You are a blind spot test generator"
        if "blind spot test generator" in system_prompt.lower():
            return code_response
        return json_response

    return CallableProvider(_complete), call_count


def _write_source(tmp_path: Path) -> Path:
    """Write a small Python source file for testing."""
    src = tmp_path / "sample.py"
    src.write_text(
        "def calculate_damage(base, crit_multiplier=1.5):\n"
        "    return base * crit_multiplier\n",
        encoding="utf-8",
    )
    return src


# ── CLI Help / Structure ──────────────────────────────────────────────────────


class TestCliStructure:
    """Verify all commands are registered."""

    def test_help_lists_all_commands(self):
        runner = CliRunner()
        result = runner.invoke(cli, ["--help"])
        assert result.exit_code == 0
        for cmd in ["scaffold", "verify", "coverage", "report",
                     "analyze", "map", "generate", "run"]:
            assert cmd in result.output

    def test_run_help(self):
        runner = CliRunner()
        result = runner.invoke(cli, ["run", "--help"])
        assert result.exit_code == 0
        assert "FILE_PATH" in result.output
        assert "--verify" in result.output
        assert "--report" in result.output

    def test_version(self):
        runner = CliRunner()
        result = runner.invoke(cli, ["--version"])
        assert result.exit_code == 0


# ── run command ───────────────────────────────────────────────────────────────


class TestRunCommand:
    """Tests for the end-to-end `run` command."""

    def test_run_without_api_key_uses_agent_llm_mode(self, tmp_path):
        src = _write_source(tmp_path)
        runner = CliRunner()
        with patch.dict("os.environ", {}, clear=True):
            result = runner.invoke(cli, ["run", str(src)])
        assert result.exit_code == 0
        assert "Agent-LLM Mode" in result.output
        assert "[SYSTEM PROMPT]" in result.output
        assert "[USER PROMPT]" in result.output

    def test_run_with_base_url_no_key(self, tmp_path):
        """--base-url should allow running without OPENAI_API_KEY."""
        src = _write_source(tmp_path)
        out_dir = tmp_path / "generated"
        runner = CliRunner()

        provider, _ = _make_provider()
        with patch("lmtrust.cli.OpenAIProvider", return_value=provider):
            with patch.dict("os.environ", {}, clear=True):
                result = runner.invoke(
                    cli, ["run", str(src), "--base-url", "http://localhost:11434",
                          "-o", str(out_dir)]
                )
        assert result.exit_code == 0
        assert "Step 1" in result.output
        assert "Step 5" in result.output

    def test_run_full_pipeline(self, tmp_path):
        src = _write_source(tmp_path)
        out_dir = tmp_path / "generated"
        runner = CliRunner()

        provider, _ = _make_provider()
        with patch("lmtrust.cli.OpenAIProvider", return_value=provider):
            with patch.dict("os.environ", {"OPENAI_API_KEY": "test-key"}):
                result = runner.invoke(
                    cli, ["run", str(src), "-o", str(out_dir)]
                )
        assert result.exit_code == 0
        assert "Step 1: Analyzing" in result.output
        assert "Step 2: Mapping" in result.output
        assert "Step 3: Generating" in result.output
        assert "Step 4: Verify" in result.output
        assert "Step 5: Generating report" in result.output
        assert "Pipeline complete" in result.output

    def test_run_writes_generated_test_file(self, tmp_path):
        src = _write_source(tmp_path)
        out_dir = tmp_path / "generated"
        runner = CliRunner()

        provider, _ = _make_provider()
        with patch("lmtrust.cli.OpenAIProvider", return_value=provider):
            with patch.dict("os.environ", {"OPENAI_API_KEY": "test-key"}):
                result = runner.invoke(
                    cli, ["run", str(src), "-o", str(out_dir)]
                )
        assert result.exit_code == 0
        gen_file = out_dir / "test_blind_spots_sample.py"
        assert gen_file.exists()
        assert "def test_" in gen_file.read_text(encoding="utf-8")

    def test_run_with_test_file_coverage(self, tmp_path):
        src = _write_source(tmp_path)
        out_dir = tmp_path / "generated"
        test_file = tmp_path / "test_existing.py"
        test_file.write_text(
            "import pytest\n\n"
            "class TestSmoke:\n"
            "    @pytest.mark.lmtrust(layer='L0', direction='D1')\n"
            "    def test_smoke(self):\n"
            "        assert True\n",
            encoding="utf-8",
        )
        runner = CliRunner()

        provider, _ = _make_provider()
        with patch("lmtrust.cli.OpenAIProvider", return_value=provider):
            with patch.dict("os.environ", {"OPENAI_API_KEY": "test-key"}):
                result = runner.invoke(
                    cli, ["run", str(src), "-t", str(test_file),
                          "-o", str(out_dir)]
                )
        assert result.exit_code == 0
        assert "Coverage:" in result.output

    def test_run_with_report_output(self, tmp_path):
        src = _write_source(tmp_path)
        out_dir = tmp_path / "generated"
        report_file = tmp_path / "report.md"
        runner = CliRunner()

        provider, _ = _make_provider()
        with patch("lmtrust.cli.OpenAIProvider", return_value=provider):
            with patch.dict("os.environ", {"OPENAI_API_KEY": "test-key"}):
                result = runner.invoke(
                    cli, ["run", str(src), "-o", str(out_dir),
                          "-r", str(report_file)]
                )
        assert result.exit_code == 0
        assert report_file.exists()
        content = report_file.read_text(encoding="utf-8")
        assert "LMTrust Report" in content

    def test_run_with_json_report(self, tmp_path):
        src = _write_source(tmp_path)
        out_dir = tmp_path / "generated"
        report_file = tmp_path / "report.json"
        runner = CliRunner()

        provider, _ = _make_provider()
        with patch("lmtrust.cli.OpenAIProvider", return_value=provider):
            with patch.dict("os.environ", {"OPENAI_API_KEY": "test-key"}):
                result = runner.invoke(
                    cli, ["run", str(src), "-o", str(out_dir),
                          "-r", str(report_file), "--format", "json"]
                )
        assert result.exit_code == 0
        assert report_file.exists()
        data = json.loads(report_file.read_text(encoding="utf-8"))
        assert "module" in data

    def test_run_with_verify_flag(self, tmp_path):
        src = _write_source(tmp_path)
        out_dir = tmp_path / "generated"
        runner = CliRunner()

        provider, _ = _make_provider()
        mock_verify = MagicMock()
        mock_verify.kill_score = 0.75
        mock_verify.killed = 3
        mock_verify.total = 4
        mock_verify.survived = 1
        mock_verify.survived_ids = ["mut_1"]
        mock_verify.rating_label = "excellent"

        with patch("lmtrust.cli.OpenAIProvider", return_value=provider):
            with patch("lmtrust.cli.run_mutmut", return_value=mock_verify):
                with patch("lmtrust.cli.format_result", return_value="Kill score: 75%"):
                    with patch.dict("os.environ", {"OPENAI_API_KEY": "test-key"}):
                        result = runner.invoke(
                            cli, ["run", str(src), "-o", str(out_dir), "--verify"]
                        )
        assert result.exit_code == 0
        assert "Step 4: Running mutmut" in result.output

    def test_run_verify_mutmut_not_installed(self, tmp_path):
        src = _write_source(tmp_path)
        out_dir = tmp_path / "generated"
        runner = CliRunner()

        provider, _ = _make_provider()
        with patch("lmtrust.cli.OpenAIProvider", return_value=provider):
            with patch("lmtrust.cli.run_mutmut",
                       side_effect=FileNotFoundError("mutmut not found")):
                with patch.dict("os.environ", {"OPENAI_API_KEY": "test-key"}):
                    result = runner.invoke(
                        cli, ["run", str(src), "-o", str(out_dir), "--verify"]
                    )
        assert result.exit_code == 0
        assert "Skipped" in result.output

    def test_run_no_verify_shows_skipped_message(self, tmp_path):
        src = _write_source(tmp_path)
        out_dir = tmp_path / "generated"
        runner = CliRunner()

        provider, _ = _make_provider()
        with patch("lmtrust.cli.OpenAIProvider", return_value=provider):
            with patch.dict("os.environ", {"OPENAI_API_KEY": "test-key"}):
                result = runner.invoke(
                    cli, ["run", str(src), "-o", str(out_dir)]
                )
        assert result.exit_code == 0
        assert "skipped" in result.output.lower()

    def test_run_analyze_error_exits_1(self, tmp_path):
        src = _write_source(tmp_path)
        runner = CliRunner()

        with patch("lmtrust.cli.OpenAIProvider",
                   side_effect=Exception("LLM unavailable")):
            with patch.dict("os.environ", {"OPENAI_API_KEY": "test-key"}):
                result = runner.invoke(cli, ["run", str(src)])
        assert result.exit_code == 1

    def test_run_generate_error_exits_1(self, tmp_path):
        src = _write_source(tmp_path)
        out_dir = tmp_path / "generated"
        runner = CliRunner()

        # Provider returns valid JSON for analyze but empty for generate
        def _complete(system, user):
            if "blind spot test generator" in system.lower():
                return ""  # empty → GenerateError
            return _LLM_JSON

        provider = CallableProvider(_complete)
        with patch("lmtrust.cli.OpenAIProvider", return_value=provider):
            with patch.dict("os.environ", {"OPENAI_API_KEY": "test-key"}):
                result = runner.invoke(
                    cli, ["run", str(src), "-o", str(out_dir)]
                )
        assert result.exit_code == 1

    def test_run_prints_report_to_stdout_when_no_path(self, tmp_path):
        src = _write_source(tmp_path)
        out_dir = tmp_path / "generated"
        runner = CliRunner()

        provider, _ = _make_provider()
        with patch("lmtrust.cli.OpenAIProvider", return_value=provider):
            with patch.dict("os.environ", {"OPENAI_API_KEY": "test-key"}):
                result = runner.invoke(
                    cli, ["run", str(src), "-o", str(out_dir)]
                )
        assert result.exit_code == 0
        assert "LMTrust Report" in result.output

    def test_run_nonexistent_file_exits_2(self, tmp_path):
        runner = CliRunner()
        result = runner.invoke(cli, ["run", str(tmp_path / "nope.py")])
        assert result.exit_code == 2  # click's file-not-found exit code


# ── Other commands (smoke) ────────────────────────────────────────────────────


class TestOtherCommands:
    """Smoke tests for other CLI commands."""

    def test_coverage_help(self):
        runner = CliRunner()
        result = runner.invoke(cli, ["coverage", "--help"])
        assert result.exit_code == 0

    def test_scaffold_help(self):
        runner = CliRunner()
        result = runner.invoke(cli, ["scaffold", "--help"])
        assert result.exit_code == 0

    def test_verify_help(self):
        runner = CliRunner()
        result = runner.invoke(cli, ["verify", "--help"])
        assert result.exit_code == 0

    def test_report_help(self):
        runner = CliRunner()
        result = runner.invoke(cli, ["report", "--help"])
        assert result.exit_code == 0

    def test_analyze_help(self):
        runner = CliRunner()
        result = runner.invoke(cli, ["analyze", "--help"])
        assert result.exit_code == 0

    def test_map_help(self):
        runner = CliRunner()
        result = runner.invoke(cli, ["map", "--help"])
        assert result.exit_code == 0

    def test_generate_help(self):
        runner = CliRunner()
        result = runner.invoke(cli, ["generate", "--help"])
        assert result.exit_code == 0

    def test_coverage_on_real_file(self, tmp_path):
        """Run coverage on a test file with markers."""
        test_file = tmp_path / "test_demo.py"
        test_file.write_text(
            "import pytest\n\n"
            "class TestSmoke:\n"
            "    @pytest.mark.lmtrust(layer='L0', direction='D1')\n"
            "    def test_smoke(self):\n"
            "        assert True\n",
            encoding="utf-8",
        )
        runner = CliRunner()
        result = runner.invoke(cli, ["coverage", str(test_file)])
        assert result.exit_code == 0
        assert "L0" in result.output
        assert "D1" in result.output