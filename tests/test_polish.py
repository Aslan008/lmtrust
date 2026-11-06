"""test_polish.py — Unit tests for code polish and hardening engine."""

from __future__ import annotations

import json
from pathlib import Path
import pytest

from lmtrust.analyze import (
    AnalyzeError,
    CallableProvider,
    PolishResult,
    PolishSuggestion,
    polish_file,
    polish_source,
)
from lmtrust.polish import (
    format_polish_diff,
    format_polish_terminal,
    run_polish,
    write_polish_report,
)


def _mock_polish_json() -> str:
    return json.dumps({
        "suggestions": [
            {
                "title": "Harden input with typed contract",
                "function": "create_user",
                "line": 10,
                "category": "contract_hardening",
                "description": "Replace untyped dict with UserRequest dataclass",
                "before_snippet": "def create_user(d: dict):\n    name = d['name']",
                "after_snippet": "def create_user(req: UserRequest):\n    name = req.name",
                "rationale": "Guarantees type safety and validates fields at constructor",
                "severity": "HIGH",
            },
            {
                "title": "Use guard clauses instead of deep indentation",
                "function": "process_items",
                "line": 30,
                "category": "idiomatic",
                "description": "Invert condition and return early",
                "before_snippet": "if items:\n    for x in items:\n        do(x)",
                "after_snippet": "if not items:\n    return\nfor x in items:\n    do(x)",
                "rationale": "Reduces cyclomatic complexity and nesting level",
                "severity": "MEDIUM",
            },
        ]
    })


def test_polish_source_success():
    provider = CallableProvider(lambda sys_p, usr_p: _mock_polish_json())
    res = polish_source("def foo(): pass", filename="user.py", provider=provider)

    assert isinstance(res, PolishResult)
    assert res.source_file == "user.py"
    assert len(res.suggestions) == 2
    assert res.suggestions[0].category == "contract_hardening"
    assert "UserRequest" in res.suggestions[0].after_snippet


def test_polish_diff_output():
    provider = CallableProvider(lambda sys_p, usr_p: _mock_polish_json())
    res = polish_source("def foo(): pass", filename="user.py", provider=provider)

    diff = res.to_diff()
    assert "--- a/user.py" in diff
    assert "+++ b/user.py" in diff
    assert "- def create_user(d: dict):" in diff
    assert "+ def create_user(req: UserRequest):" in diff


def test_polish_markdown_and_dict():
    provider = CallableProvider(lambda sys_p, usr_p: _mock_polish_json())
    res = polish_source("def foo(): pass", filename="user.py", provider=provider)

    md = res.to_markdown()
    assert "# LMTrust Polish & Hardening Report" in md
    assert "Harden input with typed contract" in md

    d = res.to_dict()
    assert d["source_file"] == "user.py"
    assert d["total_suggestions"] == 2


def test_run_polish_and_format(tmp_path):
    f = tmp_path / "code.py"
    f.write_text("def foo(): pass", encoding="utf-8")
    provider = CallableProvider(lambda sys_p, usr_p: _mock_polish_json())

    results = run_polish(f, provider=provider)
    assert len(results) == 1
    term = format_polish_terminal(results)
    assert "LMTrust Code Polish & Hardening Advisor" in term
    assert "Harden input with typed contract" in term


def test_write_polish_report(tmp_path):
    provider = CallableProvider(lambda sys_p, usr_p: _mock_polish_json())
    res = polish_source("def foo(): pass", filename="user.py", provider=provider)

    # Markdown
    md_p = tmp_path / "polish.md"
    write_polish_report(res, md_p, report_format="markdown")
    assert md_p.exists()

    # Diff
    diff_p = tmp_path / "polish.diff"
    write_polish_report(res, diff_p, report_format="diff")
    assert diff_p.exists()
    assert "--- a/user.py" in diff_p.read_text(encoding="utf-8")

    # Text
    txt_p = tmp_path / "polish.txt"
    write_polish_report(res, txt_p, report_format="text")
    assert txt_p.exists()
    txt_content = txt_p.read_text(encoding="utf-8")
    assert "LMTrust Code Polish & Hardening Advisor" in txt_content
    assert "Harden input with typed contract" in txt_content

    # JSON
    json_p = tmp_path / "polish.json"
    write_polish_report(res, json_p, report_format="json")
    assert json_p.exists()
    json_data = json.loads(json_p.read_text(encoding="utf-8"))
    assert json_data["total_suggestions"] == 2
