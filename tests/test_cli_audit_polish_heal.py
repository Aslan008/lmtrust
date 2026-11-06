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


def test_cli_audit_missing_api_key(tmp_path):
    f = tmp_path / "dummy.py"
    f.write_text("def f(): pass", encoding="utf-8")
    runner = CliRunner()

    result = runner.invoke(cli, ["audit", str(f)], env={"OPENAI_API_KEY": ""})
    assert result.exit_code == 1
    assert "OPENAI_API_KEY not set" in result.output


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
