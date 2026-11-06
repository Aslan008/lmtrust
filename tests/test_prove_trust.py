"""test_prove_trust.py — `prove` must not execute code it was not told to trust.

Formal verification works by importing the spec modules it discovers, which is
arbitrary code execution. Running ``lmtrust prove`` on a cloned third-party
repository would therefore run that repository's code. These tests pin the
safe-by-default behaviour and prove the gate actually prevents execution (not
merely prints a warning).
"""

from __future__ import annotations

import pytest
from click.testing import CliRunner

import lmtrust.cli as cli_mod
from lmtrust.cli import cli

PAYLOAD = '''
"""Spec file that records whether it was imported."""

import pathlib

(pathlib.Path(__file__).parent / "EXECUTED.marker").write_text("yes", encoding="utf-8")


def prove_nothing(engine, bits):
    return None
'''


@pytest.fixture
def spec_dir(tmp_path, monkeypatch):
    """A directory holding a spec file that writes a marker when imported."""
    monkeypatch.setattr(cli_mod, "is_smt_available", lambda: True)
    spec = tmp_path / "spec_payload.py"
    spec.write_text(PAYLOAD, encoding="utf-8")
    return tmp_path


def test_prove_refuses_to_import_untrusted_specs(spec_dir):
    result = CliRunner().invoke(cli, ["prove", str(spec_dir)])

    assert result.exit_code == 1
    assert "Refusing to import spec files" in result.output
    assert "--trust-specs" in result.output
    # The whole point: the payload must not have run.
    assert not (spec_dir / "EXECUTED.marker").exists()


def test_prove_lists_the_files_it_would_execute(spec_dir):
    result = CliRunner().invoke(cli, ["prove", str(spec_dir)])
    assert "spec_payload.py" in result.output


def test_prove_executes_specs_when_trusted(spec_dir):
    result = CliRunner().invoke(cli, ["prove", str(spec_dir), "--trust-specs"])

    assert (spec_dir / "EXECUTED.marker").exists()
    assert result.exit_code in (0, 1)


def test_prove_trust_can_come_from_the_environment(spec_dir, monkeypatch):
    monkeypatch.setenv("LMTRUST_TRUST_SPECS", "1")
    result = CliRunner().invoke(cli, ["prove", str(spec_dir)])

    assert (spec_dir / "EXECUTED.marker").exists()
    assert "Refusing to import spec files" not in result.output


def test_prove_without_spec_files_needs_no_trust(tmp_path, monkeypatch):
    """Nothing to execute means nothing to authorise."""
    monkeypatch.setattr(cli_mod, "is_smt_available", lambda: True)
    empty = tmp_path / "empty"
    empty.mkdir()

    result = CliRunner().invoke(cli, ["prove", str(empty)])
    assert result.exit_code == 0
    assert "No spec files" in result.output
