"""measure.py — two-axis quality measurement: line coverage and mutation score.

Why both axes
-------------
"Test Wars" (arXiv 2501.10200) compared LLM-generated tests against search-based
and symbolic-execution generators on GitBug Java and found a split result:
LLM tests score **higher on mutation** (deeper semantic understanding) but
**lower on coverage and fault detection**. A tool that reports a single number
hides half of its own weakness, so this module reports both and interprets the
gap between them:

* high coverage, low mutation score — the tests run the code but assert too
  little; they exercise lines without checking behaviour;
* high mutation score, low coverage — the assertions are sharp but whole regions
  are never reached;
* both high — the suite is dense *and* precise.

Coverage is measured with the ``coverage`` package (``pip install
lmtrust[measure]``), mutation with ``mutmut`` via :mod:`lmtrust.verify`.
"""

from __future__ import annotations

import ast
import fnmatch
import json
import os
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from lmtrust._source import strip_bom

# ─── Data structures ──────────────────────────────────────────────────────────


@dataclass
class CoverageResult:
    """Line/branch coverage of one source file."""

    source_file: str
    percent_covered: float = 0.0
    percent_covered_branches: float | None = None
    covered_lines: int = 0
    num_statements: int = 0
    missing_lines: list[int] = field(default_factory=list)
    ok: bool = True
    error: str = ""

    def summary(self) -> str:
        if not self.ok:
            return f"coverage unavailable: {self.error}"
        branch = (
            f", branches {self.percent_covered_branches:.1f}%"
            if self.percent_covered_branches is not None
            else ""
        )
        return (
            f"{self.percent_covered:.1f}% lines "
            f"({self.covered_lines}/{self.num_statements} statements{branch})"
        )

    def to_dict(self) -> dict:
        return {
            "source_file": self.source_file,
            "percent_covered": round(self.percent_covered, 2),
            "percent_covered_branches": (
                round(self.percent_covered_branches, 2)
                if self.percent_covered_branches is not None
                else None
            ),
            "covered_lines": self.covered_lines,
            "num_statements": self.num_statements,
            "missing_lines": self.missing_lines,
            "ok": self.ok,
            "error": self.error,
        }


@dataclass
class MutationResult:
    """Mutation score for one module."""

    killed: int = 0
    survived: int = 0
    timeout: int = 0
    skipped: int = 0
    survivors: list[str] = field(default_factory=list)
    ok: bool = True
    error: str = ""

    @property
    def total(self) -> int:
        return self.killed + self.survived + self.timeout + self.skipped

    @property
    def kill_score(self) -> float:
        return self.killed / self.total if self.total else 0.0

    def summary(self) -> str:
        if not self.ok:
            return f"mutation score unavailable: {self.error}"
        return f"{self.kill_score * 100:.1f}% ({self.killed}/{self.total} mutants killed)"

    def to_dict(self) -> dict:
        return {
            "killed": self.killed,
            "survived": self.survived,
            "timeout": self.timeout,
            "skipped": self.skipped,
            "total": self.total,
            "kill_score": round(self.kill_score, 4),
            "survivors": self.survivors,
            "ok": self.ok,
            "error": self.error,
        }


@dataclass
class QualityReport:
    """Both axes for one source file, plus its size."""

    source_file: str
    coverage: CoverageResult | None = None
    mutation: MutationResult | None = None
    lines: int = 0
    functions: int = 0
    classes: int = 0

    @property
    def diagnosis(self) -> str:
        """Interpret the two axes together — this is the point of the module."""
        coverage_result = self.coverage
        mutation_result = self.mutation
        has_cov = coverage_result is not None and coverage_result.ok
        has_mut = mutation_result is not None and mutation_result.ok

        if not has_cov and not has_mut:
            return "no measurement available"
        if has_cov and not has_mut:
            return (
                "coverage only — mutation score not measured, so assertion strength "
                "is unknown"
            )
        if has_mut and not has_cov:
            return (
                "mutation only — coverage not measured, so untouched regions are "
                "invisible"
            )
        if coverage_result is None or mutation_result is None:  # pragma: no cover
            return "no measurement available"

        coverage = coverage_result.percent_covered
        kill = mutation_result.kill_score * 100
        if coverage >= 80 and kill >= 80:
            return "dense and precise: lines are exercised and mutants are killed"
        if coverage >= 80 and kill < 80:
            return (
                "coverage without assertions: the tests run the code but do not check "
                "its behaviour (low mutation score)"
            )
        if coverage < 80 and kill >= 80:
            return (
                "sharp but narrow: where the tests look they are strict, but whole "
                "regions are never reached (low coverage)"
            )
        return "weak on both axes: low coverage and low mutation score"

    def summary(self) -> str:
        parts = [f"{self.source_file} ({self.lines} lines, {self.functions} functions)"]
        if self.coverage is not None:
            parts.append(f"  coverage: {self.coverage.summary()}")
        if self.mutation is not None:
            parts.append(f"  mutation: {self.mutation.summary()}")
        parts.append(f"  diagnosis: {self.diagnosis}")
        return "\n".join(parts)

    def to_dict(self) -> dict:
        return {
            "source_file": self.source_file,
            "lines": self.lines,
            "functions": self.functions,
            "classes": self.classes,
            "coverage": self.coverage.to_dict() if self.coverage else None,
            "mutation": self.mutation.to_dict() if self.mutation else None,
            "diagnosis": self.diagnosis,
        }

    def to_markdown(self) -> str:
        coverage = self.coverage
        mutation = self.mutation
        coverage_cell = (
            f"{coverage.percent_covered:.1f}%"
            if coverage is not None and coverage.ok
            else "not measured"
        )
        mutation_cell = (
            f"{mutation.kill_score * 100:.1f}%"
            if mutation is not None and mutation.ok
            else "not measured"
        )
        lines = [
            f"# Quality report: `{self.source_file}`",
            "",
            "| axis | result |",
            "|---|---|",
            f"| Line coverage | {coverage_cell} |",
            f"| Mutation score | {mutation_cell} |",
            f"| Size | {self.lines} lines, {self.functions} functions |",
            "",
            f"**Diagnosis:** {self.diagnosis}",
        ]
        return "\n".join(lines)


# ─── Source size ──────────────────────────────────────────────────────────────


def source_size(source: str) -> dict[str, int]:
    """Return ``{"lines", "functions", "classes"}`` for a source string.

    Exposed because "Test Wars" found LLM-based generation degrades faster than
    other techniques as the class under test grows. Size is the covariate that
    makes that degradation visible instead of anecdotal.
    """
    source = strip_bom(source)
    lines = source.count("\n") + 1 if source else 0
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return {"lines": lines, "functions": 0, "classes": 0}
    functions = sum(
        1
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    )
    classes = sum(1 for node in ast.walk(tree) if isinstance(node, ast.ClassDef))
    return {"lines": lines, "functions": functions, "classes": classes}


# ─── Coverage ─────────────────────────────────────────────────────────────────


def _run(cmd: list[str], cwd: Path | None, env: dict[str, str], timeout: int) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd,
        cwd=str(cwd) if cwd else None,
        capture_output=True,
        text=True,
        timeout=timeout,
        env=env,
        check=False,
    )


def measure_coverage(
    source_path: str | Path,
    test_paths: list[str | Path],
    timeout: int = 180,
) -> CoverageResult:
    """Execute ``test_paths`` under coverage and report the hit rate of *source_path*.

    Needs the ``coverage`` package (``pip install lmtrust[measure]``). Never
    raises: a missing tool or a crashing test run is reported in ``error``, so a
    pipeline can decide whether that is fatal.
    """
    src = Path(source_path)
    if not src.exists():
        return CoverageResult(source_file=str(src), ok=False, error=f"not found: {src}")

    source_dir = src.resolve().parent
    with tempfile.TemporaryDirectory() as tmp:
        data_file = Path(tmp) / ".coverage"
        json_file = Path(tmp) / "coverage.json"
        env = {**os.environ, "COVERAGE_FILE": str(data_file)}

        run_cmd = [
            sys.executable, "-m", "coverage", "run",
            "--branch", f"--source={source_dir}",
            "-m", "pytest", *[str(Path(p)) for p in test_paths],
            "-q", "-p", "no:cacheprovider",
        ]
        try:
            executed = _run(run_cmd, None, env, timeout)
        except subprocess.TimeoutExpired:
            return CoverageResult(
                source_file=str(src), ok=False,
                error=f"test run exceeded {timeout}s",
            )
        except OSError as exc:
            return CoverageResult(source_file=str(src), ok=False, error=str(exc))

        if "No module named coverage" in (executed.stderr or ""):
            return CoverageResult(
                source_file=str(src), ok=False,
                error="coverage is not installed (pip install lmtrust[measure])",
            )
        if "No module named pytest" in (executed.stderr or ""):
            return CoverageResult(
                source_file=str(src), ok=False,
                error="pytest is not installed (pip install pytest)",
            )

        try:
            exported = _run(
                [sys.executable, "-m", "coverage", "json", "-o", str(json_file)],
                None, env, timeout,
            )
        except (subprocess.TimeoutExpired, OSError) as exc:
            return CoverageResult(source_file=str(src), ok=False, error=str(exc))

        if not json_file.exists():
            return CoverageResult(
                source_file=str(src), ok=False,
                error=(exported.stderr or "coverage produced no report").strip()[:400],
            )

        data = json.loads(json_file.read_text(encoding="utf-8-sig"))

    entry = _find_entry(data.get("files", {}), src)
    if entry is None:
        return CoverageResult(
            source_file=str(src), ok=False,
            error="the source file was never imported by the tests",
        )

    summary = entry.get("summary", {})
    return CoverageResult(
        source_file=str(src),
        percent_covered=float(summary.get("percent_covered", 0.0)),
        percent_covered_branches=(
            float(summary["percent_covered_branches"])
            if "percent_covered_branches" in summary
            else None
        ),
        covered_lines=int(summary.get("covered_lines", 0)),
        num_statements=int(summary.get("num_statements", 0)),
        missing_lines=list(entry.get("missing_lines", [])),
    )


def _find_entry(files: dict, src: Path) -> dict | None:
    """Match the requested file inside a coverage JSON report, robustly."""
    wanted = src.resolve()
    for reported_path, entry in files.items():
        try:
            if Path(reported_path).resolve() == wanted:
                return entry
        except OSError:  # pragma: no cover - unresolvable path
            continue
    # Fallback: match on suffix (coverage may report relative paths).
    name = src.name
    for reported_path, entry in files.items():
        if Path(reported_path).name == name:
            return entry
    return None


def measure_project_coverage(
    root: str | Path,
    test_paths: list[str | Path],
    timeout: int = 300,
) -> dict[str, CoverageResult]:
    """Run the test suite once and return coverage for every file under *root*.

    ``measure_coverage`` shells out per file, which means re-running the suite for
    each one. A project-wide gate cannot afford that, so this runs pytest once and
    reads every file out of a single coverage report.
    """
    root_path = Path(root).resolve()
    if not root_path.exists():
        return {}

    with tempfile.TemporaryDirectory() as tmp:
        data_file = Path(tmp) / ".coverage"
        json_file = Path(tmp) / "coverage.json"
        env = {**os.environ, "COVERAGE_FILE": str(data_file)}

        run_cmd = [
            sys.executable, "-m", "coverage", "run",
            "--branch", f"--source={root_path}",
            "-m", "pytest", *[str(Path(p)) for p in test_paths],
            "-q", "-p", "no:cacheprovider",
        ]
        try:
            executed = _run(run_cmd, None, env, timeout)
        except (subprocess.TimeoutExpired, OSError):
            return {}

        if "No module named coverage" in (executed.stderr or ""):
            return {}
        if not (data_file.exists() or executed.returncode in (0, 1)):
            return {}

        try:
            _run(
                [sys.executable, "-m", "coverage", "json", "-o", str(json_file)],
                None, env, timeout,
            )
        except (subprocess.TimeoutExpired, OSError):
            return {}
        if not json_file.exists():
            return {}

        data = json.loads(json_file.read_text(encoding="utf-8-sig"))

    results: dict[str, CoverageResult] = {}
    for reported_path, entry in data.get("files", {}).items():
        try:
            resolved = str(Path(reported_path).resolve())
        except OSError:  # pragma: no cover - unresolvable
            resolved = reported_path
        summary = entry.get("summary", {})
        results[resolved] = CoverageResult(
            source_file=resolved,
            percent_covered=float(summary.get("percent_covered", 0.0)),
            percent_covered_branches=(
                float(summary["percent_covered_branches"])
                if "percent_covered_branches" in summary
                else None
            ),
            covered_lines=int(summary.get("covered_lines", 0)),
            num_statements=int(summary.get("num_statements", 0)),
            missing_lines=list(entry.get("missing_lines", [])),
        )
    return results


# ─── Gate ─────────────────────────────────────────────────────────────────────


@dataclass
class GateViolation:
    """One threshold that a file (or the project) failed."""

    scope: str
    check: str
    actual: float
    threshold: float

    def __str__(self) -> str:
        return f"{self.scope}: {self.check} {self.actual:.1f} vs threshold {self.threshold:.1f}"


@dataclass
class GateResult:
    """Outcome of a CI gate run."""

    root: str
    files: int = 0
    violations: list[GateViolation] = field(default_factory=list)
    measured: list[dict] = field(default_factory=list)
    note: str = ""

    @property
    def ok(self) -> bool:
        return not self.violations

    def to_dict(self) -> dict:
        return {
            "root": self.root,
            "files": self.files,
            "ok": self.ok,
            "note": self.note,
            "violations": [
                {
                    "scope": v.scope,
                    "check": v.check,
                    "actual": v.actual,
                    "threshold": v.threshold,
                }
                for v in self.violations
            ],
            "measured": self.measured,
        }

    def summary(self) -> str:
        lines = [
            f"gate: {self.root} — {self.files} file(s), "
            f"{'PASS' if self.ok else 'FAIL'}"
        ]
        if self.note:
            lines.append(f"  note: {self.note}")
        for violation in self.violations[:20]:
            lines.append(f"  {violation}")
        if len(self.violations) > 20:
            lines.append(f"  ... and {len(self.violations) - 20} more")
        return "\n".join(lines)


def _load_coverage_omit(start_dir: Path) -> list[str]:
    """Read ``[tool.coverage.run] omit`` patterns from the nearest pyproject.toml."""
    current = start_dir.resolve()
    if current.is_file():
        current = current.parent
    pyproject: Path | None = None
    for parent in (current, *current.parents):
        candidate = parent / "pyproject.toml"
        if candidate.is_file():
            pyproject = candidate
            break
    if pyproject is None:
        return []
    try:
        raw = pyproject.read_bytes()
    except OSError:
        return []

    data: dict | None = None
    try:
        import tomllib  # Python 3.11+

        data = tomllib.loads(raw.decode("utf-8"))
    except ModuleNotFoundError:
        try:
            import tomli

            data = tomli.loads(raw.decode("utf-8"))
        except ModuleNotFoundError:
            return []
    except (OSError, UnicodeDecodeError, ValueError):
        return []

    if not isinstance(data, dict):
        return []
    omit = data.get("tool", {}).get("coverage", {}).get("run", {}).get("omit", [])
    if isinstance(omit, str):
        return [omit]
    if isinstance(omit, list):
        return [str(p) for p in omit if isinstance(p, str)]
    return []


def _is_omitted(file_path: Path, patterns: list[str]) -> bool:
    """Return True if *file_path* matches any ``coverage.py`` omit glob pattern."""
    if not patterns:
        return False
    posix = file_path.as_posix()
    for pat in patterns:
        norm_pat = pat.replace("\\", "/")
        if fnmatch.fnmatch(posix, norm_pat):
            return True
        if norm_pat.startswith("*/") and fnmatch.fnmatch(posix, norm_pat[2:]):
            return True
    return False


def run_gate(
    root: str | Path,
    test_paths: list[str | Path] | None = None,
    min_coverage: float | None = None,
    max_high_findings: int | None = None,
    min_mutation: float | None = None,
    timeout: int = 300,
    mutation_runner=None,
) -> GateResult:
    """Check a project against thresholds and collect the violations.

    Every check is optional; only the ones given are enforced. Coverage needs
    ``test_paths``; mutation is slow, so it is only run when ``min_mutation`` is
    set. Findings come from the offline auditor and always run, because they cost
    nothing and catching a swallowed exception is worth the microseconds.
    """
    from lmtrust.heuristics import heuristic_audit

    root_path = Path(root).resolve()
    result = GateResult(root=str(root_path))
    if not root_path.exists():
        result.note = f"not found: {root_path}"
        result.violations.append(GateViolation(str(root_path), "exists", 0.0, 1.0))
        return result

    if root_path.is_file():
        files = [root_path]
    else:
        omit_patterns = _load_coverage_omit(root_path)
        files = sorted(
            p
            for p in root_path.rglob("*.py")
            if "__pycache__" not in p.parts and not _is_omitted(p, omit_patterns)
        )
    result.files = len(files)

    coverage_map: dict[str, CoverageResult] = {}
    if min_coverage is not None:
        if not test_paths:
            result.note = "coverage requested but no test paths given"
        else:
            scan_root = root_path if root_path.is_dir() else root_path.parent
            coverage_map = measure_project_coverage(scan_root, test_paths, timeout)
            if not coverage_map:
                result.note = "coverage could not be measured (is the coverage package installed?)"

    for file_path in files:
        try:
            source = file_path.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeDecodeError):
            continue

        entry: dict = {"file": str(file_path)}
        resolved = str(file_path.resolve())

        if min_coverage is not None:
            coverage = coverage_map.get(resolved)
            if coverage is None:
                entry["coverage"] = None
                result.violations.append(
                    GateViolation(str(file_path), "coverage(unmeasured)", 0.0, min_coverage)
                )
            else:
                entry["coverage"] = round(coverage.percent_covered, 2)
                if coverage.percent_covered < min_coverage:
                    result.violations.append(
                        GateViolation(
                            str(file_path), "coverage",
                            coverage.percent_covered, min_coverage,
                        )
                    )

        findings = heuristic_audit(source, str(file_path))
        high = [f for f in findings if f.severity == "HIGH"]
        entry["findings"] = len(findings)
        entry["high"] = len(high)
        if max_high_findings is not None and len(high) > max_high_findings:
            result.violations.append(
                GateViolation(
                    str(file_path), "high-findings", float(len(high)),
                    float(max_high_findings),
                )
            )

        if min_mutation is not None:
            runner = mutation_runner or measure_mutations
            # Use the tests the caller asked for. This used to pass the module's
            # own directory, so `gate --min-mutation` ran the wrong suite, failed
            # to collect anything, and reported nothing — a gate that says PASS
            # without measuring anything.
            tests_hint: str | list[str] = (
                [str(p) for p in test_paths] if test_paths else str(file_path.parent)
            )
            try:
                mutation = runner(file_path, tests_hint)
            except (RuntimeError, OSError) as exc:
                entry["mutation"] = None
                result.note = result.note or f"mutation unavailable: {exc}"[:200]
                result.violations.append(
                    GateViolation(str(file_path), "mutation(unmeasured)", 0.0, min_mutation)
                )
            else:
                if not mutation.ok:
                    # An unmeasured check must never count as a pass.
                    entry["mutation"] = None
                    result.violations.append(
                        GateViolation(str(file_path), "mutation(unmeasured)", 0.0, min_mutation)
                    )
                elif mutation.total == 0:
                    # No mutation sites: nothing to verify. Scoring it 0% would
                    # fail a file for having nothing in it (an empty __init__.py).
                    entry["mutation"] = None
                    result.note = result.note or "no mutable sites in some files"
                else:
                    score = mutation.kill_score * 100
                    entry["mutation"] = round(score, 2)
                    if score < min_mutation:
                        result.violations.append(
                            GateViolation(str(file_path), "mutation", score, min_mutation)
                        )

        result.measured.append(entry)

    return result


# ─── Mutation ─────────────────────────────────────────────────────────────────


def measure_mutations(
    source_path: str | Path,
    tests_dir: str | Path | list[str] = "tests/",
) -> MutationResult:
    """Run mutmut and return the mutation score and surviving mutant ids.

    Imported lazily so that ``measure`` keeps working when ``verify``'s optional
    tooling is absent — a missing mutmut is reported, not raised.
    """
    from lmtrust.verify import run_mutmut

    target: str | list[str]
    target = [str(p) for p in tests_dir] if isinstance(tests_dir, list) else str(tests_dir)
    try:
        result = run_mutmut(str(source_path), tests_dir=target)
    except (RuntimeError, OSError) as exc:
        return MutationResult(ok=False, error=str(exc)[:400])

    return MutationResult(
        killed=result.killed,
        survived=result.survived,
        timeout=result.timeout,
        skipped=result.skipped,
        survivors=list(result.survived_ids or []),
    )


# ─── Public entry points ──────────────────────────────────────────────────────


def measure_quality(
    source_path: str | Path,
    test_paths: list[str | Path],
    tests_dir: str | Path = "tests/",
    with_mutations: bool = False,
    mutation_runner=None,
    timeout: int = 180,
) -> QualityReport:
    """Measure both axes for one source file.

    Args:
        source_path: The module under measurement.
        test_paths: Test files (or directories) to execute.
        tests_dir: Directory handed to the mutation runner.
        with_mutations: Also run mutation testing (slow, needs mutmut).
        mutation_runner: Injectable replacement for :func:`measure_mutations`,
            for tests.
        timeout: Per-subprocess timeout in seconds.
    """
    src = Path(source_path)
    if src.is_dir():
        # Reading a directory raises IsADirectoryError, which the guard below
        # swallowed — the report then said "0 lines" instead of failing loudly.
        raise ValueError(f"{src} is a directory; pass a file or use measure_many()")
    report = QualityReport(source_file=str(src))

    if src.exists():
        try:
            size = source_size(src.read_text(encoding="utf-8-sig"))
        except (OSError, UnicodeDecodeError):
            size = {"lines": 0, "functions": 0, "classes": 0}
        report.lines = size["lines"]
        report.functions = size["functions"]
        report.classes = size["classes"]

    report.coverage = measure_coverage(src, test_paths, timeout=timeout)

    if with_mutations:
        runner = mutation_runner or measure_mutations
        report.mutation = runner(src, mutation_tests(test_paths, tests_dir))

    return report


def mutation_tests(
    test_paths: list[str | Path] | None, tests_dir: str | Path
) -> list[str] | str:
    """Which tests the mutation runner should use.

    `--tests-dir` is a default for callers that did not name their tests;
    `-T/--tests` is the real answer and wins when present. Ignoring it ran the
    whole suite for every mutant — minutes per file — and, worse, `gate
    --min-mutation` measured nothing at all.
    """
    if test_paths:
        return [str(path) for path in test_paths]
    return str(tests_dir)


def expand_sources(source_path: str | Path) -> list[Path]:
    """Expand a file or directory into the Python files worth measuring."""
    path = Path(source_path)
    if not path.is_dir():
        return [path]
    if not path.is_dir():
        return [path]
    omit_patterns = _load_coverage_omit(path)
    return sorted(
        f
        for f in path.rglob("*.py")
        if "__pycache__" not in f.parts
        and not f.name.startswith(".")
        and not _is_omitted(f, omit_patterns)
    )


def measure_many(
    source_path: str | Path,
    test_paths: list[str | Path],
    tests_dir: str | Path = "tests/",
    with_mutations: bool = False,
    mutation_runner=None,
    timeout: int = 180,
) -> list[QualityReport]:
    """Measure a file, or every ``.py`` file under a directory.

    ``audit`` and ``gate`` accept a directory; ``measure`` did not, so
    ``measure src/mypkg`` silently reported "0 lines" and no measurement.

    Coverage runs **once** for the whole set: ``measure_quality`` shells out per
    file, which re-runs the entire test suite for each one (33 files x 50s of
    tests is half an hour). Mutation testing stays per file, because a mutant can
    only be applied to one module at a time.
    """
    paths = expand_sources(source_path)
    if not paths:
        return []

    root = Path(source_path)
    project_root = root if root.is_dir() else root.parent
    coverage_by_file = measure_project_coverage(project_root, test_paths, timeout=timeout)

    reports: list[QualityReport] = []
    for path in paths:
        report = QualityReport(source_file=str(path))
        try:
            size = source_size(path.read_text(encoding="utf-8-sig"))
        except (OSError, UnicodeDecodeError):
            size = {"lines": 0, "functions": 0, "classes": 0}
        report.lines = size["lines"]
        report.functions = size["functions"]
        report.classes = size["classes"]

        coverage = _lookup_coverage(coverage_by_file, path)
        if coverage is None:
            coverage = CoverageResult(
                source_file=str(path),
                ok=False,
                error="the source file was never imported by the tests",
            )
        report.coverage = coverage

        if with_mutations:
            runner = mutation_runner or measure_mutations
            # The tests the caller named, not the --tests-dir default: `-T` is what
            # says which suite exercises this module.
            report.mutation = runner(path, mutation_tests(test_paths, tests_dir))

        reports.append(report)
    return reports


def _lookup_coverage(reported: dict[str, CoverageResult], path: Path) -> CoverageResult | None:
    """Find *path* in a project-wide coverage report, by absolute or bare name."""
    try:
        exact = reported.get(str(path.resolve()))
    except OSError:  # pragma: no cover - unresolvable path
        exact = None
    if exact is not None:
        return exact
    for resolved, result in reported.items():
        if Path(resolved).name == path.name:
            return result
    return None


def aggregate(reports: list[QualityReport]) -> dict:
    """Totals across many reports, weighted by statements and mutants."""
    statements = sum(
        r.coverage.num_statements for r in reports if r.coverage and r.coverage.ok
    )
    covered = sum(r.coverage.covered_lines for r in reports if r.coverage and r.coverage.ok)
    killed = sum(r.mutation.killed for r in reports if r.mutation and r.mutation.ok)
    mutants = sum(r.mutation.total for r in reports if r.mutation and r.mutation.ok)
    measured = sum(1 for r in reports if r.coverage and r.coverage.ok)
    return {
        "files": len(reports),
        "files_with_coverage": measured,
        "statements": statements,
        "covered_lines": covered,
        "coverage_percent": round(covered / statements * 100, 2) if statements else None,
        "mutants": mutants,
        "killed": killed,
        "kill_score": round(killed / mutants, 4) if mutants else None,
    }


def format_aggregate_report(reports: list[QualityReport]) -> str:
    """Terminal summary for a directory measurement."""
    totals = aggregate(reports)
    coverage = (
        f"{totals['coverage_percent']:.1f}% ({totals['covered_lines']}/"
        f"{totals['statements']} statements)"
        if totals["coverage_percent"] is not None
        else "not measured"
    )
    mutation = (
        f"{totals['kill_score'] * 100:.1f}% ({totals['killed']}/{totals['mutants']} mutants killed)"
        if totals["kill_score"] is not None
        else "not measured"
    )
    return "\n".join(
        [
            "══════════════════════════════════════════════════════════════════════════════",
            f"  LMTrust quality measurement — {totals['files']} file(s)",
            "══════════════════════════════════════════════════════════════════════════════",
            "",
            f"  Coverage : {coverage}",
            f"  Mutation : {mutation}",
        ]
    )


def format_quality_report(report: QualityReport) -> str:
    """Terminal rendering of a :class:`QualityReport`."""
    lines = [
        "══════════════════════════════════════════════════════════════════════════════",
        f"  LMTrust quality measurement — {Path(report.source_file).name}",
        f"  Size: {report.lines} lines, {report.functions} function(s), "
        f"{report.classes} class(es)",
        "══════════════════════════════════════════════════════════════════════════════",
        "",
        f"  Coverage : {report.coverage.summary() if report.coverage else 'not measured'}",
        f"  Mutation : {report.mutation.summary() if report.mutation else 'not measured'}",
        "",
        f"  Diagnosis: {report.diagnosis}",
    ]
    if report.coverage and report.coverage.ok and report.coverage.missing_lines:
        preview = ", ".join(str(n) for n in report.coverage.missing_lines[:20])
        more = " ..." if len(report.coverage.missing_lines) > 20 else ""
        lines.append(f"  Uncovered lines: {preview}{more}")
    if report.mutation and report.mutation.ok and report.mutation.survivors:
        lines.append(f"  Surviving mutants: {', '.join(report.mutation.survivors[:10])}")
    return "\n".join(lines)
