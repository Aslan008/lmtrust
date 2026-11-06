"""test_audit.py — Unit tests for the audit engine and Diagnostic models."""

from __future__ import annotations

import json
from pathlib import Path
import pytest

from lmtrust.analyze import (
    AnalyzeError,
    AuditResult,
    CallableProvider,
    DiagnosticFinding,
    DiagnosticKind,
    audit_file,
    audit_source,
)
from lmtrust.audit import (
    format_audit_terminal,
    format_combined_sarif,
    run_audit,
    write_audit_report,
)


def _mock_audit_json() -> str:
    return json.dumps({
        "findings": [
            {
                "kind": "LOGIC_BUG",
                "title": "Division by zero on zero multiplier",
                "function": "calculate_rate",
                "line": 12,
                "description": "When multiplier is 0, division raises ZeroDivisionError",
                "poc_scenario": "calculate_rate(100, 0)",
                "suggested_layer": "L4",
                "suggested_direction": "D1",
                "severity": "HIGH",
                "suggested_action": "patch",
            },
            {
                "kind": "INCONSISTENCY",
                "title": "Mismatch in return type contract",
                "function": "find_user",
                "line": 45,
                "description": "Caller expects None on missing, function raises KeyError",
                "poc_scenario": "find_user('unknown_id')",
                "suggested_layer": "L1",
                "suggested_direction": "D7",
                "severity": "MEDIUM",
                "suggested_action": "refactor",
            },
            {
                "kind": "CODE_SMELL",
                "title": "Complex nested condition",
                "function": "process_event",
                "line": 80,
                "description": "Cyclomatic complexity > 15",
                "poc_scenario": "N/A",
                "suggested_layer": "L0",
                "suggested_direction": "D2",
                "severity": "LOW",
                "suggested_action": "refactor",
            },
        ]
    })


def test_audit_source_success():
    provider = CallableProvider(lambda sys_p, usr_p: _mock_audit_json())
    source = "def calculate_rate(val, mult):\n    return val / mult\n"
    res = audit_source(source, filename="test_calc.py", provider=provider)

    assert isinstance(res, AuditResult)
    assert res.source_file == "test_calc.py"
    assert len(res.findings) == 3
    assert len(res.bugs) == 1
    assert res.bugs[0].kind == DiagnosticKind.LOGIC_BUG
    assert res.bugs[0].title == "Division by zero on zero multiplier"
    assert res.bugs[0].poc_scenario == "calculate_rate(100, 0)"
    assert len(res.inconsistencies) == 1
    assert len(res.smells) == 1
    assert res.high_severity_count == 1
    assert res.medium_severity_count == 1
    assert res.low_severity_count == 1


def test_audit_source_fenced_json():
    provider = CallableProvider(lambda sys_p, usr_p: f"```json\n{_mock_audit_json()}\n```")
    res = audit_source("dummy code", filename="fenced.py", provider=provider)
    assert len(res.findings) == 3


def test_audit_source_invalid_json_raises():
    provider = CallableProvider(lambda sys_p, usr_p: "Not valid json at all")
    with pytest.raises(AnalyzeError):
        audit_source("dummy", provider=provider)


def test_audit_source_empty_findings():
    provider = CallableProvider(lambda sys_p, usr_p: json.dumps({"findings": []}))
    res = audit_source("def clean(): pass", filename="clean.py", provider=provider)
    assert len(res.findings) == 0
    assert "No critical bugs" in res.to_markdown()


def test_audit_markdown_and_dict():
    provider = CallableProvider(lambda sys_p, usr_p: _mock_audit_json())
    res = audit_source("code", filename="test.py", provider=provider)

    md = res.to_markdown()
    assert "# LMTrust Audit Report" in md
    assert "🚨 Logic Bugs & Vulnerabilities" in md
    assert "⚠️ Logical Inconsistencies" in md
    assert "💡 Code Smells" in md

    d = res.to_dict()
    assert d["source_file"] == "test.py"
    assert len(d["findings"]) == 3
    assert d["summary"]["high"] == 1


def test_audit_sarif_generation():
    provider = CallableProvider(lambda sys_p, usr_p: _mock_audit_json())
    res = audit_source("code", filename="src/module.py", provider=provider)

    sarif = res.to_sarif()
    assert sarif["version"] == "2.1.0"
    assert len(sarif["runs"]) == 1
    assert len(sarif["runs"][0]["results"]) == 3
    assert sarif["runs"][0]["results"][0]["level"] == "error"
    assert sarif["runs"][0]["tool"]["driver"]["name"] == "LMTrust"


def test_audit_file(tmp_path):
    f = tmp_path / "sample.py"
    f.write_text("def foo(): pass", encoding="utf-8")
    provider = CallableProvider(lambda sys_p, usr_p: _mock_audit_json())

    res = audit_file(f, provider=provider)
    assert res.source_file == str(f)
    assert len(res.findings) == 3


def test_run_audit_with_severity_filter(tmp_path):
    f = tmp_path / "sample.py"
    f.write_text("def foo(): pass", encoding="utf-8")
    provider = CallableProvider(lambda sys_p, usr_p: _mock_audit_json())

    results = run_audit(f, provider=provider, severity_filter="HIGH")
    assert len(results) == 1
    assert len(results[0].findings) == 1
    assert results[0].findings[0].severity == "HIGH"


def test_format_audit_terminal():
    provider = CallableProvider(lambda sys_p, usr_p: _mock_audit_json())
    res = audit_source("code", filename="test.py", provider=provider)
    terminal_output = format_audit_terminal(res)

    assert "LMTrust Logic & Security Audit Report" in terminal_output
    assert "🚨 [HIGH] Division by zero on zero multiplier" in terminal_output
    assert "calculate_rate(100, 0)" in terminal_output


def test_write_audit_report(tmp_path):
    provider = CallableProvider(lambda sys_p, usr_p: _mock_audit_json())
    res = audit_source("code", filename="test.py", provider=provider)

    # Markdown
    md_path = tmp_path / "report.md"
    write_audit_report(res, md_path, report_format="markdown")
    assert md_path.exists()
    assert "# LMTrust Audit Report" in md_path.read_text(encoding="utf-8")

    # JSON
    json_path = tmp_path / "report.json"
    write_audit_report(res, json_path, report_format="json")
    assert json_path.exists()
    data = json.loads(json_path.read_text(encoding="utf-8"))
    assert data["total_findings"] == 3

    # SARIF
    sarif_path = tmp_path / "report.sarif"
    write_audit_report(res, sarif_path, report_format="sarif")
    assert sarif_path.exists()
    sarif_data = json.loads(sarif_path.read_text(encoding="utf-8"))
    assert sarif_data["version"] == "2.1.0"

    # Text
    txt_path = tmp_path / "report.txt"
    write_audit_report(res, txt_path, report_format="text")
    assert txt_path.exists()
    txt_content = txt_path.read_text(encoding="utf-8")
    assert "LMTrust Logic & Security Audit Report" in txt_content
    assert "Division by zero" in txt_content
