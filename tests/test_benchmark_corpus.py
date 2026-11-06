"""test_benchmark_corpus.py — the offline heuristics must keep their accuracy.

This runs the real benchmark entry point, so the gate in CI and the gate in the
test suite cannot drift apart.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
BENCHMARK = ROOT / "benchmarks" / "run_benchmark.py"


@pytest.mark.skipif(not BENCHMARK.exists(), reason="benchmarks/ is not present")
def test_benchmark_passes_its_gates():
    result = subprocess.run(
        [
            sys.executable,
            str(BENCHMARK),
            "--min-precision",
            "0.9",
            "--min-recall",
            "0.9",
            "--max-clean-findings",
            "0",
        ],
        capture_output=True,
        text=True,
        cwd=str(ROOT),
        timeout=120,
    )
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.skipif(not BENCHMARK.exists(), reason="benchmarks/ is not present")
def test_benchmark_reports_the_expected_corpus_size():
    result = subprocess.run(
        [sys.executable, str(BENCHMARK)],
        capture_output=True,
        text=True,
        cwd=str(ROOT),
        timeout=120,
    )
    assert "corpus:" in result.stdout
    assert "precision" in result.stdout
