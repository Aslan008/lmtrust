"""test_mutation.py — the built-in mutation engine for Windows.

`mutmut` 3.x refuses to run natively on Windows, so `verify`, `measure
--mutations` and `gate --min-mutation` were all dead there — and worse, reported
an empty result as a 0.0% kill score, which reads as "your tests are terrible".
These tests pin the replacement engine.
"""

from __future__ import annotations

import json

import pytest

import lmtrust.mutation as mutation_module
from lmtrust.mutation import (
    Mutation,
    MutationReport,
    generate_mutants,
    recover_stale_backup,
    repair_interrupted_runs,
    run_mutations,
)

SOURCE = '''def classify(n):
    """Return a label for n."""
    if n > 10:
        return "big"
    if n == 0:
        return "zero"
    return "small"


def double(n):
    flag = True
    if flag:
        return n * 2
    return 0
'''


# ── mutant generation ──────────────────────────────────────────────────────


def test_comparisons_are_mutated():
    operators = {m.operator for m in generate_mutants(SOURCE, "m.py")}
    assert "compare Gt->>=" in operators
    assert "compare Eq->!=" in operators


def test_arithmetic_is_mutated():
    mutants = generate_mutants(SOURCE, "m.py")
    assert any(m.operator.startswith("binop Mult") for m in mutants)


def test_booleans_are_mutated():
    mutants = generate_mutants(SOURCE, "m.py")
    assert any("constant bool" in m.operator for m in mutants)


def test_constants_are_mutated():
    mutants = generate_mutants(SOURCE, "m.py")
    numbers = [m for m in mutants if "constant number" in m.operator]
    assert numbers, "numeric constants must produce mutants"
    assert all(m.mutated != m.original for m in numbers)


def test_docstrings_are_not_mutated():
    """No behaviour depends on a docstring, so such a mutant cannot be caught.

    Reported survivors that a test could never kill are noise: on lmtrust's own
    polish.py, 48 of 61 "surviving mutants" were string constants, mostly
    docstrings.
    """
    source = '''"""Module docstring."""


def f(a):
    """Function docstring."""
    return a + 1
'''
    mutants = generate_mutants(source, "m.py")
    originals = [m.original for m in mutants]
    assert not any("docstring" in text for text in originals), originals
    # Real code is still mutated.
    assert any(m.operator.startswith("binop") for m in mutants)


def test_a_real_string_constant_is_still_mutated():
    source = 'def f():\n    """Doc."""\n    return "markdown"\n'
    mutants = generate_mutants(source, "m.py")
    strings = [m for m in mutants if "constant string" in m.operator]
    assert len(strings) == 1
    assert strings[0].original == repr("markdown")


def test_a_bom_does_not_produce_zero_mutants():
    """Windows editors write BOMs; ast.parse rejects them and silently found 0."""
    assert generate_mutants("\ufeff" + SOURCE, "m.py")


def test_every_mutant_differs_from_the_original():
    for mutant in generate_mutants(SOURCE, "m.py"):
        assert mutant.mutated != mutant.original
        assert mutant.line >= 1


def test_mutants_have_unique_ids():
    mutants = generate_mutants(SOURCE, "m.py")
    assert len({m.mutant_id for m in mutants}) == len(mutants)


def test_unparseable_source_yields_no_mutants():
    assert generate_mutants("def broken(:\n", "m.py") == []


def test_empty_source_yields_no_mutants():
    assert generate_mutants("", "m.py") == []


def test_mutation_serialises():
    mutant = Mutation(index=0, line=3, column=4, operator="compare", original="a > b", mutated="a >= b")
    payload = json.loads(json.dumps(mutant.to_dict()))
    assert payload["line"] == 3
    assert payload["mutated"] == "a >= b"


# ── report ─────────────────────────────────────────────────────────────────


def test_report_kill_score_ignores_nothing_measured():
    assert MutationReport(module="m.py").kill_score == 0.0


def test_report_counts_timeouts_in_the_denominator():
    report = MutationReport(module="m.py", total=4, killed=2, survived=1, timeout=1)
    assert report.kill_score == pytest.approx(0.5)


def test_report_summary_reports_failure_clearly():
    report = MutationReport(module="m.py", ok=False, error="pytest is not installed")
    assert "unavailable" in report.summary()
    assert "pytest is not installed" in report.summary()


# ── running against a real project (subprocess, but tiny) ──────────────────


@pytest.fixture
def project(tmp_path, monkeypatch):
    # Run as a user would: from the project root. The engine runs pytest from the
    # caller's directory so the project's own pytest configuration applies.
    monkeypatch.chdir(tmp_path)
    src = tmp_path / "calc.py"
    tests = tmp_path / "tests"
    tests.mkdir()
    src.write_text(
        "def add(a, b):\n    return a + b\n"
        "\n"
        "def mul(a, b):\n    return a * b\n",
        encoding="utf-8",
    )
    (tests / "test_calc.py").write_text(
        "import sys\n"
        "from pathlib import Path\n"
        "sys.path.insert(0, str(Path(__file__).parent.parent))\n"
        "from calc import add, mul\n"
        "\n"
        "def test_add():\n    assert add(1, 2) == 3\n"
        "\n"
        "def test_mul():\n    assert mul(2, 3) == 6\n",
        encoding="utf-8",
    )
    return src, tests


def test_run_mutates_kills_when_the_tests_cover_the_code(project):
    src, tests = project
    report = run_mutations(src, [tests], timeout=120)
    assert report.ok, report.error
    assert report.total > 0
    assert report.killed == report.total
    assert report.survivors == []


def test_the_file_is_restored_afterwards(project):
    src, tests = project
    before = src.read_bytes()
    run_mutations(src, [tests], timeout=120)
    assert src.read_bytes() == before, "a mutation run must never leave the file edited"


def test_survivors_are_found_when_a_function_is_untested(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    src = tmp_path / "calc.py"
    tests = tmp_path / "tests"
    tests.mkdir()
    src.write_text(
        "def add(a, b):\n    return a + b\n"
        "\n"
        "def mul(a, b):\n    return a * b\n",
        encoding="utf-8",
    )
    (tests / "test_calc.py").write_text(
        "import sys\n"
        "from pathlib import Path\n"
        "sys.path.insert(0, str(Path(__file__).parent.parent))\n"
        "from calc import add\n"
        "\n"
        "def test_add():\n    assert add(1, 2) == 3\n",
        encoding="utf-8",
    )
    report = run_mutations(src, [tests], timeout=120)
    assert report.ok, report.error
    assert report.survived >= 1, "the untested mul() mutation must survive"


def test_a_failing_baseline_is_reported_not_scored(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    src = tmp_path / "calc.py"
    tests = tmp_path / "tests"
    tests.mkdir()
    src.write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    (tests / "test_calc.py").write_text(
        "import sys\n"
        "from pathlib import Path\n"
        "sys.path.insert(0, str(Path(__file__).parent.parent))\n"
        "from calc import add\n"
        "\n"
        "def test_add():\n    assert add(1, 2) == 99\n",
        encoding="utf-8",
    )
    report = run_mutations(src, [tests], timeout=120)
    assert report.ok is False
    assert "fails on the unmutated code" in report.error


def test_missing_module_is_reported(tmp_path):
    report = run_mutations(tmp_path / "nope.py", [tmp_path], timeout=30)
    assert report.ok is False
    assert "not found" in report.error


def test_no_tests_given_is_reported(project):
    src, _tests = project
    report = run_mutations(src, [], timeout=30)
    assert report.ok is False
    assert "no test paths" in report.error


def test_max_mutants_caps_the_run(project):
    src, tests = project
    report = run_mutations(src, [tests], timeout=120, max_mutants=1)
    assert report.total == 1


# ── stale bytecode ─────────────────────────────────────────────────────────


def _precompiled_project(tmp_path, iterations: int = 3):
    """A module where two mutants of the SAME length are applied back to back.

    Python validates a .pyc by source size plus mtime in whole seconds, so a
    same-length rewrite within one second used to make the interpreter run the
    previous mutant. The effect was a mutant in the untested `mul()` reported as
    killed because cached bytecode still carried the `add()` mutation.
    """
    import py_compile

    src = tmp_path / "calc.py"
    tests = tmp_path / "tests"
    tests.mkdir()
    src.write_text(
        "def add(a, b):\n    return a + b\n\ndef mul(a, b):\n    return a * b\n",
        encoding="utf-8",
    )
    (tests / "test_calc.py").write_text(
        "import sys\n"
        "from pathlib import Path\n"
        "sys.path.insert(0, str(Path(__file__).parent.parent))\n"
        "from calc import add\n"
        "\n"
        "def test_add():\n    assert add(1, 2) == 3\n",
        encoding="utf-8",
    )
    # Simulate a real project: a warm __pycache__ next to the module.
    py_compile.compile(str(src), doraise=True)
    return src, tests


def test_same_length_mutants_are_not_confused_by_cached_bytecode(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    src, tests = _precompiled_project(tmp_path)
    for attempt in range(3):
        report = run_mutations(src, [tests], timeout=120)
        assert report.ok, report.error
        assert report.total == 4, f"attempt {attempt}: unexpected mutant count"
        # Only add() is tested, so exactly the two add() mutants must die.
        assert report.killed == 2, (
            f"attempt {attempt}: stale bytecode made untested mutants look killed "
            f"(killed={report.killed}, survived={report.survived})"
        )
        assert report.survived == 2, f"attempt {attempt}"


def test_relative_test_paths_resolve_against_the_callers_directory(tmp_path, monkeypatch):
    """Regression: a relative --tests-dir was looked up inside the package folder.

    Running the engine from a project root with `--tests-dir tests` used to pass
    "tests" straight to pytest while cwd was the module's own directory, so
    pytest exited 4 and the user was told their suite was failing.
    """
    (tmp_path / "src" / "pkg").mkdir(parents=True)
    (tmp_path / "tests").mkdir()
    (tmp_path / "src" / "pkg" / "calc.py").write_text(
        "def add(a, b):\n    return a + b\n", encoding="utf-8"
    )
    (tmp_path / "tests" / "test_calc.py").write_text(
        "import sys\n"
        "from pathlib import Path\n"
        "sys.path.insert(0, str(Path(__file__).parent.parent / 'src' / 'pkg'))\n"
        "from calc import add\n"
        "\n"
        "def test_add():\n    assert add(1, 2) == 3\n",
        encoding="utf-8",
    )

    monkeypatch.chdir(tmp_path)
    report = run_mutations("src/pkg/calc.py", ["tests"], timeout=120)

    assert report.ok, report.error
    assert report.total > 0
    assert report.killed >= 1


def test_a_missing_test_path_is_not_reported_as_a_failing_suite(tmp_path, monkeypatch):
    """pytest exit 4 means "cannot run that", not "your tests fail"."""
    source = tmp_path / "calc.py"
    source.write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    report = run_mutations(source, ["no_such_tests"], timeout=120)

    assert report.ok is False
    assert "fails on the unmutated code" not in report.error
    assert "could not run" in report.error or "no tests" in report.error


def test_a_backup_is_written_and_removed_around_a_run(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    src, tests = _precompiled_project(tmp_path)
    backup = src.with_name(src.name + ".lmtrust.bak")
    seen = {}

    real_apply = mutation_module._apply

    def observing_apply(source, mutant):
        seen["backup_exists"] = backup.exists()
        return real_apply(source, mutant)

    monkeypatch.setattr(mutation_module, "_apply", observing_apply)
    run_mutations(src, [tests], timeout=120)

    assert seen.get("backup_exists") is True, "a backup must exist while mutants are being written"
    assert not backup.exists(), "the backup must be removed after a clean run"


def test_a_killed_run_is_repaired_by_the_next_one(tmp_path, monkeypatch):
    """`finally` never runs on SIGKILL; the sidecar is the recovery path.

    This happened twice while building the engine: a hard-killed process left a
    mutant in the source file.
    """
    monkeypatch.chdir(tmp_path)
    src, _tests = _precompiled_project(tmp_path)
    original = src.read_bytes()
    backup = src.with_name(src.name + ".lmtrust.bak")

    # Simulate the aftermath of a kill: file mutated, backup still on disk.
    src.write_text("def add(a, b):\n    return a - b\n", encoding="utf-8")
    backup.write_bytes(original)

    assert recover_stale_backup(src) is True
    assert src.read_bytes() == original
    assert not backup.exists()


def test_recovery_is_a_no_op_without_a_backup(tmp_path):
    module = tmp_path / "mod.py"
    module.write_text("x = 1\n", encoding="utf-8")
    assert recover_stale_backup(module) is False
    assert module.read_text(encoding="utf-8") == "x = 1\n"


def test_a_run_reports_that_it_repaired_a_previous_crash(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    src, tests = _precompiled_project(tmp_path)
    original = src.read_bytes()
    src.write_text("def add(a, b):\n    return a - b\n", encoding="utf-8")
    src.with_name(src.name + ".lmtrust.bak").write_bytes(original)

    report = run_mutations(src, [tests], timeout=120)

    assert "restored the module" in report.note
    assert src.read_bytes() == original


def test_repair_restores_a_sidecar_left_by_a_killed_run(tmp_path):
    """Nothing reads a backup unless something walks the tree looking for one.

    A 300-second timeout killed `gate --min-mutation` mid-mutant and doubled the
    blank lines of src/lmtrust/__init__.py; 16 tests then failed against it while
    the correct bytes sat in the sidecar.
    """
    module = tmp_path / "mod.py"
    pristine = "def f():\n    return 1\n"
    module.write_text("def f(: broken\n", encoding="utf-8")
    (tmp_path / "mod.py.lmtrust.bak").write_text(pristine, encoding="utf-8")

    repaired = repair_interrupted_runs(tmp_path)

    assert repaired == [module]
    assert module.read_text(encoding="utf-8") == pristine
    assert not (tmp_path / "mod.py.lmtrust.bak").exists()


def test_repair_ignores_noise_directories(tmp_path):
    noisy = tmp_path / ".git"
    noisy.mkdir()
    (noisy / "mod.py").write_text("x = 1\n", encoding="utf-8")
    (noisy / "mod.py.lmtrust.bak").write_text("original\n", encoding="utf-8")

    assert repair_interrupted_runs(tmp_path) == []
    assert (noisy / "mod.py.lmtrust.bak").exists()


def test_repair_is_quiet_when_there_is_nothing_to_do(tmp_path):
    (tmp_path / "mod.py").write_text("x = 1\n", encoding="utf-8")
    assert repair_interrupted_runs(tmp_path) == []


def test_repair_walks_nested_packages(tmp_path):
    nested = tmp_path / "pkg" / "inner"
    nested.mkdir(parents=True)
    (nested / "mod.py").write_text("broken(\n", encoding="utf-8")
    (nested / "mod.py.lmtrust.bak").write_text("def g():\n    return 2\n", encoding="utf-8")

    assert len(repair_interrupted_runs(tmp_path)) == 1
    assert "return 2" in (nested / "mod.py").read_text(encoding="utf-8")


def test_mutation_run_leaves_no_bytecode_built_from_a_mutant(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    src, tests = _precompiled_project(tmp_path)
    run_mutations(src, [tests], timeout=120)
    cache = src.parent / "__pycache__"
    stale = list(cache.glob(f"{src.stem}.*.pyc")) if cache.is_dir() else []
    assert stale == [], f"bytecode survived the run: {stale}"
