"""benchmarks/difftest_score.py — re-score differential-test artifacts per test.

The differential experiment generates a whole file of tests per bug and runs it
against the buggy and the fixed source. Scoring at file level is wrong: one
broken test marks the file broken and a genuine bug-revealing test inside it is
lost. This scores every test function on its own.

Classification of one test:
    ORACLE      fails on buggy, passes on fixed   -> it reveals the defect
    ANTI-ORACLE passes on buggy, fails on fixed   -> it enshrines the defect
    BROKEN      fails on both                     -> it asserts nothing useful
    VACUOUS     passes on both                    -> it does not touch the defect

Expected artifact layout (written by benchmarks/difftest.py):
    <root>/<project>-<bug>/<arm>/test_*.py
    <root>/<project>-<bug>/<arm>/pytest_buggy.txt
    <root>/<project>-<bug>/<arm>/pytest_fixed.txt

Usage:
    python benchmarks/difftest_score.py
    python benchmarks/difftest_score.py --root .argent/difftest --json out.json
"""

from __future__ import annotations

import argparse
import ast
import json
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_ROOT = Path(".argent/difftest")

# 'A' is the product prompt; 'A_legacy' is the same pipeline with the
# pre-3775d94 prompt, so the prompt effect can be separated from the
# environment effect. 'B' is the naive baseline.
KNOWN_ARMS = ("A", "A_legacy", "A_current", "A_expect", "B")

# pytest -q prints failing tests individually; passing ones only in the summary.
_FAILED_RE = re.compile(r"^FAILED\s+(\S+)", re.MULTILINE)
_ERROR_RE = re.compile(r"^ERROR\s+(\S+)", re.MULTILINE)
_SUMMARY_RE = re.compile(r"(\d+) (passed|failed|error|errors)")


@dataclass
class TestOutcome:
    node_id: str
    buggy: str = "unknown"
    fixed: str = "unknown"

    @property
    def label(self) -> str:
        # An ERROR is not a failed assertion: the test could not run at all
        # (fixture or import problem). Counting it as "fails on buggy" turns a
        # broken environment into phantom ORACLEs — observed as 8 false oracles
        # in the first version of this scorer.
        if "error" in (self.buggy, self.fixed):
            return "INCONCLUSIVE"
        if self.buggy == "fail" and self.fixed == "pass":
            return "ORACLE"
        if self.buggy == "pass" and self.fixed == "fail":
            return "ANTI-ORACLE"
        if self.buggy == "fail" and self.fixed == "fail":
            return "BROKEN"
        if self.buggy == "pass" and self.fixed == "pass":
            return "VACUOUS"
        return "INCONCLUSIVE"


@dataclass
class ArmResult:
    project: str
    bug: str
    arm: str
    tests: list[TestOutcome] = field(default_factory=list)
    note: str = ""

    @property
    def counts(self) -> Counter[str]:
        return Counter(t.label for t in self.tests)

    @property
    def conclusive(self) -> bool:
        return bool(self.tests)


def _test_functions(test_file: Path) -> list[str]:
    """Return the node-id-ish names of every test function in *test_file*."""
    try:
        tree = ast.parse(test_file.read_text(encoding="utf-8"))
    except (OSError, SyntaxError, UnicodeDecodeError):
        return []
    names: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith(
            "test"
        ):
            names.append(node.name)
    return names


def _status_map(log_path: Path, names: list[str]) -> tuple[dict[str, str], str]:
    """Map each test name to pass/fail using a pytest -q log."""
    if not log_path.exists():
        return {}, "no log"
    text = log_path.read_text(encoding="utf-8", errors="replace")

    if "error" in text.lower() and not names:
        return {}, "collection error"

    failed: set[str] = set()
    for match in _FAILED_RE.finditer(text):
        node = match.group(1)
        failed.add(node.rsplit("::", 1)[-1])
    errored: set[str] = set()
    for match in _ERROR_RE.finditer(text):
        node = match.group(1)
        errored.add(node.rsplit("::", 1)[-1])

    totals = {kind: int(count) for count, kind in _SUMMARY_RE.findall(text)}
    if not totals and "no tests ran" in text:
        return {}, "no tests collected"

    status: dict[str, str] = {}
    for name in names:
        if name in errored:
            status[name] = "error"
        elif name in failed:
            status[name] = "fail"
        else:
            status[name] = "pass"
    return status, ""


def score_arm(directory: Path, project: str, bug: str, arm: str) -> ArmResult:
    result = ArmResult(project=project, bug=bug, arm=arm)
    test_files = sorted(directory.glob("test_*.py"))
    if not test_files:
        result.note = "no generated tests"
        return result

    for test_file in test_files:
        names = _test_functions(test_file)
        if not names:
            result.note = result.note or "no test functions parsed"
            continue
        buggy_map, buggy_note = _status_map(directory / "pytest_buggy.txt", names)
        fixed_map, fixed_note = _status_map(directory / "pytest_fixed.txt", names)
        if not buggy_map or not fixed_map:
            result.note = result.note or buggy_note or fixed_note or "unreadable log"
            continue
        for name in names:
            result.tests.append(
                TestOutcome(
                    node_id=f"{test_file.name}::{name}",
                    buggy=buggy_map.get(name, "unknown"),
                    fixed=fixed_map.get(name, "unknown"),
                )
            )
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=str(DEFAULT_ROOT))
    parser.add_argument("--json", dest="json_path", default=None)
    args = parser.parse_args(argv)

    root = Path(args.root)
    if not root.exists():
        print(f"no artifacts at {root}")
        return 0

    results: list[ArmResult] = []
    for case_dir in sorted(root.iterdir()):
        if not case_dir.is_dir() or case_dir.name in {"cache", "repos"}:
            continue
        project, _, bug = case_dir.name.rpartition("-")
        for arm_dir in sorted(case_dir.iterdir()):
            if arm_dir.is_dir() and arm_dir.name in KNOWN_ARMS:
                results.append(score_arm(arm_dir, project, bug, arm_dir.name))

    if not results:
        print(f"no A/B arm directories under {root}")
        return 0

    print(f"{'case':<22}{'arm':>4}{'ORACLE':>8}{'ANTI':>6}{'BROKEN':>8}{'VACUOUS':>9}{'INCONC':>8}")
    print("-" * 65)
    for result in results:
        counts = result.counts
        print(
            f"{result.project + '-' + result.bug:<22}{result.arm:>4}"
            f"{counts['ORACLE']:>8}{counts['ANTI-ORACLE']:>6}"
            f"{counts['BROKEN']:>8}{counts['VACUOUS']:>9}"
            f"{counts['INCONCLUSIVE']:>8}"
            + (f"   [{result.note}]" if result.note else "")
        )

    labels = {
        "A": "A = lmtrust generate (current prompt)",
        "A_current": "A = lmtrust generate (current prompt)",
        "A_legacy": "A_legacy = lmtrust generate (LEGACY prompt)",
        "A_expect": "A_expect = lmtrust generate + project expectations",
        "B": "B = naive prompt",
    }

    print()
    arm_names = [a for a in KNOWN_ARMS if any(r.arm == a for r in results)]
    for arm in arm_names:
        arm_results = [r for r in results if r.arm == arm]
        totals: Counter[str] = Counter()
        for result in arm_results:
            totals.update(result.counts)
        tests = sum(totals.values())
        label = labels.get(arm, arm)
        if tests == 0:
            print(f"{label}: no scorable tests ({len(arm_results)} case dirs)")
            continue
        print(
            f"{label}: {tests} test(s) across {len(arm_results)} case dir(s) — "
            f"ORACLE {totals['ORACLE']}, ANTI {totals['ANTI-ORACLE']}, "
            f"BROKEN {totals['BROKEN']}, VACUOUS {totals['VACUOUS']}"
        )

    if args.json_path:
        out = Path(args.json_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(
            json.dumps(
                [
                    {
                        "project": r.project,
                        "bug": r.bug,
                        "arm": r.arm,
                        "note": r.note,
                        "counts": dict(r.counts),
                        "tests": [
                            {"id": t.node_id, "buggy": t.buggy, "fixed": t.fixed, "label": t.label}
                            for t in r.tests
                        ],
                    }
                    for r in results
                ],
                indent=2,
            ),
            encoding="utf-8",
        )
        print(f"\nreport written to {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
