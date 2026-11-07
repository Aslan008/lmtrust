"""test_measure_many.py — measuring a whole directory in one coverage pass.

`audit` and `gate` accept a directory but `measure` did not: pointing it at
`src/mypkg` silently produced "0 lines" and "no measurement available". Calling
`measure_quality` per file would fix the number but re-run the whole test suite
for every file, so the directory path runs coverage once and distributes it.
"""

from __future__ import annotations

import pytest

from lmtrust.measure import (
    CoverageResult,
    QualityReport,
    aggregate,
    expand_sources,
    format_aggregate_report,
    measure_many,
    measure_quality,
)


def _cov(path: str, statements: int = 10, covered: int = 8) -> CoverageResult:
    return CoverageResult(
        source_file=path,
        percent_covered=covered / statements * 100,
        covered_lines=covered,
        num_statements=statements,
    )


@pytest.fixture
def package(tmp_path):
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    (pkg / "a.py").write_text("def a():\n    return 1\n", encoding="utf-8")
    (pkg / "b.py").write_text("def b():\n    return 2\n", encoding="utf-8")
    (pkg / "__pycache__").mkdir()
    (pkg / "__pycache__" / "a.cpython-311.pyc").write_bytes(b"\x00")
    (pkg / "notes.txt").write_text("ignore me", encoding="utf-8")
    return pkg


# ── expand_sources ─────────────────────────────────────────────────────────


def test_expand_directory_finds_python_files(package):
    names = [p.name for p in expand_sources(package)]
    assert names == ["a.py", "b.py"]


def test_expand_directory_skips_pycache(package):
    assert all("__pycache__" not in p.parts for p in expand_sources(package))


def test_expand_file_returns_it_unchanged(package):
    target = package / "a.py"
    assert expand_sources(target) == [target]


def test_expand_empty_directory_returns_nothing(tmp_path):
    assert expand_sources(tmp_path) == []


# ── measure_quality rejects a directory instead of reporting 0 lines ───────


def test_measure_quality_refuses_a_directory(package):
    with pytest.raises(ValueError, match="is a directory"):
        measure_quality(package, ["tests"])


# ── measure_many ───────────────────────────────────────────────────────────


def test_measure_many_runs_coverage_once_for_the_whole_directory(package, monkeypatch):
    calls: list[object] = []

    def fake_project_coverage(root, test_paths, timeout=300):
        calls.append(root)
        return {
            str((package / "a.py").resolve()): _cov("a.py"),
        }

    monkeypatch.setattr(
        "lmtrust.measure.measure_project_coverage", fake_project_coverage
    )

    reports = measure_many(package, ["tests"])

    assert len(calls) == 1, "the test suite must not be re-run per file"
    assert len(reports) == 2
    by_name = {p.source_file.rsplit("\\", 1)[-1].rsplit("/", 1)[-1]: p for p in reports}
    assert by_name["a.py"].coverage is not None
    assert by_name["a.py"].coverage.ok
    # source_size counts newlines + 1, so a 2-line file with a trailing newline is 3.
    assert by_name["a.py"].lines == 3
    assert by_name["a.py"].functions == 1


def test_measure_many_marks_unimported_files_without_failing(package, monkeypatch):
    monkeypatch.setattr(
        "lmtrust.measure.measure_project_coverage",
        lambda root, tests, timeout=300: {},
    )
    reports = measure_many(package, ["tests"])
    assert all(r.coverage is not None and not r.coverage.ok for r in reports)
    assert "never imported" in reports[0].coverage.error


def test_measure_many_keeps_file_size_even_without_coverage(package, monkeypatch):
    monkeypatch.setattr(
        "lmtrust.measure.measure_project_coverage",
        lambda root, tests, timeout=300: {},
    )
    reports = measure_many(package, ["tests"])
    assert all(r.lines > 0 for r in reports)


def test_measure_many_returns_nothing_for_an_empty_directory(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "lmtrust.measure.measure_project_coverage",
        lambda root, tests, timeout=300: pytest.fail("should not run coverage"),
    )
    assert measure_many(tmp_path, ["tests"]) == []


def test_measure_many_optionally_runs_mutations_per_file(package, monkeypatch):
    monkeypatch.setattr(
        "lmtrust.measure.measure_project_coverage",
        lambda root, tests, timeout=300: {},
    )
    from lmtrust.measure import MutationResult

    def fake_runner(path, tests_dir):
        return MutationResult(killed=3, survived=1)

    reports = measure_many(package, ["tests"], with_mutations=True, mutation_runner=fake_runner)
    assert all(r.mutation is not None and r.mutation.killed == 3 for r in reports)


# ── aggregate ──────────────────────────────────────────────────────────────


def test_aggregate_weights_by_statements():
    reports = [
        QualityReport(source_file="a.py", coverage=_cov("a.py", statements=100, covered=100)),
        QualityReport(source_file="b.py", coverage=_cov("b.py", statements=100, covered=0)),
    ]
    totals = aggregate(reports)
    assert totals["statements"] == 200
    assert totals["covered_lines"] == 100
    assert totals["coverage_percent"] == 50.0


def test_aggregate_ignores_unmeasured_files():
    reports = [
        QualityReport(source_file="a.py", coverage=_cov("a.py", statements=10, covered=5)),
        QualityReport(
            source_file="b.py",
            coverage=CoverageResult(source_file="b.py", ok=False, error="never imported"),
        ),
    ]
    totals = aggregate(reports)
    assert totals["files"] == 2
    assert totals["files_with_coverage"] == 1
    assert totals["coverage_percent"] == 50.0


def test_aggregate_reports_none_rather_than_zero_when_nothing_was_measured():
    totals = aggregate([QualityReport(source_file="a.py")])
    assert totals["coverage_percent"] is None
    assert totals["kill_score"] is None


def test_aggregate_sums_mutants():
    from lmtrust.measure import MutationResult

    reports = [
        QualityReport(source_file="a.py", mutation=MutationResult(killed=3, survived=1)),
        QualityReport(source_file="b.py", mutation=MutationResult(killed=1, survived=0)),
    ]
    totals = aggregate(reports)
    assert totals["mutants"] == 5
    assert totals["killed"] == 4


def test_format_aggregate_report_states_both_axes():
    reports = [QualityReport(source_file="a.py", coverage=_cov("a.py"))]
    text = format_aggregate_report(reports)
    assert "1 file(s)" in text
    assert "Coverage" in text
    assert "Mutation" in text


def test_format_aggregate_report_says_not_measured_when_absent():
    text = format_aggregate_report([QualityReport(source_file="a.py")])
    assert "not measured" in text
