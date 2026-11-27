"""test_measure.py — two-axis quality measurement.

The reason both axes exist: coverage alone hides weak assertions, a mutation
score alone hides untouched code. These tests pin the interpretation as well as
the numbers.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from lmtrust.measure import (
    CoverageResult,
    MutationResult,
    QualityReport,
    format_quality_report,
    measure_coverage,
    measure_quality,
    source_size,
)

# ── source size ─────────────────────────────────────────────────────────────


def test_source_size_counts_functions_and_classes():
    source = (
        "class A:\n"
        "    def m(self):\n"
        "        return 1\n"
        "\n"
        "async def top():\n"
        "    return 2\n"
    )
    size = source_size(source)
    assert size["functions"] == 2
    assert size["classes"] == 1
    assert size["lines"] == source.count("\n") + 1


def test_source_size_survives_syntax_errors():
    size = source_size("def broken(:\n")
    assert size["functions"] == 0
    assert size["classes"] == 0


def test_source_size_of_empty_source():
    assert source_size("")["lines"] == 0


# ── summaries ───────────────────────────────────────────────────────────────


def test_mutation_result_kill_score():
    result = MutationResult(killed=3, survived=1)
    assert result.total == 4
    assert result.kill_score == 0.75
    assert "75.0%" in result.summary()


def test_mutation_result_with_no_mutants_does_not_divide_by_zero():
    assert MutationResult().kill_score == 0.0


def test_coverage_result_summary_reports_failure():
    result = CoverageResult(source_file="x.py", ok=False, error="coverage is not installed")
    assert "unavailable" in result.summary()
    assert "coverage is not installed" in result.summary()


# ── diagnosis: the actual point of the module ───────────────────────────────


def _report(coverage_pct: float | None, kill_pct: float | None) -> QualityReport:
    report = QualityReport(source_file="m.py")
    if coverage_pct is not None:
        report.coverage = CoverageResult(source_file="m.py", percent_covered=coverage_pct)
    if kill_pct is not None:
        killed = int(kill_pct // 10)
        report.mutation = MutationResult(killed=killed, survived=10 - killed)
    return report


def test_diagnosis_dense_and_precise():
    assert "dense and precise" in _report(95.0, 90.0).diagnosis


def test_diagnosis_coverage_without_assertions():
    """The Test Wars weakness: lines run, behaviour unchecked."""
    diagnosis = _report(95.0, 30.0).diagnosis
    assert "coverage without assertions" in diagnosis


def test_diagnosis_sharp_but_narrow():
    assert "sharp but narrow" in _report(40.0, 90.0).diagnosis


def test_diagnosis_weak_on_both_axes():
    assert "weak on both axes" in _report(30.0, 20.0).diagnosis


def test_diagnosis_coverage_only():
    assert "coverage only" in _report(95.0, None).diagnosis


def test_diagnosis_mutation_only():
    assert "mutation only" in _report(None, 90.0).diagnosis


def test_diagnosis_with_nothing_measured():
    assert "no measurement" in QualityReport(source_file="m.py").diagnosis


def test_failed_measurement_is_not_reported_as_zero():
    """A crashed coverage run must not look like 0% coverage."""
    report = QualityReport(source_file="m.py")
    report.coverage = CoverageResult(source_file="m.py", ok=False, error="boom")
    assert "coverage only" in report.diagnosis or "no measurement" in report.diagnosis
    assert "boom" in report.coverage.summary()


# ── rendering ───────────────────────────────────────────────────────────────


def test_format_quality_report_shows_both_axes():
    text = format_quality_report(_report(93.0, 25.0))
    assert "Coverage" in text
    assert "Mutation" in text
    assert "Diagnosis" in text
    assert "coverage without assertions" in text


def test_markdown_report_is_a_table():
    markdown = _report(93.0, 25.0).to_markdown()
    assert "| Line coverage | 93.0% |" in markdown
    assert "**Diagnosis:**" in markdown


def test_to_dict_round_trips_through_json():
    import json

    payload = json.loads(json.dumps(_report(80.0, 60.0).to_dict()))
    assert payload["coverage"]["percent_covered"] == 80.0
    assert payload["mutation"]["killed"] == 6


# ── real coverage run (subprocess, uses the coverage package) ───────────────


@pytest.fixture
def sample_project(tmp_path):
    src_dir = tmp_path / "src"
    tests_dir = tmp_path / "tests"
    src_dir.mkdir()
    tests_dir.mkdir()

    (src_dir / "calc.py").write_text(
        "def add(a, b):\n"
        "    return a + b\n"
        "\n"
        "def never_called(a):\n"
        "    return a * 2\n",
        encoding="utf-8",
    )
    (tests_dir / "test_calc.py").write_text(
        "import sys\n"
        f"sys.path.insert(0, {str(src_dir)!r})\n"
        "\n"
        "from calc import add\n"
        "\n"
        "def test_add():\n"
        "    assert add(1, 2) == 3\n",
        encoding="utf-8",
    )
    return src_dir / "calc.py", tests_dir / "test_calc.py"


def test_measure_coverage_reports_a_real_number(sample_project):
    source, test_file = sample_project
    result = measure_coverage(source, [test_file], timeout=120)

    assert result.ok, result.error
    assert 0 < result.percent_covered < 100
    # `never_called` is uncovered, so its body lines must be listed as missing.
    assert result.missing_lines
    assert result.covered_lines > 0


def test_measure_coverage_reports_missing_source(tmp_path):
    result = measure_coverage(tmp_path / "nope.py", [tmp_path])
    assert result.ok is False
    assert "not found" in result.error


def test_measure_quality_uses_injected_mutation_runner(sample_project):
    source, test_file = sample_project
    calls: list[tuple] = []

    def fake_runner(path, tests_dir):
        calls.append((path, tests_dir))
        return MutationResult(killed=1, survived=1, survivors=["calc.x_add__mutmut_1"])

    report = measure_quality(
        source, [test_file], with_mutations=True, mutation_runner=fake_runner
    )

    assert calls, "the injected mutation runner must be used"
    assert report.mutation is not None
    assert report.mutation.kill_score == 0.5
    assert report.functions == 2
    assert report.coverage is not None and report.coverage.ok


def test_measure_quality_skips_mutation_by_default(sample_project):
    source, test_file = sample_project
    report = measure_quality(source, [test_file])
    assert report.mutation is None


# ── gate ───────────────────────────────────────────────────────────────────


def test_gate_passes_when_no_threshold_is_breached(sample_project):
    from lmtrust.measure import run_gate

    source, test_file = sample_project
    result = run_gate(source, [test_file], min_coverage=1.0)
    assert result.ok is True
    assert result.files == 1
    assert result.violations == []


def test_gate_fails_on_low_coverage(sample_project):
    from lmtrust.measure import run_gate

    source, test_file = sample_project
    result = run_gate(source, [test_file], min_coverage=99.0)
    assert result.ok is False
    assert any(v.check == "coverage" for v in result.violations)
    assert "FAIL" in result.summary()


def test_gate_fails_on_high_severity_findings(tmp_path):
    """A shell command built from an argument is HIGH, so the gate must stop it."""
    from lmtrust.measure import run_gate

    target = tmp_path / "risky.py"
    target.write_text(
        "import os\n"
        "def run(cmd):\n"
        "    return os.system('ls ' + cmd)\n",
        encoding="utf-8",
    )
    result = run_gate(target, max_high_findings=0)
    assert result.ok is False
    assert any(v.check == "high-findings" for v in result.violations)
    assert result.measured[0]["high"] >= 1


def test_gate_without_thresholds_always_passes(tmp_path):
    from lmtrust.measure import run_gate

    target = tmp_path / "anything.py"
    target.write_text("def f():\n    return 1\n", encoding="utf-8")
    result = run_gate(target)
    assert result.ok is True


def test_gate_reports_a_missing_path(tmp_path):
    from lmtrust.measure import run_gate

    result = run_gate(tmp_path / "nope")
    assert result.ok is False
    assert "not found" in result.note


def test_gate_flags_a_file_the_tests_never_import(tmp_path):
    """A file nobody imports must not slip through the gate as covered.

    ``coverage --source=<dir>`` reports unimported files at 0%, so they land as
    ordinary coverage violations rather than being silently absent.
    """
    from lmtrust.measure import run_gate

    src = tmp_path / "src"
    tests = tmp_path / "tests"
    src.mkdir()
    tests.mkdir()
    (src / "used.py").write_text("def a():\n    return 1\n", encoding="utf-8")
    (src / "unused.py").write_text("def b():\n    return 2\n", encoding="utf-8")
    (tests / "test_used.py").write_text(
        f"import sys\nsys.path.insert(0, {str(src)!r})\n"
        "from used import a\n\ndef test_a():\n    assert a() == 1\n",
        encoding="utf-8",
    )

    result = run_gate(src, [tests], min_coverage=10.0)
    violations = {Path(v.scope).name: v for v in result.violations}
    assert "unused.py" in violations
    assert violations["unused.py"].check == "coverage"
    assert violations["unused.py"].actual == 0.0
    assert "used.py" not in violations, "the covered file must pass"


def test_gate_result_serialises(sample_project):
    import json

    from lmtrust.measure import run_gate

    source, test_file = sample_project
    payload = json.loads(json.dumps(run_gate(source, [test_file], min_coverage=99.0).to_dict()))
    assert payload["ok"] is False
    assert payload["violations"][0]["check"] == "coverage"


def test_measure_project_coverage_reads_several_files_at_once(sample_project):
    from lmtrust.measure import measure_project_coverage

    source, test_file = sample_project
    results = measure_project_coverage(source.parent, [test_file])
    assert results, "the project coverage run must produce something"
    assert any(Path(path).name == "calc.py" for path in results)


def test_measure_mutations_reports_a_missing_tool_instead_of_raising(monkeypatch, tmp_path):
    """mutmut is optional; its absence must be a reported state, not a crash."""
    import lmtrust.verify as verify_mod
    from lmtrust.measure import measure_mutations

    def explode(*args, **kwargs):
        raise RuntimeError("mutmut is not installed")

    monkeypatch.setattr(verify_mod, "run_mutmut", explode)
    result = measure_mutations(tmp_path / "x.py")
    assert result.ok is False
    assert "mutmut" in result.error


def test_load_coverage_omit_and_is_omitted(tmp_path):
    from lmtrust.measure import _is_omitted, _load_coverage_omit, expand_sources, run_gate

    (tmp_path / "pyproject.toml").write_text(
        '[tool.coverage.run]\nomit = ["*/_vendor/*"]\n',
        encoding="utf-8",
    )
    src_dir = tmp_path / "pkg"
    vendor_dir = src_dir / "_vendor"
    vendor_dir.mkdir(parents=True)
    main_py = src_dir / "main.py"
    main_py.write_text("def ok(): return 1\n", encoding="utf-8")
    vend_py = vendor_dir / "vend.py"
    vend_py.write_text("def unused(): return 2\n", encoding="utf-8")

    patterns = _load_coverage_omit(src_dir)
    assert patterns == ["*/_vendor/*"]
    assert _is_omitted(vend_py, patterns) is True
    assert _is_omitted(main_py, patterns) is False
    assert _is_omitted(vend_py, []) is False

    expanded = expand_sources(src_dir)
    assert expanded == [main_py]

    gate_res = run_gate(src_dir)
    assert gate_res.files == 1
    assert gate_res.ok is True
