"""test_difftest_score.py — scoring differential-test artifacts per test function.

File-level scoring hides the signal: one broken test marks a whole generated file
broken and a real bug-revealing test inside it disappears. This scores each test
on its own, which is what turned "0 of 7 bugs" into "1 ORACLE, 31 probes".
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "benchmarks" / "difftest_score.py"

pytestmark = pytest.mark.skipif(not SCRIPT.exists(), reason="difftest_score.py missing")


def _load():
    name = "difftest_score_under_test"
    spec = importlib.util.spec_from_file_location(name, SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def mod():
    return _load()


def _make_case(tmp_path: Path, arm: str, buggy_log: str, fixed_log: str) -> Path:
    arm_dir = tmp_path / "proj-1" / arm
    arm_dir.mkdir(parents=True)
    (arm_dir / "test_x.py").write_text(
        "def test_alpha():\n    assert True\n"
        "\n"
        "def test_beta():\n    assert True\n"
        "\n"
        "def test_gamma():\n    assert True\n",
        encoding="utf-8",
    )
    (arm_dir / "pytest_buggy.txt").write_text(buggy_log, encoding="utf-8")
    (arm_dir / "pytest_fixed.txt").write_text(fixed_log, encoding="utf-8")
    return arm_dir


def test_oracle_when_it_fails_on_buggy_and_passes_on_fixed(mod, tmp_path):
    arm_dir = _make_case(
        tmp_path, "A",
        "FAILED test_x.py::test_alpha\n1 failed, 2 passed in 0.1s\n",
        "3 passed in 0.1s\n",
    )
    result = mod.score_arm(arm_dir, "proj", "1", "A")
    labels = {t.node_id.rsplit("::", 1)[-1]: t.label for t in result.tests}
    assert labels["test_alpha"] == "ORACLE"
    assert labels["test_beta"] == "VACUOUS"


def test_anti_oracle_when_it_locks_the_bug_in(mod, tmp_path):
    """Passes on buggy, fails on fixed: the test demands the defect."""
    arm_dir = _make_case(
        tmp_path, "B",
        "3 passed in 0.1s\n",
        "FAILED test_x.py::test_beta\n1 failed, 2 passed in 0.1s\n",
    )
    result = mod.score_arm(arm_dir, "proj", "1", "B")
    labels = {t.node_id.rsplit("::", 1)[-1]: t.label for t in result.tests}
    assert labels["test_beta"] == "ANTI-ORACLE"
    assert labels["test_alpha"] == "VACUOUS"


def test_broken_when_it_fails_on_both(mod, tmp_path):
    arm_dir = _make_case(
        tmp_path, "A",
        "FAILED test_x.py::test_gamma\n1 failed, 2 passed in 0.1s\n",
        "FAILED test_x.py::test_gamma\n1 failed, 2 passed in 0.1s\n",
    )
    result = mod.score_arm(arm_dir, "proj", "1", "A")
    labels = {t.node_id.rsplit("::", 1)[-1]: t.label for t in result.tests}
    assert labels["test_gamma"] == "BROKEN"


def test_collection_error_is_not_counted_as_a_detection(mod, tmp_path):
    """An ERROR means the test could not run, not that it caught the bug.

    Found in the real run: PySnooper-1 arm B showed "3 failed, 6 errors" on the
    buggy version and "1 failed, 8 passed" on the fixed one. Treating the six
    errors as failures produced eight phantom ORACLEs.
    """
    arm_dir = _make_case(
        tmp_path, "B",
        "FAILED test_x.py::test_alpha\n"
        "ERROR test_x.py::test_beta\n"
        "1 failed, 1 error, 1 passed in 0.1s\n",
        "3 passed in 0.1s\n",
    )
    result = mod.score_arm(arm_dir, "proj", "1", "B")
    labels = {t.node_id.rsplit("::", 1)[-1]: t.label for t in result.tests}
    assert labels["test_alpha"] == "ORACLE"
    assert labels["test_beta"] == "INCONCLUSIVE"
    assert result.counts["ORACLE"] == 1


def test_class_scoped_node_ids_are_matched_by_function_name(mod, tmp_path):
    """pytest reports Class::test_name; the test file lists test_name."""
    arm_dir = _make_case(
        tmp_path, "A",
        "FAILED test_x.py::TestBlindSpots::test_alpha\n1 failed, 2 passed in 0.1s\n",
        "3 passed in 0.1s\n",
    )
    result = mod.score_arm(arm_dir, "proj", "1", "A")
    assert result.counts["ORACLE"] == 1


def test_missing_log_is_reported_not_counted_as_pass(mod, tmp_path):
    arm_dir = tmp_path / "proj-1" / "A"
    arm_dir.mkdir(parents=True)
    (arm_dir / "test_x.py").write_text("def test_a():\n    pass\n", encoding="utf-8")
    result = mod.score_arm(arm_dir, "proj", "1", "A")
    assert result.tests == []
    assert result.note == "no log"


def test_empty_arm_is_not_scored(mod, tmp_path):
    arm_dir = tmp_path / "proj-1" / "A"
    arm_dir.mkdir(parents=True)
    result = mod.score_arm(arm_dir, "proj", "1", "A")
    assert result.tests == []
    assert "no generated tests" in result.note


def test_counts_and_conclusiveness(mod):
    result = mod.ArmResult(project="p", bug="1", arm="A")
    result.tests = [
        mod.TestOutcome("a", "fail", "pass"),
        mod.TestOutcome("b", "pass", "fail"),
        mod.TestOutcome("c", "pass", "pass"),
    ]
    assert result.counts["ORACLE"] == 1
    assert result.counts["ANTI-ORACLE"] == 1
    assert result.counts["VACUOUS"] == 1
    assert result.conclusive is True
