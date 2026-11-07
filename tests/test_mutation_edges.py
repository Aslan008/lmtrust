"""test_mutation_edges.py — error paths and rare branches of the mutation engine.

The engine's happy path is covered elsewhere. These tests pin the branches that
only run when something goes wrong — a timeout, a broken module, an unparseable
node — because those are exactly the paths that decide whether a failure is
reported honestly or silently scored as zero.
"""

from __future__ import annotations

import ast

import pytest

from lmtrust import mutation as mutation_module
from lmtrust.mutation import (
    Mutation,
    MutationReport,
    _apply,
    _splice,
    _text,
    generate_mutants,
    run_mutations,
)

# ── report rendering ───────────────────────────────────────────────────────


def test_mutation_label_is_readable():
    mutant = Mutation(index=3, line=12, column=4, operator="compare", original="a", mutated="b")
    assert mutant.label == "compare@L12"
    assert mutant.mutant_id == "mut_3_12"


def test_report_summary_states_the_counts():
    report = MutationReport(module="m.py", total=4, killed=3, survived=1)
    text = report.summary()
    assert "75.0%" in text
    assert "3/4" in text
    assert "1 survived" in text


def test_report_serialises_for_json():
    report = MutationReport(module="m.py", total=2, killed=1, survived=1)
    payload = report.to_dict()
    assert payload["kill_score"] == 0.5
    assert payload["ok"] is True
    assert payload["survivors"] == []


# ── span helpers ───────────────────────────────────────────────────────────


def test_multi_line_node_is_skipped_not_mangled():
    """A construct spanning several lines has no single span to splice."""
    source = "def f(a, b):\n    return (a\n            + b)\n"
    mutants = generate_mutants(source, "m.py")
    assert all(m.line >= 1 for m in mutants)
    for mutant in mutants:
        assert "\n" not in mutant.mutated


def test_splice_refuses_a_node_outside_the_source():
    tree = ast.parse("x = 1\n")
    node = next(n for n in ast.walk(tree) if isinstance(n, ast.Constant))
    node.lineno = 99
    node.end_lineno = 99
    assert _splice("x = 1\n", node, "2") is None


def test_splice_refuses_a_span_past_the_end_of_the_line():
    tree = ast.parse("x = 1\n")
    node = next(n for n in ast.walk(tree) if isinstance(n, ast.Constant))
    node.col_offset = 0
    node.end_col_offset = 9999
    assert _splice("x = 1\n", node, "2") is None


def test_text_returns_empty_when_unparse_refuses(monkeypatch):
    def boom(_node):
        raise ValueError("cannot unparse")

    monkeypatch.setattr(mutation_module.ast, "unparse", boom)
    assert _text(ast.parse("1").body[0]) == ""


# ── operators and literals ─────────────────────────────────────────────────


def test_boolean_operators_are_mutated():
    source = "def f(a, b):\n    return a and b\n"
    operators = {m.operator for m in generate_mutants(source, "m.py")}
    assert "bool and->or" in operators


def test_or_is_mutated_to_and():
    source = "def f(a, b):\n    return a or b\n"
    operators = {m.operator for m in generate_mutants(source, "m.py")}
    assert "bool or->and" in operators


def test_string_constants_are_mutated():
    source = 'def f():\n    return "hello"\n'
    mutants = generate_mutants(source, "m.py")
    assert any("constant string" in m.operator for m in mutants)


def test_empty_string_is_not_mutated():
    source = 'def f():\n    return ""\n'
    assert not any("constant string" in m.operator for m in generate_mutants(source, "m.py"))


def test_comparison_without_comparable_text_is_skipped(monkeypatch):
    """If a side cannot be rendered, emitting a half-written mutant is worse."""
    monkeypatch.setattr(mutation_module, "_text", lambda _node: "")
    mutants = generate_mutants("def f(a, b):\n    return a < b\n", "m.py")
    assert not [m for m in mutants if m.operator.startswith("compare")]


# ── run_mutations failure paths (no subprocess) ────────────────────────────


@pytest.fixture
def mini_project(tmp_path):
    src = tmp_path / "calc.py"
    src.write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "test_calc.py").write_text(
        "from calc import add\n\ndef test_add():\n    assert add(1, 2) == 3\n",
        encoding="utf-8",
    )
    return src, tests


def test_baseline_timeout_is_reported(mini_project, monkeypatch):
    src, tests = mini_project
    monkeypatch.setattr(
        mutation_module, "_run", lambda cmd, cwd, timeout: (None, "timeout")
    )
    report = run_mutations(src, [tests], timeout=5)
    assert report.ok is False
    assert "timed out" in report.error


def test_missing_pytest_is_reported(mini_project, monkeypatch):
    src, tests = mini_project
    monkeypatch.setattr(
        mutation_module,
        "_run",
        lambda cmd, cwd, timeout: (1, "No module named pytest"),
    )
    report = run_mutations(src, [tests])
    assert report.ok is False
    assert "pytest is not installed" in report.error


def test_mutant_timeout_is_counted_separately(mini_project, monkeypatch):
    """A slow mutant is neither killed nor survived — it must not inflate the score."""
    src, tests = mini_project
    calls = {"n": 0}

    def fake_run(cmd, cwd, timeout):
        calls["n"] += 1
        if calls["n"] == 1:  # baseline passes
            return 0, ""
        return None, "timeout"

    monkeypatch.setattr(mutation_module, "_run", fake_run)
    report = run_mutations(src, [tests])
    assert report.ok is True
    assert report.timeout >= 1
    assert report.killed == 0
    assert report.kill_score == 0.0


def test_non_utf8_module_is_rejected(tmp_path, monkeypatch):
    src = tmp_path / "bad.py"
    src.write_bytes(b"\xff\xfe\x00\x01 not utf-8")
    tests = tmp_path / "tests"
    tests.mkdir()
    report = run_mutations(src, [tests])
    assert report.ok is False
    assert "not valid UTF-8" in report.error


def test_apply_returns_none_for_an_unknown_position():
    mutant = Mutation(index=0, line=99, column=0, operator="x", original="a", mutated="b")
    assert _apply("x = 1\n", mutant) is None


def test_apply_rebuilds_from_the_pristine_source():
    source = "def f(a, b):\n    return a + b\n"
    mutant = Mutation(index=0, line=2, column=11, operator="binop", original="a + b", mutated="(a - b)")
    mutated = _apply(source, mutant)
    assert mutated is not None
    assert "(a - b)" in mutated
    assert "a + b" not in mutated


def test_clear_bytecode_tolerates_a_missing_cache(tmp_path):
    module = tmp_path / "mod.py"
    module.write_text("x = 1\n", encoding="utf-8")
    mutation_module._clear_bytecode(module)  # no __pycache__ at all
    assert not (tmp_path / "__pycache__").exists()
