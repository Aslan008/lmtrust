"""tests/dogfood/run_all_mutations.py — Runs exhaustive mutation testing on LMTrust modules.

Generates and tests AST mutations across all core modules in src/lmtrust/.
Outputs individual and aggregated Mutation Kill Scores.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

from tests.dogfood.mutation_runner import run_mutation_test, MutationReport


MODULES_TO_TEST: list[dict] = [
    {
        "module": "src/lmtrust/cache.py",
        "tests": ["tests/test_cache.py", "tests/test_blind_spots_cache.py", "tests/dogfood/test_dogfood_mutations_kill.py"],
    },
    {
        "module": "src/lmtrust/map.py",
        "tests": ["tests/test_map.py", "tests/test_blind_spots_map.py", "tests/dogfood/test_map.py", "tests/dogfood/test_dogfood_mutations_kill.py"],
    },
    {
        "module": "src/lmtrust/report.py",
        "tests": ["tests/test_report.py", "tests/test_blind_spots_report.py", "tests/dogfood/test_report.py", "tests/dogfood/test_dogfood_mutations_kill.py"],
    },
    {
        "module": "src/lmtrust/scaffold.py",
        "tests": ["tests/test_scaffold.py", "tests/test_blind_spots_scaffold.py", "tests/dogfood/test_scaffold.py", "tests/dogfood/test_dogfood_mutations_kill.py"],
    },
    {
        "module": "src/lmtrust/sandbox.py",
        "tests": ["tests/test_sandbox.py", "tests/test_blind_spots_sandbox.py"],
    },
    {
        "module": "src/lmtrust/diff.py",
        "tests": ["tests/test_diff.py", "tests/dogfood/test_dogfood_diff_deep.py"],
    },
    {
        "module": "src/lmtrust/profile.py",
        "tests": ["tests/test_csharp_profile.py", "tests/dogfood/test_dogfood_python_profile.py"],
    },
    {
        "module": "src/lmtrust/profiles/python.py",
        "tests": ["tests/dogfood/test_dogfood_python_profile.py"],
    },
    {
        "module": "src/lmtrust/coverage.py",
        "tests": ["tests/test_coverage.py", "tests/test_blind_spots_coverage.py", "tests/test_granular_coverage.py", "tests/dogfood/test_coverage.py"],
        "max_mutants": 50,
    },
    {
        "module": "src/lmtrust/verify.py",
        "tests": ["tests/test_verify.py", "tests/test_blind_spots_verify.py", "tests/dogfood/test_verify.py", "tests/dogfood/test_dogfood_mutations_kill.py"],
        "max_mutants": 40,
    },
    {
        "module": "src/lmtrust/analyze.py",
        "tests": ["tests/test_analyze.py", "tests/test_blind_spots_analyze.py", "tests/dogfood/test_analyze.py"],
        "max_mutants": 40,
    },
    {
        "module": "src/lmtrust/cli.py",
        "tests": ["tests/test_cli.py", "tests/test_blind_spots_cli.py", "tests/dogfood/test_dogfood_cli_deep.py"],
        "max_mutants": 50,
    },
]


def run_all(max_mutants_per_module: int | None = None) -> list[MutationReport]:
    print("=" * 70)
    print("🚀 LMTrust Self-Mutation Testing (Dogfooding on LMTrust Codebase)")
    print("=" * 70)

    reports: list[MutationReport] = []
    t_start = time.time()

    for item in MODULES_TO_TEST:
        mod_path = item["module"]
        test_files = item["tests"]
        max_m = item.get("max_mutants", max_mutants_per_module)

        print(f"\n▶ Testing module: {mod_path} ...")
        rep = run_mutation_test(
            mod_path,
            test_files,
            timeout_s=15.0,
            max_mutants=max_m,
            verbose=False,
        )
        reports.append(rep)
        print(f"  ✓ {rep.summary()}")

    total_mutants = sum(r.total for r in reports)
    total_killed = sum(r.killed for r in reports)
    total_survived = sum(r.survived for r in reports)
    total_timeout = sum(r.timeout for r in reports)
    overall_score = (
        (total_killed + total_timeout) / (total_killed + total_survived + total_timeout)
        if (total_killed + total_survived + total_timeout) > 0
        else 0.0
    )

    print("\n" + "=" * 70)
    print(f"🏆 OVERALL MUTATION SCORE: {overall_score * 100:.1f}%")
    print(
        f"Total Mutants: {total_mutants} | Killed: {total_killed} | "
        f"Survived: {total_survived} | Timeout: {total_timeout}"
    )
    print(f"Total Duration: {time.time() - t_start:.1f}s")
    print("=" * 70)

    return reports


if __name__ == "__main__":
    run_all()
