"""tests/dogfood/test_dogfood_cli_deep.py — Deep CLI tests for LMTrust commands.

Covers:
- scaffold (with and without --layers, --language)
- coverage (markdown, json, html formats)
- report (with scaffold, coverage matrix, verify results, file output)
- analyze (with diff mode, base-ref, json-mode, errors)
- map (combining analyze and coverage)
- generate (with derived imports, output files)
- run (full pipeline, verify enabled/disabled, diff mode, runtime healing)
- batch (multi-file parallel execution, merged output, error handling)
- verify (threshold passing/failing, WSL/non-WSL degradation)
"""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from click.testing import CliRunner

from lmtrust.analyze import AnalysisResult, Assumption, CallableProvider, Invariant
from lmtrust.cli import _derive_module_import, cli
from lmtrust.verify import VerifyResult

# ── Helpers ───────────────────────────────────────────────────────────────────

_CODE_SNIPPET = """\
import pytest

class TestBlindSpots:
    @pytest.mark.lmtrust(layer="L0", direction="D1")
    def test_example(self):
        assert True
"""

_ANALYSIS_DATA = {
    "assumptions": [
        {
            "function": "compute",
            "description": "x > 0",
            "violation": "x = -1",
            "suggested_layer": "L4",
            "suggested_direction": "D1",
            "severity": "HIGH",
        }
    ],
    "invariants": [
        {
            "description": "result is finite",
            "property": "bounded",
            "suggested_layer": "L3",
            "suggested_direction": "D10",
        }
    ],
}


def _dummy_provider():
    def _call(system_prompt: str, user_prompt: str) -> str:
        if "blind spot test generator" in system_prompt.lower():
            return _CODE_SNIPPET
        return json.dumps(_ANALYSIS_DATA)

    return CallableProvider(_call)


# ── Module Import Derivation ───────────────────────────────────────────────────


class TestDeriveModuleImport:
    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_derive_with_src(self):
        res = _derive_module_import("src/lmtrust/coverage.py")
        assert res == "from lmtrust.coverage import *"

    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_derive_without_src(self):
        res = _derive_module_import("utils.py")
        assert res == "import utils"


# ── Scaffold Command ──────────────────────────────────────────────────────────


class TestCliScaffold:
    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_scaffold_auto_detected_layers(self, tmp_path):
        runner = CliRunner()
        src = tmp_path / "math_utils.py"
        src.write_text("def add(a, b): return a + b\n", encoding="utf-8")

        result = runner.invoke(cli, ["scaffold", str(src), "--output", str(tmp_path)])
        assert result.exit_code == 0
        assert "Source:" in result.output
        assert "Layers:" in result.output
        assert (tmp_path / "test_math_utils.py").exists()

    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_scaffold_explicit_layers(self, tmp_path):
        runner = CliRunner()
        src = tmp_path / "calc.py"
        src.write_text("def mul(a, b): return a * b\n", encoding="utf-8")

        result = runner.invoke(
            cli,
            ["scaffold", str(src), "--output", str(tmp_path), "--layers", "L0,L1,L4"],
        )
        assert result.exit_code == 0
        assert "L0, L1, L4" in result.output


# ── Coverage Command ──────────────────────────────────────────────────────────


class TestCliCoverage:
    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_coverage_markdown(self, tmp_path):
        runner = CliRunner()
        test_file = tmp_path / "test_sample.py"
        test_file.write_text(
            "@pytest.mark.lmtrust(layer='L0', direction='D1')\ndef test_x(): pass\n",
            encoding="utf-8",
        )
        result = runner.invoke(cli, ["coverage", str(test_file)])
        assert result.exit_code == 0
        assert "Coverage:" in result.output
        assert "L0" in result.output

    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_coverage_json(self, tmp_path):
        runner = CliRunner()
        test_file = tmp_path / "test_sample.py"
        test_file.write_text(
            "@pytest.mark.lmtrust(layer='L0', direction='D1')\ndef test_x(): pass\n",
            encoding="utf-8",
        )
        result = runner.invoke(cli, ["coverage", str(test_file), "--format", "json"])
        assert result.exit_code == 0
        data = json.loads(result.output)
        assert "covered_count" in data
        assert "items" in data


# ── Report Command ────────────────────────────────────────────────────────────


class TestCliReport:
    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_report_basic(self, tmp_path):
        runner = CliRunner()
        src = tmp_path / "mod.py"
        src.write_text("def run(): pass\n", encoding="utf-8")
        out_file = tmp_path / "report.md"

        result = runner.invoke(cli, ["report", str(src), "--output", str(out_file)])
        assert result.exit_code == 0
        assert out_file.exists()
        content = out_file.read_text(encoding="utf-8")
        assert "# LMTrust Report for `mod`" in content

    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_report_with_coverage_and_verify(self, tmp_path, monkeypatch):
        runner = CliRunner()
        src = tmp_path / "mod.py"
        src.write_text("def run(): pass\n", encoding="utf-8")
        test_file = tmp_path / "test_mod.py"
        test_file.write_text("def test_ok(): pass\n", encoding="utf-8")

        import lmtrust.verify as verify_mod

        monkeypatch.setattr(
            verify_mod,
            "run_mutmut",
            lambda *a, **kw: VerifyResult(killed=10, survived=2, total=12),
        )

        result = runner.invoke(
            cli,
            [
                "report",
                str(src),
                "--test-file",
                str(test_file),
                "--verify-module",
                str(src),
            ],
        )
        assert result.exit_code == 0
        assert "Coverage" in result.output
        assert "mutmut kill score" in result.output


# ── Analyze & Map Commands ────────────────────────────────────────────────────


class TestCliAnalyzeAndMap:
    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_analyze_no_api_key(self, tmp_path, monkeypatch):
        runner = CliRunner()
        src = tmp_path / "mod.py"
        src.write_text("def f(): pass\n", encoding="utf-8")
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)

        result = runner.invoke(cli, ["analyze", str(src)])
        assert result.exit_code == 1
        assert "OPENAI_API_KEY not set" in result.output

    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_analyze_with_mocked_provider(self, tmp_path, monkeypatch):
        runner = CliRunner()
        src = tmp_path / "mod.py"
        src.write_text("def compute(x): return x * 2\n", encoding="utf-8")
        monkeypatch.setenv("OPENAI_API_KEY", "test-key")

        import lmtrust.cli as cli_mod

        monkeypatch.setattr(cli_mod, "OpenAIProvider", lambda **kw: _dummy_provider())

        out_path = tmp_path / "analysis.json"
        result = runner.invoke(
            cli,
            ["analyze", str(src), "--format", "json", "--output", str(out_path)],
        )
        assert result.exit_code == 0
        assert out_path.exists()
        data = json.loads(out_path.read_text(encoding="utf-8"))
        assert len(data["assumptions"]) == 1

    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_map_cmd_with_mocked_provider(self, tmp_path, monkeypatch):
        runner = CliRunner()
        src = tmp_path / "mod.py"
        src.write_text("def compute(x): return x * 2\n", encoding="utf-8")
        test_file = tmp_path / "test_mod.py"
        test_file.write_text("def test_dummy(): pass\n", encoding="utf-8")
        monkeypatch.setenv("OPENAI_API_KEY", "test-key")

        import lmtrust.cli as cli_mod

        monkeypatch.setattr(cli_mod, "OpenAIProvider", lambda **kw: _dummy_provider())

        result = runner.invoke(
            cli,
            ["map", str(src), "--test-file", str(test_file)],
        )
        assert result.exit_code == 0
        assert "Blind Spot Report" in result.output

    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_analyze_diff_mode_changed_functions(self, tmp_path, monkeypatch):
        runner = CliRunner()
        src = tmp_path / "mod.py"
        src.write_text("def compute(x): return x * 2\n", encoding="utf-8")
        monkeypatch.setenv("OPENAI_API_KEY", "test-key")

        import lmtrust.cli as cli_mod
        import lmtrust.diff as diff_mod

        monkeypatch.setattr(cli_mod, "OpenAIProvider", lambda **kw: _dummy_provider())
        monkeypatch.setattr(diff_mod, "get_changed_functions", lambda *a, **kw: ["compute"])

        result = runner.invoke(cli, ["analyze", str(src), "--diff"])
        assert result.exit_code == 0
        assert "Diff mode: 1 changed function" in result.output

    @pytest.mark.lmtrust(layer="L2", direction="D7")
    def test_analyze_diff_mode_no_changes(self, tmp_path, monkeypatch):
        runner = CliRunner()
        src = tmp_path / "mod.py"
        src.write_text("def compute(x): return x * 2\n", encoding="utf-8")
        monkeypatch.setenv("OPENAI_API_KEY", "test-key")

        import lmtrust.cli as cli_mod
        import lmtrust.diff as diff_mod

        monkeypatch.setattr(cli_mod, "OpenAIProvider", lambda **kw: _dummy_provider())
        monkeypatch.setattr(diff_mod, "get_changed_functions", lambda *a, **kw: [])

        result = runner.invoke(cli, ["analyze", str(src), "--diff"])
        assert result.exit_code == 0
        assert "No changed functions" in result.output


# ── Run & Generate Commands ───────────────────────────────────────────────────


class TestCliRunAndGenerate:
    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_generate_cmd(self, tmp_path, monkeypatch):
        runner = CliRunner()
        src = tmp_path / "mod.py"
        src.write_text("def compute(x): return x * 2\n", encoding="utf-8")
        monkeypatch.setenv("OPENAI_API_KEY", "test-key")

        import lmtrust.cli as cli_mod

        monkeypatch.setattr(cli_mod, "OpenAIProvider", lambda **kw: _dummy_provider())

        out_dir = tmp_path / "gen_tests"
        result = runner.invoke(
            cli,
            ["generate", str(src), "--output", str(out_dir)],
        )
        assert result.exit_code == 0
        assert (out_dir / "test_blind_spots_mod.py").exists()

    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_run_cmd_end_to_end(self, tmp_path, monkeypatch):
        runner = CliRunner()
        src = tmp_path / "mod.py"
        src.write_text("def compute(x): return x * 2\n", encoding="utf-8")
        monkeypatch.setenv("OPENAI_API_KEY", "test-key")

        import lmtrust.cli as cli_mod

        monkeypatch.setattr(cli_mod, "OpenAIProvider", lambda **kw: _dummy_provider())

        out_dir = tmp_path / "tests_out"
        rep_path = tmp_path / "final_report.md"

        result = runner.invoke(
            cli,
            [
                "run",
                str(src),
                "--output",
                str(out_dir),
                "--report",
                str(rep_path),
            ],
        )
        assert result.exit_code == 0
        assert "Step 1: Analyzing" in result.output
        assert "Step 2: Mapping" in result.output
        assert "Step 3: Generating" in result.output
        assert "Pipeline complete" in result.output
        assert rep_path.exists()


# ── Batch Command ─────────────────────────────────────────────────────────────


class TestCliBatch:
    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_batch_execution(self, tmp_path, monkeypatch):
        runner = CliRunner()
        src1 = tmp_path / "mod1.py"
        src1.write_text("def f1(): pass\n", encoding="utf-8")
        src2 = tmp_path / "mod2.py"
        src2.write_text("def f2(): pass\n", encoding="utf-8")
        monkeypatch.setenv("OPENAI_API_KEY", "test-key")

        import lmtrust.cli as cli_mod

        monkeypatch.setattr(cli_mod, "OpenAIProvider", lambda **kw: _dummy_provider())

        out_dir = tmp_path / "batch_tests"
        result = runner.invoke(
            cli,
            [
                "batch",
                str(src1),
                str(src2),
                "--output",
                str(out_dir),
                "--max-workers",
                "2",
            ],
        )
        assert result.exit_code == 0
        assert "Batch complete" in result.output
        assert (out_dir / "test_blind_spots_mod1.py").exists()
        assert (out_dir / "test_blind_spots_mod2.py").exists()

    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_batch_merged(self, tmp_path, monkeypatch):
        runner = CliRunner()
        src1 = tmp_path / "mod1.py"
        src1.write_text("def f1(): pass\n", encoding="utf-8")
        src2 = tmp_path / "mod2.py"
        src2.write_text("def f2(): pass\n", encoding="utf-8")
        monkeypatch.setenv("OPENAI_API_KEY", "test-key")

        import lmtrust.cli as cli_mod

        monkeypatch.setattr(cli_mod, "OpenAIProvider", lambda **kw: _dummy_provider())

        out_dir = tmp_path / "batch_tests_merged"
        result = runner.invoke(
            cli,
            [
                "batch",
                str(src1),
                str(src2),
                "--output",
                str(out_dir),
                "--merge",
                "--merge-filename",
                "merged_tests.py",
            ],
        )
        assert result.exit_code == 0
        assert (out_dir / "merged_tests.py").exists()


# ── Verify Command ────────────────────────────────────────────────────────────


class TestCliVerify:
    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_verify_passing_threshold(self, tmp_path, monkeypatch):
        runner = CliRunner()
        src = tmp_path / "mod.py"
        src.write_text("def x(): pass\n", encoding="utf-8")

        import lmtrust.verify as verify_mod

        monkeypatch.setattr(
            verify_mod,
            "run_mutmut",
            lambda *a, **kw: VerifyResult(killed=8, survived=2, total=10),
        )

        result = runner.invoke(
            cli, ["verify", str(src), "--kill-threshold", "0.5"]
        )
        assert result.exit_code == 0
        assert "Kill score: 80.0%" in result.output

    @pytest.mark.lmtrust(layer="L1", direction="D4")
    def test_verify_failing_threshold(self, tmp_path, monkeypatch):
        runner = CliRunner()
        src = tmp_path / "mod.py"
        src.write_text("def x(): pass\n", encoding="utf-8")

        import lmtrust.verify as verify_mod

        monkeypatch.setattr(
            verify_mod,
            "run_mutmut",
            lambda *a, **kw: VerifyResult(killed=2, survived=8, total=10),
        )

        result = runner.invoke(
            cli, ["verify", str(src), "--kill-threshold", "0.5"]
        )
        assert result.exit_code == 1
        assert "Kill score below threshold" in result.output

    @pytest.mark.lmtrust(layer="L4", direction="D4")
    def test_verify_file_not_found(self, tmp_path, monkeypatch):
        runner = CliRunner()
        src = tmp_path / "mod.py"
        src.write_text("def x(): pass\n", encoding="utf-8")

        import lmtrust.verify as verify_mod

        def mock_raise(*a, **kw):
            raise FileNotFoundError("mutmut is not installed")

        monkeypatch.setattr(verify_mod, "run_mutmut", mock_raise)

        result = runner.invoke(cli, ["verify", str(src)])
        assert result.exit_code == 1
        assert "Error: mutmut is not installed" in result.output


# ── Deep Flags & Multi-Language ───────────────────────────────────────────────


class TestCliDeepOptions:
    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_scaffold_csharp_language(self, tmp_path):
        runner = CliRunner()
        src = tmp_path / "Calculator.cs"
        src.write_text(
            "public class Calculator {\n"
            "    public int Add(int a, int b) => a + b;\n"
            "}\n",
            encoding="utf-8",
        )
        result = runner.invoke(cli, ["scaffold", str(src), "--output", str(tmp_path), "--language", "csharp"])
        assert result.exit_code == 0
        assert "Calculator" in result.output

    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_coverage_html_format(self, tmp_path):
        runner = CliRunner()
        test_file = tmp_path / "test_dummy.py"
        test_file.write_text(
            "@pytest.mark.lmtrust(layer='L0', direction='D1')\ndef test_d(): pass\n",
            encoding="utf-8",
        )
        result = runner.invoke(cli, ["coverage", str(test_file), "--format", "html"])
        assert result.exit_code == 0
        assert "Coverage:" in result.output or "L0" in result.output

    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_run_with_verify_and_runtime_heal(self, tmp_path, monkeypatch):
        runner = CliRunner()
        src = tmp_path / "calc.py"
        src.write_text("def add(a, b): return a + b\n", encoding="utf-8")
        monkeypatch.setenv("OPENAI_API_KEY", "test-key")

        import lmtrust.cli as cli_mod
        import lmtrust.verify as verify_mod

        monkeypatch.setattr(cli_mod, "OpenAIProvider", lambda **kw: _dummy_provider())
        monkeypatch.setattr(
            verify_mod,
            "run_mutmut",
            lambda *a, **kw: VerifyResult(killed=5, survived=1, total=6),
        )

        out_dir = tmp_path / "run_out"
        result = runner.invoke(
            cli,
            [
                "run",
                str(src),
                "--output",
                str(out_dir),
                "--verify",
                "--runtime-heal",
                "--heal-retries",
                "2",
                "--json-mode",
            ],
        )
        assert result.exit_code == 0
        assert "Step 4: Running mutmut verification" in result.output
        assert "Pipeline complete" in result.output

    @pytest.mark.lmtrust(layer="L4", direction="D4")
    def test_batch_with_errors_reported(self, tmp_path, monkeypatch):
        runner = CliRunner()
        src1 = tmp_path / "good.py"
        src1.write_text("def good(): pass\n", encoding="utf-8")
        src2 = tmp_path / "bad.py"
        src2.write_text("def bad(): pass\n", encoding="utf-8")
        monkeypatch.setenv("OPENAI_API_KEY", "test-key")

        from lmtrust.generate import BatchResult, GeneratedTests

        def mock_generate_batch(*a, **kw):
            return BatchResult(
                results={"good.py": GeneratedTests(code="def test_g(): pass", test_count=1, blind_spots_covered=1)},
                errors={"bad.py": "Syntax error in LLM output"},
            )

        import lmtrust.cli as cli_mod
        monkeypatch.setattr(cli_mod, "OpenAIProvider", lambda **kw: _dummy_provider())
        monkeypatch.setattr("lmtrust.generate.generate_batch", mock_generate_batch)

        result = runner.invoke(cli, ["batch", str(src1), str(src2), "--output", str(tmp_path / "batch_err")])
        assert result.exit_code == 0
        assert "Failed files (1):" in result.output
        assert "bad.py: Syntax error in LLM output" in result.output


class TestProveCommand:
    """Dogfood tests for Mode E: Formal Prove via CDCL SMT solver."""

    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_prove_no_spec_files(self, tmp_path, monkeypatch):
        # The test asserts the "empty directory" path, not the presence of the
        # solver: stub availability so it stays deterministic on every machine.
        import lmtrust.cli as cli_mod
        monkeypatch.setattr(cli_mod, "is_smt_available", lambda: True)

        runner = CliRunner()
        empty_dir = tmp_path / "empty_specs"
        empty_dir.mkdir()
        result = runner.invoke(cli, ["prove", str(empty_dir)])
        assert result.exit_code == 0
        assert "No spec files" in result.output

    @pytest.mark.lmtrust(layer="L1", direction="D10")
    def test_prove_live_spec_verification(self):
        from lmtrust.smt_solver import is_smt_available
        if not is_smt_available():
            pytest.skip("CDCL SMT solver is not available on this machine")

        runner = CliRunner()
        spec_path = Path("examples/spec_combat_math.py")
        if not spec_path.exists():
            pytest.skip("examples/spec_combat_math.py not found")

        result = runner.invoke(
            cli,
            ["prove", str(spec_path), "--threads", "4", "--bits", "32", "--trust-specs"],
        )
        assert result.exit_code == 0
        assert "PROVEN (UNSAT): prove_bitshift_multiplication" in result.output
        assert "Formal Verification Success" in result.output

    @pytest.mark.lmtrust(layer="L4b", direction="D4")
    def test_prove_unavailable_solver_exits_with_error(self, monkeypatch):
        import lmtrust.cli as cli_mod
        monkeypatch.setattr(cli_mod, "is_smt_available", lambda: False)

        runner = CliRunner()
        result = runner.invoke(cli, ["prove", "."])
        assert result.exit_code == 1
        assert "CDCL SMT solver not found" in result.output

