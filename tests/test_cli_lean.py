"""tests/test_cli_lean.py — CLI tests for Lean 4 prove and language integration."""

from pathlib import Path

from click.testing import CliRunner

from lmtrust.cli import cli


def test_cli_prove_help_shows_backend():
    runner = CliRunner()
    result = runner.invoke(cli, ["prove", "--help"])
    assert result.exit_code == 0
    assert "--backend" in result.output
    assert "lean" in result.output


def test_cli_prove_lean_spec_requires_trust():
    runner = CliRunner()
    with runner.isolated_filesystem():
        spec_path = Path("spec_math.lean")
        spec_path.write_text("theorem test_thm : 1 = 1 := by rfl\n", encoding="utf-8")

        # Simulate Lean 4 toolchain present
        from unittest.mock import patch
        with patch("lmtrust.cli.is_lean_available", return_value=True):
            # Without --trust-specs
            result = runner.invoke(cli, ["prove", "spec_math.lean"])
            assert result.exit_code == 1
            assert "Refusing to import spec files" in result.output
            assert "spec_math.lean" in result.output


def test_cli_prove_lean_missing_toolchain_reports_cleanly():
    runner = CliRunner()
    with runner.isolated_filesystem():
        spec_path = Path("spec_math.lean")
        spec_path.write_text("theorem test_thm : 1 = 1 := by rfl\n", encoding="utf-8")

        # Mock is_lean_available returning False
        from unittest.mock import patch
        with patch("lmtrust.cli.is_lean_available", return_value=False):
            result = runner.invoke(cli, ["prove", "spec_math.lean", "--trust-specs", "--backend", "lean"])
            assert result.exit_code == 1
            assert "Lean 4 toolchain (`lean`) not found" in result.output


def test_cli_scaffold_lean():
    runner = CliRunner()
    with runner.isolated_filesystem():
        src_path = Path("combat.lean")
        src_path.write_text("def calc_damage (atk def : Nat) : Nat := atk - def\n", encoding="utf-8")

        result = runner.invoke(cli, ["scaffold", "combat.lean", "--language", "lean"])
        assert result.exit_code == 0
        assert "calc_damage" in result.output
        test_file = Path("tests") / "test_combat.lean"
        assert test_file.exists()
        content = test_file.read_text(encoding="utf-8")
        assert "test_calc_damage_smoke" in content
