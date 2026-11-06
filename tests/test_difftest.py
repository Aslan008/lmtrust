"""tests/test_difftest.py — Unit tests for differential testing benchmark logic."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT / "benchmarks"))

from difftest import (  # noqa: E402
    ArmResult,
    BugDiffResult,
    Classification,
    classify_runs,
    compute_mcnemar,
    format_report,
    has_collection_or_import_error,
)


def test_has_collection_or_import_error():
    assert has_collection_or_import_error("ImportError: cannot import name 'foo'")
    assert has_collection_or_import_error("ERROR collecting tests/test_foo.py")
    assert has_collection_or_import_error("SyntaxError: invalid syntax")
    assert not has_collection_or_import_error("FAILED test_foo.py::test_bar - AssertionError")


def test_classify_runs_detected():
    buggy = subprocess.CompletedProcess(args=[], returncode=1, stdout="1 failed", stderr="")
    fixed = subprocess.CompletedProcess(args=[], returncode=0, stdout="1 passed", stderr="")
    cls, _reason = classify_runs(buggy, fixed)
    assert cls == Classification.DETECTED


def test_classify_runs_vacuous():
    buggy = subprocess.CompletedProcess(args=[], returncode=0, stdout="1 passed", stderr="")
    fixed = subprocess.CompletedProcess(args=[], returncode=0, stdout="1 passed", stderr="")
    cls, _reason = classify_runs(buggy, fixed)
    assert cls == Classification.VACUOUS


def test_classify_runs_broken():
    buggy = subprocess.CompletedProcess(args=[], returncode=1, stdout="1 failed", stderr="")
    fixed = subprocess.CompletedProcess(args=[], returncode=1, stdout="1 failed", stderr="")
    cls, _reason = classify_runs(buggy, fixed)
    assert cls == Classification.BROKEN


def test_classify_runs_inconclusive_import():
    buggy = subprocess.CompletedProcess(args=[], returncode=1, stdout="ImportError: module missing", stderr="")
    fixed = subprocess.CompletedProcess(args=[], returncode=0, stdout="1 passed", stderr="")
    cls, _reason = classify_runs(buggy, fixed)
    assert cls == Classification.INCONCLUSIVE


def test_compute_mcnemar():
    r1 = BugDiffResult(
        project="P",
        bug_id="1",
        target_file="foo.py",
        result_a=ArmResult("A", "P", "1", Classification.DETECTED, 1, 0),
        result_b=ArmResult("B", "P", "1", Classification.VACUOUS, 0, 0),
    )
    r2 = BugDiffResult(
        project="P",
        bug_id="2",
        target_file="bar.py",
        result_a=ArmResult("A", "P", "2", Classification.DETECTED, 1, 0),
        result_b=ArmResult("B", "P", "2", Classification.DETECTED, 1, 0),
    )
    res = compute_mcnemar([r1, r2])
    assert res["only_a"] == 1
    assert res["only_b"] == 0
    assert res["both"] == 1
    assert res["neither"] == 0
    assert 0.0 <= res["p_value"] <= 1.0


def test_format_report():
    r = BugDiffResult(
        project="PySnooper",
        bug_id="1",
        target_file="tracer.py",
        result_a=ArmResult("A", "PySnooper", "1", Classification.DETECTED, 1, 0),
        result_b=ArmResult("B", "PySnooper", "1", Classification.VACUOUS, 0, 0),
    )
    report = format_report(
        model_name="gemini-3.8-flash-low",
        base_url="agy CLI",
        date_str="2026-11-07",
        pilot_status="DETECTED",
        results=[r],
        inconclusives=[{"project": "httpie", "bug_id": "1", "reason": "Python 3.11 incompatibility"}],
    )
    assert "КОНТРОЛЬ СТЕНДА (шаг 0)" in report
    assert "PySnooper-3: DETECTED" in report
    assert "ПЛЕЧО A — lmtrust generate" in report
    assert "ПЛЕЧО B — наивная генерация" in report
    assert "СРАВНЕНИЕ (парно, McNemar)" in report
    assert "p-value" in report
