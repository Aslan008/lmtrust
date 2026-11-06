"""test_cli_audit_polish_heal.py — CLI tests for audit, polish, heal, and review commands."""

from __future__ import annotations

import json
from pathlib import Path
from click.testing import CliRunner
import pytest

from lmtrust.cli import cli


def test_cli_help_commands():
    runner = CliRunner()
    
    result = runner.invoke(cli, ["audit", "--help"])
    assert result.exit_code == 0
    assert "Perform deep logic defect" in result.output

    result = runner.invoke(cli, ["polish", "--help"])
    assert result.exit_code == 0
    assert "Code polish, contract hardening" in result.output

    result = runner.invoke(cli, ["heal", "--help"])
    assert result.exit_code == 0
    assert "Closed-loop self-healing" in result.output

    result = runner.invoke(cli, ["review", "--help"])
    assert result.exit_code == 0
    assert "Diff-aware PR and commit review" in result.output


def test_cli_audit_degrades_to_offline_without_api_key(tmp_path):
    """No credentials is not a failure: audit falls back to static heuristics."""
    f = tmp_path / "dummy.py"
    f.write_text("def f(data=[]):\n    return 1 / 0\n", encoding="utf-8")
    runner = CliRunner()

    result = runner.invoke(cli, ["audit", str(f)], env={"OPENAI_API_KEY": ""})
    assert result.exit_code == 0
    assert "OFFLINE heuristic audit" in result.output
    # The heuristics must actually find the two planted defects.
    assert "Division by literal zero" in result.output
    assert "Mutable default argument" in result.output


def test_cli_audit_offline_flag_ignores_provider(tmp_path):
    """--offline forces heuristics even when credentials are present."""
    f = tmp_path / "dummy.py"
    f.write_text("def f():\n    return 1 / 0\n", encoding="utf-8")
    runner = CliRunner()

    result = runner.invoke(
        cli, ["audit", str(f), "--offline"], env={"OPENAI_API_KEY": "sk-not-used"}
    )
    assert result.exit_code == 0
    assert "OFFLINE heuristic audit" in result.output
    assert "Division by literal zero" in result.output


def test_cli_polish_missing_api_key(tmp_path):
    f = tmp_path / "dummy.py"
    f.write_text("def f(): pass", encoding="utf-8")
    runner = CliRunner()

    result = runner.invoke(cli, ["polish", str(f)], env={"OPENAI_API_KEY": ""})
    assert result.exit_code == 1
    assert "OPENAI_API_KEY not set" in result.output


def test_cli_heal_missing_api_key(tmp_path):
    f = tmp_path / "dummy.py"
    f.write_text("def f(): pass", encoding="utf-8")
    runner = CliRunner()

    result = runner.invoke(cli, ["heal", str(f)], env={"OPENAI_API_KEY": ""})
    assert result.exit_code == 1
    assert "OPENAI_API_KEY not set" in result.output
