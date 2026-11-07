"""test_measure_error_paths.py — what `measure` reports when the measurement fails.

`measure` is the command people trust to tell them whether their tests are any
good. Every branch here decides whether a broken measurement is stated plainly
or silently rendered as a number. A missing `coverage` package must not read as
"0% covered", and a timeout must not read as "your tests catch nothing".
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

import lmtrust.measure as measure_module
from lmtrust.measure import (
    CoverageResult,
    GateViolation,
    MutationResult,
    QualityReport,
    _find_entry,
    _lookup_coverage,
    format_quality_report,
    measure_coverage,
    measure_many,
    measure_mutations,
    measure_project_coverage,
    measure_quality,
    run_gate,
)


class _Completed:
    def __init__(self, returncode: int = 0, stdout: str = "", stderr: str = "") -> None:
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


def _patch_run(monkeypatch, *, behaviour):
    """Replace measure._run with *behaviour(cmd, cwd, env, timeout)*."""
    monkeypatch.setattr(measure_module, "_run", behaviour)


def _writer(payload, *, stderr="", returncode=0):
    """A fake _run that writes a coverage JSON when asked to export."""

    def behaviour(cmd, cwd, env, timeout):
        if "json" in cmd and "-o" in cmd:
            target = Path(cmd[cmd.index("-o") + 1])
            target.write_text(json.dumps(payload), encoding="utf-8")
        return _Completed(returncode, "", stderr)

    return behaviour


def coverage_payload(*paths: Path, percent: float = 80.0) -> dict:
    """A coverage JSON report keyed by the absolute paths it should match."""
    return {
        "files": {
            str(path.resolve()): {
                "summary": {
                    "percent_covered": percent,
                    "percent_covered_branches": 50.0,
                    "covered_lines": 8,
                    "num_statements": 10,
                },
                "missing_lines": [7, 9],
            }
            for path in paths
        }
    }


@pytest.fixture
def module_file(tmp_path):
    path = tmp_path / "calc.py"
    path.write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    return path


# ── measure_coverage: every failure is named, never scored ─────────────────


def test_missing_source_is_reported(tmp_path):
    result = measure_coverage(tmp_path / "nope.py", ["tests"])
    assert result.ok is False
    assert "not found" in result.error


def test_test_run_timeout(module_file, monkeypatch):
    def boom(cmd, cwd, env, timeout):
        raise subprocess.TimeoutExpired("coverage", timeout)

    _patch_run(monkeypatch, behaviour=boom)
    result = measure_coverage(module_file, ["tests"], timeout=7)
    assert result.ok is False
    assert "exceeded 7s" in result.error


def test_test_run_oserror(module_file, monkeypatch):
    def boom(cmd, cwd, env, timeout):
        raise OSError("cannot spawn")

    _patch_run(monkeypatch, behaviour=boom)
    result = measure_coverage(module_file, ["tests"])
    assert result.ok is False
    assert "cannot spawn" in result.error


def test_missing_coverage_package_is_named(module_file, monkeypatch):
    _patch_run(
        monkeypatch,
        behaviour=lambda cmd, cwd, env, timeout: _Completed(
            1, "", "ModuleNotFoundError: No module named coverage"
        ),
    )
    result = measure_coverage(module_file, ["tests"])
    assert result.ok is False
    assert "coverage is not installed" in result.error


def test_missing_pytest_is_named(module_file, monkeypatch):
    _patch_run(
        monkeypatch,
        behaviour=lambda cmd, cwd, env, timeout: _Completed(
            1, "", "Error: No module named pytest"
        ),
    )
    result = measure_coverage(module_file, ["tests"])
    assert result.ok is False
    assert "pytest is not installed" in result.error


def test_export_timeout_is_reported(module_file, monkeypatch):
    calls = {"n": 0}

    def behaviour(cmd, cwd, env, timeout):
        calls["n"] += 1
        if calls["n"] == 1:
            return _Completed(0, "", "")
        raise subprocess.TimeoutExpired("coverage", timeout)

    _patch_run(monkeypatch, behaviour=behaviour)
    result = measure_coverage(module_file, ["tests"])
    assert result.ok is False
    assert result.error


def test_no_report_produced(module_file, monkeypatch):
    _patch_run(
        monkeypatch,
        behaviour=lambda cmd, cwd, env, timeout: _Completed(0, "", "no data was collected"),
    )
    result = measure_coverage(module_file, ["tests"])
    assert result.ok is False
    assert "no data was collected" in result.error


def test_file_never_imported_is_stated(module_file, monkeypatch):
    _patch_run(monkeypatch, behaviour=_writer({"files": {}}))
    result = measure_coverage(module_file, ["tests"])
    assert result.ok is False
    assert "never imported" in result.error


def test_successful_measurement_reads_the_summary(module_file, monkeypatch):
    _patch_run(monkeypatch, behaviour=_writer(coverage_payload(module_file)))
    result = measure_coverage(module_file, ["tests"])
    assert result.ok is True
    assert result.percent_covered == 80.0
    assert result.percent_covered_branches == 50.0
    assert result.missing_lines == [7, 9]


# ── _find_entry ────────────────────────────────────────────────────────────


def test_find_entry_matches_an_absolute_path(tmp_path):
    target = tmp_path / "calc.py"
    target.write_text("x = 1\n", encoding="utf-8")
    entry = {"summary": {}}
    assert _find_entry({str(target.resolve()): entry}, target) is entry


def test_find_entry_falls_back_to_the_file_name(tmp_path):
    target = tmp_path / "calc.py"
    target.write_text("x = 1\n", encoding="utf-8")
    entry = {"summary": {}}
    assert _find_entry({"other/calc.py": entry}, target) is entry


def test_find_entry_returns_none_when_absent(tmp_path):
    target = tmp_path / "calc.py"
    target.write_text("x = 1\n", encoding="utf-8")
    assert _find_entry({"other/thing.py": {}}, target) is None


# ── measure_project_coverage failure modes all return {} ───────────────────


def test_project_coverage_missing_root(tmp_path):
    assert measure_project_coverage(tmp_path / "nope", ["tests"]) == {}


def test_project_coverage_timeout(tmp_path, monkeypatch):
    def boom(cmd, cwd, env, timeout):
        raise subprocess.TimeoutExpired("coverage", timeout)

    _patch_run(monkeypatch, behaviour=boom)
    assert measure_project_coverage(tmp_path, ["tests"]) == {}


def test_project_coverage_without_the_package(tmp_path, monkeypatch):
    _patch_run(
        monkeypatch,
        behaviour=lambda cmd, cwd, env, timeout: _Completed(
            1, "", "No module named coverage"
        ),
    )
    assert measure_project_coverage(tmp_path, ["tests"]) == {}


def test_project_coverage_when_the_run_did_not_produce_data(tmp_path, monkeypatch):
    _patch_run(
        monkeypatch,
        behaviour=lambda cmd, cwd, env, timeout: _Completed(7, "", ""),
    )
    assert measure_project_coverage(tmp_path, ["tests"]) == {}


def test_project_coverage_export_failure(tmp_path, monkeypatch):
    calls = {"n": 0}

    def behaviour(cmd, cwd, env, timeout):
        calls["n"] += 1
        if calls["n"] == 1:
            return _Completed(0, "", "")
        raise OSError("export failed")

    _patch_run(monkeypatch, behaviour=behaviour)
    assert measure_project_coverage(tmp_path, ["tests"]) == {}


def test_project_coverage_without_a_report(tmp_path, monkeypatch):
    _patch_run(
        monkeypatch, behaviour=lambda cmd, cwd, env, timeout: _Completed(0, "", "")
    )
    assert measure_project_coverage(tmp_path, ["tests"]) == {}


def test_project_coverage_reads_every_file(tmp_path, monkeypatch):
    first = tmp_path / "a.py"
    first.write_text("x = 1\n", encoding="utf-8")
    second = tmp_path / "b.py"
    second.write_text("y = 2\n", encoding="utf-8")
    _patch_run(monkeypatch, behaviour=_writer(coverage_payload(first, second)))
    results = measure_project_coverage(tmp_path, ["tests"])
    assert len(results) == 2
    assert all(r.percent_covered == 80.0 for r in results.values())


# ── summaries ──────────────────────────────────────────────────────────────


def test_mutation_summary_says_unavailable_rather_than_zero():
    result = MutationResult(ok=False, error="mutmut is not installed")
    assert "unavailable" in result.summary()
    assert "mutmut is not installed" in result.summary()


def test_quality_report_summary_shows_both_axes():
    report = QualityReport(
        source_file="calc.py",
        lines=10,
        functions=2,
        coverage=CoverageResult(source_file="calc.py", percent_covered=90.0, covered_lines=9, num_statements=10),
        mutation=MutationResult(killed=9, survived=1),
    )
    text = report.summary()
    assert "calc.py (10 lines, 2 functions)" in text
    assert "coverage:" in text
    assert "mutation:" in text
    assert "diagnosis:" in text
    assert "dense and precise" in text


def test_quality_report_summary_omits_absent_axes():
    report = QualityReport(source_file="calc.py", lines=3, functions=1)
    text = report.summary()
    assert "coverage:" not in text
    assert "mutation:" not in text
    assert "no measurement available" in text


def test_diagnosis_names_the_gap_on_each_axis():
    def diag(coverage: float, kill: float) -> str:
        report = QualityReport(
            source_file="x.py",
            coverage=CoverageResult(source_file="x.py", percent_covered=coverage),
            mutation=MutationResult(killed=int(kill), survived=100 - int(kill)),
        )
        return report.diagnosis

    assert "dense and precise" in diag(90, 90)
    assert "coverage without assertions" in diag(90, 40)
    assert "sharp but narrow" in diag(50, 90)
    assert "weak on both axes" in diag(50, 40)


def test_format_quality_report_lists_uncovered_lines_and_survivors():
    report = QualityReport(
        source_file="calc.py",
        lines=40,
        functions=2,
        coverage=CoverageResult(
            source_file="calc.py",
            percent_covered=50.0,
            covered_lines=5,
            num_statements=10,
            missing_lines=list(range(1, 26)),
        ),
        mutation=MutationResult(killed=1, survived=2, survivors=["mut_1", "mut_2"]),
    )
    text = format_quality_report(report)
    assert "Uncovered lines:" in text
    assert "..." in text, "more than 20 uncovered lines must be truncated"
    assert "Surviving mutants:" in text


# ── measure_quality / measure_many ─────────────────────────────────────────


def test_measure_quality_reads_the_file_size(module_file, monkeypatch):
    _patch_run(monkeypatch, behaviour=_writer(coverage_payload(module_file)))
    report = measure_quality(module_file, ["tests"])
    assert report.lines > 0
    assert report.functions == 1


def test_measure_many_survives_an_unreadable_file(tmp_path, monkeypatch):
    good = tmp_path / "good.py"
    good.write_text("x = 1\n", encoding="utf-8")
    bad = tmp_path / "bad.py"
    bad.write_bytes(b"\xff\xfe\x00not utf-8")
    monkeypatch.setattr(
        measure_module,
        "measure_project_coverage",
        lambda root, tests, timeout=300: {},
    )
    reports = measure_many(tmp_path, ["tests"])
    by_name = {Path(r.source_file).name: r for r in reports}
    assert by_name["bad.py"].lines == 0
    assert by_name["good.py"].lines > 0


def test_lookup_coverage_matches_on_the_basename():
    path = Path("some/dir/calc.py")
    hit = CoverageResult(source_file="calc.py", percent_covered=50.0)
    assert _lookup_coverage({"anything/calc.py": hit}, path) is hit


def test_lookup_coverage_returns_none_when_absent():
    assert _lookup_coverage({"other.py": CoverageResult(source_file="other.py")}, Path("calc.py")) is None


# ── measure_mutations ──────────────────────────────────────────────────────


def test_measure_mutations_reports_a_runtime_error(monkeypatch):
    import lmtrust.verify as verify_module

    def boom(*args, **kwargs):
        raise RuntimeError("mutmut exploded")

    monkeypatch.setattr(verify_module, "run_mutmut", boom)
    result = measure_mutations("calc.py")
    assert result.ok is False
    assert "mutmut exploded" in result.error


# ── run_gate ───────────────────────────────────────────────────────────────


def test_gate_missing_path_is_a_violation(tmp_path):
    result = run_gate(tmp_path / "nope")
    assert any(v.check == "exists" for v in result.violations)
    assert "not found" in result.note


def test_gate_without_test_paths_says_coverage_was_not_measured(tmp_path):
    (tmp_path / "a.py").write_text("x = 1\n", encoding="utf-8")
    result = run_gate(tmp_path, min_coverage=80.0)
    assert "no test paths" in result.note
    assert any(v.check == "coverage(unmeasured)" for v in result.violations)


def test_gate_notes_when_coverage_cannot_be_measured(tmp_path, monkeypatch):
    (tmp_path / "a.py").write_text("x = 1\n", encoding="utf-8")
    monkeypatch.setattr(
        measure_module, "measure_project_coverage", lambda *a, **k: {}
    )
    result = run_gate(tmp_path, test_paths=["tests"], min_coverage=80.0)
    assert "could not be measured" in result.note


def test_gate_flags_a_file_with_no_coverage_entry(tmp_path, monkeypatch):
    (tmp_path / "a.py").write_text("x = 1\n", encoding="utf-8")
    monkeypatch.setattr(
        measure_module,
        "measure_project_coverage",
        lambda *a, **k: {"unrelated.py": CoverageResult(source_file="unrelated.py", percent_covered=99.0)},
    )
    result = run_gate(tmp_path, test_paths=["tests"], min_coverage=80.0)
    assert any(v.check == "coverage(unmeasured)" for v in result.violations)


def test_gate_reports_coverage_below_threshold(tmp_path, monkeypatch):
    target = tmp_path / "a.py"
    target.write_text("x = 1\n", encoding="utf-8")
    monkeypatch.setattr(
        measure_module,
        "measure_project_coverage",
        lambda *a, **k: {
            str(target.resolve()): CoverageResult(source_file="a.py", percent_covered=40.0)
        },
    )
    result = run_gate(tmp_path, test_paths=["tests"], min_coverage=80.0)
    assert any(v.check == "coverage" for v in result.violations)


def test_gate_survives_a_mutation_runner_crash(tmp_path):
    (tmp_path / "a.py").write_text("x = 1\n", encoding="utf-8")

    def boom(path, tests_dir):
        raise RuntimeError("no mutation tool")

    result = run_gate(tmp_path, min_mutation=50.0, mutation_runner=boom)
    assert "mutation unavailable" in result.note
    assert not any(v.check == "mutation" for v in result.violations)


def test_gate_reports_mutation_below_threshold(tmp_path):
    (tmp_path / "a.py").write_text("x = 1\n", encoding="utf-8")

    def runner(path, tests_dir):
        return MutationResult(killed=1, survived=3)

    result = run_gate(tmp_path, min_mutation=60.0, mutation_runner=runner)
    assert any(v.check == "mutation" and v.actual == 25.0 for v in result.violations)


def test_gate_records_mutation_above_threshold(tmp_path):
    (tmp_path / "a.py").write_text("x = 1\n", encoding="utf-8")
    result = run_gate(
        tmp_path, min_mutation=60.0, mutation_runner=lambda p, d: MutationResult(killed=9, survived=1)
    )
    assert result.measured[0]["mutation"] == 90.0


def test_mutation_tests_prefers_the_named_test_paths():
    """`-T` is the real answer; `--tests-dir` is only a default."""
    from lmtrust.measure import mutation_tests

    assert mutation_tests(["tests/unit", "tests/integration"], "tests/") == [
        "tests/unit",
        "tests/integration",
    ]


def test_mutation_tests_falls_back_to_the_tests_dir():
    from lmtrust.measure import mutation_tests

    assert mutation_tests([], "tests/") == "tests/"
    assert mutation_tests(None, "tests/") == "tests/"


def test_gate_passes_the_requested_tests_to_the_mutation_runner(tmp_path):
    """Regression: gate used the module's own directory as the test path.

    `gate --min-mutation 90 -T tests` ran the wrong suite, collected nothing, and
    reported PASS — a gate that never measured anything.
    """
    (tmp_path / "a.py").write_text("x = 1\n", encoding="utf-8")
    seen = {}

    def runner(path, tests_dir):
        seen["tests"] = tests_dir
        return MutationResult(killed=9, survived=1)

    run_gate(tmp_path, test_paths=["tests"], min_mutation=50.0, mutation_runner=runner)

    assert seen["tests"] == ["tests"]


def test_gate_fails_when_mutation_could_not_be_measured(tmp_path):
    """An unmeasured check is a violation, not a silent pass."""
    (tmp_path / "a.py").write_text("x = 1\n", encoding="utf-8")

    def runner(path, tests_dir):
        return MutationResult(ok=False, error="pytest collected no tests")

    result = run_gate(tmp_path, min_mutation=50.0, mutation_runner=runner)

    assert result.ok is False
    assert any(v.check == "mutation(unmeasured)" for v in result.violations)


def test_gate_fails_when_the_mutation_runner_raises(tmp_path):
    (tmp_path / "a.py").write_text("x = 1\n", encoding="utf-8")

    def runner(path, tests_dir):
        raise RuntimeError("no mutation tool")

    result = run_gate(tmp_path, min_mutation=50.0, mutation_runner=runner)

    assert result.ok is False
    assert any(v.check == "mutation(unmeasured)" for v in result.violations)


def test_gate_does_not_fail_a_file_with_no_mutable_sites(tmp_path):
    """An empty module has nothing to verify; scoring it 0% is noise."""
    (tmp_path / "empty.py").write_text("", encoding="utf-8")

    result = run_gate(
        tmp_path,
        min_mutation=50.0,
        mutation_runner=lambda p, d: MutationResult(),
    )

    assert result.ok is True
    assert "no mutable sites" in result.note


def test_gate_summary_truncates_many_violations():
    from lmtrust.measure import GateResult

    result = GateResult(root="x")
    for index in range(25):
        result.violations.append(GateViolation(f"f{index}.py", "coverage", 1.0, 2.0))
    text = result.summary()
    assert "FAIL" in text
    assert "and 5 more" in text
