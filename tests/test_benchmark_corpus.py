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


def _load_scan_module():
    """Import benchmarks/scan_external.py without making benchmarks a package."""
    import importlib.util

    path = ROOT / "benchmarks" / "scan_external.py"
    spec = importlib.util.spec_from_file_location("scan_external_under_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.skipif(
    not (ROOT / "benchmarks" / "scan_external.py").exists(),
    reason="scan_external.py is not present",
)
def test_scan_skips_a_nested_virtualenv(tmp_path):
    """Vendored code must not be measured as if it were the project's own."""
    scan = _load_scan_module()
    project = tmp_path / "proj"
    (project / "pkg").mkdir(parents=True)
    (project / "pkg" / "mod.py").write_text(
        "def f(x):\n    assert x > 0\n", encoding="utf-8"
    )
    vendored = project / ".venv" / "lib" / "site-packages" / "dep"
    vendored.mkdir(parents=True)
    (vendored / "dep.py").write_text(
        "def g(x):\n    assert x > 0\n", encoding="utf-8"
    )

    result = scan.scan_path(project)

    assert result["files"] == 1
    assert result["findings"] == 1


@pytest.mark.skipif(
    not (ROOT / "benchmarks" / "scan_external.py").exists(),
    reason="scan_external.py is not present",
)
def test_scanning_an_installed_package_is_not_skipped(tmp_path):
    """Regression: the root of an installed package sits under site-packages.

    Testing absolute path parts skipped every file in it, so the package scan
    silently reported zero files.
    """
    scan = _load_scan_module()
    root = tmp_path / "site-packages" / "somepkg"
    root.mkdir(parents=True)
    (root / "mod.py").write_text("def f(x):\n    assert x > 0\n", encoding="utf-8")

    result = scan.scan_path(root)

    assert result["files"] == 1
    assert result["findings"] == 1


@pytest.mark.skipif(
    not (ROOT / "benchmarks" / "scan_external.py").exists(),
    reason="scan_external.py is not present",
)
def test_exclude_keeps_caches_out_of_the_measurement(tmp_path):
    scan = _load_scan_module()
    project = tmp_path / "proj"
    (project / "pkg").mkdir(parents=True)
    (project / "pkg" / "mod.py").write_text(
        "def f(x):\n    assert x > 0\n", encoding="utf-8"
    )
    cache = project / "scratch" / "uvcache" / "dateutil"
    cache.mkdir(parents=True)
    (cache / "tz.py").write_text("def g(x=[]):\n    return x\n", encoding="utf-8")

    assert scan.scan_path(project)["files"] == 2
    assert scan.scan_path(project, ["scratch"])["files"] == 1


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
