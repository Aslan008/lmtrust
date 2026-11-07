"""test_audit_paths.py — directory audits, empty reports and SARIF de-duplication.

The single-file audit was well covered; what was not is everything that happens
when `audit` is pointed at a *directory* — which is how the README and `gate`
invoke it. Those paths decide which files are even looked at, and whether an
unreadable file is skipped or aborts the whole run.
"""

from __future__ import annotations

import json

import pytest

import lmtrust.audit as audit_module
from lmtrust.audit import (
    format_audit_terminal,
    format_combined_sarif,
    run_audit,
    write_audit_report,
)

DIRTY = "def f():\n    return eval(input())\n"
CLEAN = "def add(a, b):\n    return a + b\n"


@pytest.fixture
def tree(tmp_path):
    """A directory with a mix of things that should and should not be audited."""
    (tmp_path / "dirty.py").write_text(DIRTY, encoding="utf-8")
    (tmp_path / "clean.py").write_text(CLEAN, encoding="utf-8")
    (tmp_path / "notes.txt").write_text("ignore me", encoding="utf-8")

    nested = tmp_path / "pkg"
    nested.mkdir()
    (nested / "inner.py").write_text(DIRTY, encoding="utf-8")

    hidden = tmp_path / ".hidden"
    hidden.mkdir()
    (hidden / "secret.py").write_text(DIRTY, encoding="utf-8")

    cache = tmp_path / "__pycache__"
    cache.mkdir()
    (cache / "cached.py").write_text(DIRTY, encoding="utf-8")
    return tmp_path


# ── run_audit: targeting ───────────────────────────────────────────────────


def test_missing_target_raises_rather_than_reporting_zero(tmp_path):
    with pytest.raises(FileNotFoundError, match="Target path not found"):
        run_audit(tmp_path / "nope.py")


def test_directory_audit_returns_one_result_per_python_file(tree, ):
    results = run_audit(tree, offline=True, recursive=False)
    names = sorted(result.source_file.replace("\\", "/").rsplit("/", 1)[-1] for result in results)
    # Top level only, and notes.txt is not source.
    assert names == ["clean.py", "dirty.py"]


def test_directory_audit_recurses_when_asked(tree):
    results = run_audit(tree, offline=True, recursive=True)
    names = [r.source_file.replace("\\", "/").rsplit("/", 1)[-1] for r in results]
    assert "inner.py" in names


def test_directory_audit_skips_hidden_and_cache_directories(tree):
    results = run_audit(tree, offline=True, recursive=True)
    joined = " ".join(r.source_file for r in results)
    assert ".hidden" not in joined
    assert "__pycache__" not in joined


def test_directory_audit_skips_a_file_it_cannot_decode(tree, monkeypatch):
    from lmtrust.analyze import DiagnosticKind

    real_audit_file = audit_module.audit_file
    calls = {"n": 0}

    def flaky(path, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            raise UnicodeDecodeError("utf-8", b"", 0, 1, "bad byte")
        return real_audit_file(path, **kwargs)

    monkeypatch.setattr(audit_module, "audit_file", flaky)
    results = run_audit(tree, offline=True, recursive=False)
    # One file was skipped; the rest still came back.
    assert len(results) == 1
    assert DiagnosticKind  # imported for the type check above


def test_directory_audit_applies_the_severity_filter(tree):
    unfiltered = run_audit(tree, offline=True, recursive=False)
    filtered = run_audit(tree, offline=True, recursive=False, severity_filter="HIGH")
    assert sum(len(r.findings) for r in unfiltered) >= sum(
        len(r.findings) for r in filtered
    )
    assert all(f.severity == "HIGH" for r in filtered for f in r.findings)


def test_file_audit_applies_the_severity_filter(tmp_path):
    target = tmp_path / "dirty.py"
    target.write_text(DIRTY, encoding="utf-8")
    results = run_audit(target, offline=True, severity_filter="low")
    assert len(results) == 1
    assert all(f.severity == "LOW" for f in results[0].findings)


def test_empty_directory_returns_no_results(tmp_path):
    assert run_audit(tmp_path, offline=True) == []


# ── format_audit_terminal ──────────────────────────────────────────────────


def test_terminal_report_says_so_when_nothing_was_found(tmp_path):
    target = tmp_path / "clean.py"
    target.write_text(CLEAN, encoding="utf-8")
    results = run_audit(target, offline=True)

    text = format_audit_terminal(results)

    assert "No critical bugs or logical inconsistencies found" in text
    assert "File:" not in text


def test_terminal_report_skips_clean_files_unless_verbose(tmp_path):
    dirty = tmp_path / "dirty.py"
    dirty.write_text(DIRTY, encoding="utf-8")
    clean = tmp_path / "clean.py"
    clean.write_text(CLEAN, encoding="utf-8")
    results = run_audit(tmp_path, offline=True, recursive=False)

    terse = format_audit_terminal(results)
    verbose = format_audit_terminal(results, verbose=True)

    assert "dirty.py" in terse
    assert "clean.py" not in terse
    assert "clean.py" in verbose


def test_terminal_report_accepts_a_single_result(tmp_path):
    target = tmp_path / "dirty.py"
    target.write_text(DIRTY, encoding="utf-8")
    (result,) = run_audit(target, offline=True)
    assert "LMTrust Logic & Security Audit Report (1 file(s) scanned)" in format_audit_terminal(result)


# ── SARIF ──────────────────────────────────────────────────────────────────


def test_sarif_deduplicates_identical_rules(tmp_path):
    """Two findings of the same kind and layer share one rule entry."""
    first = tmp_path / "one.py"
    first.write_text(DIRTY, encoding="utf-8")
    second = tmp_path / "two.py"
    second.write_text("def g():\n    return eval(input())\n", encoding="utf-8")

    sarif = format_combined_sarif(run_audit(tmp_path, offline=True, recursive=False))

    rules = sarif["runs"][0]["tool"]["driver"]["rules"]
    results = sarif["runs"][0]["results"]
    assert len(results) >= 2
    rule_ids = [rule["id"] for rule in rules]
    assert len(rule_ids) == len(set(rule_ids)), "rules must not repeat"


def test_sarif_locations_are_normalised_and_one_based(tmp_path):
    target = tmp_path / "dirty.py"
    target.write_text(DIRTY, encoding="utf-8")
    sarif = format_combined_sarif(run_audit(target, offline=True))
    location = sarif["runs"][0]["results"][0]["locations"][0]["physicalLocation"]
    assert "\\" not in location["artifactLocation"]["uri"]
    assert location["region"]["startLine"] >= 1


def test_sarif_is_valid_json(tmp_path):
    target = tmp_path / "dirty.py"
    target.write_text(DIRTY, encoding="utf-8")
    payload = json.dumps(format_combined_sarif(run_audit(target, offline=True)))
    assert json.loads(payload)["version"] == "2.1.0"


# ── write_audit_report ─────────────────────────────────────────────────────


def test_write_audit_report_accepts_a_list(tmp_path):
    target = tmp_path / "dirty.py"
    target.write_text(DIRTY, encoding="utf-8")
    results = run_audit(target, offline=True)

    out = write_audit_report(results, tmp_path / "out" / "report.txt", "text")

    assert out.exists()
    assert "Audit Report" in out.read_text(encoding="utf-8")


def test_write_audit_report_rejects_an_unknown_format(tmp_path):
    target = tmp_path / "dirty.py"
    target.write_text(DIRTY, encoding="utf-8")
    results = run_audit(target, offline=True)
    with pytest.raises(ValueError, match="Unsupported report format"):
        write_audit_report(results, tmp_path / "r.unknown", "xml")
