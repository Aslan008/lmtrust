"""test_meta_consistency.py — package identity and portability guards.

Regression tests for defects that had already shipped:

- the SARIF output advertised version ``0.4.0`` and a different GitHub org than
  ``pyproject.toml``;
- ``smt_solver`` hardcoded a developer's ``~/Desktop/P = PN`` folder, so the
  formal-verification feature only worked on the author's machine.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

import pytest

import lmtrust
from lmtrust import smt_solver
from lmtrust._meta import PROJECT_NAME, PROJECT_URL, __version__
from lmtrust.analyze import AuditResult, DiagnosticFinding, DiagnosticKind
from lmtrust.audit import format_combined_sarif

REPO_ROOT = Path(__file__).resolve().parents[1]


def _sample_result() -> AuditResult:
    return AuditResult(
        source_file="sample.py",
        findings=[
            DiagnosticFinding(
                kind=DiagnosticKind.LOGIC_BUG,
                title="Division by literal zero",
                function="f",
                line=2,
                description="d",
                poc_scenario="p",
                suggested_layer="L4",
                suggested_direction="D1",
                severity="HIGH",
            )
        ],
    )


# ── Single source of truth ──────────────────────────────────────────────────


def test_version_matches_pyproject():
    tomllib = pytest.importorskip("tomllib")
    data = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert data["project"]["version"] == __version__


def test_package_reexports_version():
    assert lmtrust.__version__ == __version__


def test_pyproject_urls_match_meta():
    tomllib = pytest.importorskip("tomllib")
    data = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert PROJECT_URL in data["project"]["urls"]["Homepage"]


# ── SARIF metadata ──────────────────────────────────────────────────────────


def test_audit_result_sarif_uses_canonical_metadata():
    driver = _sample_result().to_sarif()["runs"][0]["tool"]["driver"]
    assert driver["name"] == PROJECT_NAME
    assert driver["informationUri"] == PROJECT_URL
    assert driver["version"] == __version__


def test_combined_sarif_uses_canonical_metadata():
    driver = format_combined_sarif([_sample_result()])["runs"][0]["tool"]["driver"]
    assert driver["informationUri"] == PROJECT_URL
    assert driver["version"] == __version__


def test_no_stale_hardcoded_package_version_in_source():
    """Guards against a literal package version sneaking back into a reporter.

    ``"version": "2.1.0"`` is the SARIF *schema* version and is legitimate; any
    other literal is a package version that should come from ``_meta``.
    """
    allowed = {"2.1.0"}
    for module in ("analyze.py", "audit.py", "report.py"):
        source = (REPO_ROOT / "src" / "lmtrust" / module).read_text(encoding="utf-8")
        literals = set(re.findall(r'"version"\s*:\s*"([^"]+)"', source))
        assert literals <= allowed, f"{module} hardcodes versions: {literals - allowed}"


def test_sarif_does_not_reference_the_wrong_github_org():
    for module in ("analyze.py", "audit.py"):
        source = (REPO_ROOT / "src" / "lmtrust" / module).read_text(encoding="utf-8")
        assert "github.com/mshat" not in source, module


# ── Solver portability ──────────────────────────────────────────────────────


def test_smt_solver_has_no_machine_specific_path():
    source = Path(smt_solver.__file__).read_text(encoding="utf-8")
    assert "Desktop" not in source
    assert "mshat" not in source


def test_smt_paths_empty_without_env_var(monkeypatch):
    monkeypatch.delenv("LMTRUST_SMT_PATH", raising=False)
    assert smt_solver._get_smt_paths() == []


def test_smt_paths_reads_env_var(monkeypatch, tmp_path):
    monkeypatch.setenv("LMTRUST_SMT_PATH", str(tmp_path))
    assert smt_solver._get_smt_paths() == [tmp_path]


def test_smt_paths_accepts_several_directories(monkeypatch, tmp_path):
    first = tmp_path / "a"
    second = tmp_path / "b"
    first.mkdir()
    second.mkdir()
    monkeypatch.setenv("LMTRUST_SMT_PATH", f"{first}{os.pathsep}{second}")
    assert smt_solver._get_smt_paths() == [first, second]


def test_smt_paths_ignores_nonexistent_entries(monkeypatch, tmp_path):
    missing = tmp_path / "does-not-exist"
    monkeypatch.setenv("LMTRUST_SMT_PATH", str(missing))
    assert smt_solver._get_smt_paths() == []


def test_solver_absence_degrades_to_unknown_not_a_fake_proof(monkeypatch):
    """Without the solver the engine must say UNKNOWN, never claim a proof."""
    monkeypatch.setattr(smt_solver, "get_smt_module", lambda: None)
    engine = smt_solver.SMTVerificationEngine()
    result = engine.check_satisfiability(lambda ctx, smt: [])
    assert result.status == "UNKNOWN"
    assert result.is_unsat is False
    assert "not available" in result.error
