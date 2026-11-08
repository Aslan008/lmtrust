"""test_gemini2_regressions.py — the second outside review, pinned as tests.

Every case names the failure that was reproduced first, so a regression reports
which mechanism came back.
"""

from __future__ import annotations

import ast
from pathlib import Path
from types import SimpleNamespace

import pytest
from click.testing import CliRunner

from lmtrust.chunking import _spots_for_chunk, split_source
from lmtrust.cli import cli
from lmtrust.diff import _collect_function_names
from lmtrust.expectations import _signature
from lmtrust.probe import _values_for, probe_path

# ── 1. probe_path must not walk the whole world ────────────────────────────


def test_probe_path_of_a_dot_directory_walks_nothing(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "mod.py").write_text("def f(a: int) -> int:\n    return a\n", encoding="utf-8")
    assert probe_path("", trust=True, timeout=5) == []


def test_probe_path_skips_vendored_packages(tmp_path):
    """Walking .venv took over 300 seconds before this was filtered."""
    (tmp_path / ".venv" / "lib").mkdir(parents=True)
    (tmp_path / ".venv" / "lib" / "vendor.py").write_text(
        "def f(a: int) -> int:\n    return a\n", encoding="utf-8"
    )
    (tmp_path / "mine.py").write_text("def g(a: int) -> int:\n    return a\n", encoding="utf-8")

    assert [Path(r.module).name for r in probe_path(tmp_path, trust=True, timeout=30)] == [
        "mine.py"
    ]


# ── 4. an optional dependency must not hide the whole function ─────────────


def test_optional_user_class_is_probed_with_none():
    """`provider: LLMProvider | None = None` used to drop the function entirely."""
    assert _values_for("LLMProvider|None", None, generic=True) == ["None"]


def test_unknown_class_uses_its_literal_default():
    assert _values_for("Widget", ast.Constant(None), generic=True) == ["None"]


def test_unknown_class_without_a_default_is_still_skipped():
    """Inventing an object would make probe report the resulting AttributeError."""
    assert _values_for("Widget", None, generic=True) is None


def test_known_member_of_a_union_is_preferred_over_none():
    values = _values_for("int|None", None, generic=True)
    assert values is not None
    assert "None" in values
    assert "0" in values


# ── 5. the signature handed to the model must be the real one ─────────────


def test_signature_keeps_positional_only_parameters():
    node = next(
        n
        for n in ast.parse("def f(x, /, y):\n    return x\n").body
        if isinstance(n, ast.FunctionDef)
    )
    assert "x" in _signature(node)


def test_signature_keeps_keyword_only_parameters_and_their_defaults():
    node = next(
        n
        for n in ast.parse("def f(a, *, z=1):\n    return a\n").body
        if isinstance(n, ast.FunctionDef)
    )
    rendered = _signature(node)
    assert "z" in rendered and "=1" in rendered


def test_signature_round_trips_through_the_parser():
    source = "def f(x, /, y, *, z=1, **kw):\n    return x\n"
    node = next(
        n for n in ast.parse(source).body if isinstance(n, ast.FunctionDef)
    )
    rendered = _signature(node)
    # _signature produces the header only, so the colon is the test's job.
    ast.parse(rendered + ":\n    return None\n")  # must stay valid Python


# ── 6. a class chunk must not receive every blind spot ────────────────────


def test_class_chunk_receives_only_its_own_spots():
    source = (
        "class Machine:\n"
        "    def start(self):\n"
        "        return 1\n"
        "\n"
        "    def stop(self):\n"
        "        return 0\n"
        "\n"
        "\n"
        "def helper():\n"
        "    return 2\n"
    )
    chunks = split_source(source, max_chunk_functions=1, max_chunk_lines=5)
    assert len(chunks) >= 2

    class_spot = SimpleNamespace(assumption=SimpleNamespace(function="Machine.start"))
    helper_spot = SimpleNamespace(assumption=SimpleNamespace(function="helper"))
    class_chunk = next(c for c in chunks if any("Machine(" in f for f in c.functions))
    other_chunk = next(c for c in chunks if c is not class_chunk)

    assert class_spot in _spots_for_chunk([class_spot, helper_spot], class_chunk)
    assert class_spot not in _spots_for_chunk([class_spot, helper_spot], other_chunk)


# ── 7c. nested class names stay qualified ────────────────────────────────


def test_nested_class_method_keeps_the_outer_name():
    source = (
        "class Outer:\n"
        "    class Inner:\n"
        "        def method(self):\n"
        "            return 1\n"
    )
    assert _collect_function_names(ast.parse(source).body) == ["Outer.Inner.method"]


def test_nested_function_keeps_the_outer_name():
    source = "def outer():\n    def inner():\n        return 1\n    return inner\n"
    assert "outer.inner" in _collect_function_names(ast.parse(source).body)


# ── 3. prove must never call an unevaluated property "verified" ───────────


@pytest.fixture
def false_property_spec(tmp_path):
    path = tmp_path / "spec_false.py"
    path.write_text(
        "REFERENCE = lambda x: x\n"
        "\n"
        "PROPERTIES = [\n"
        '    ("broken_contract", lambda value, reference: False),\n'
        "]\n",
        encoding="utf-8",
    )
    return path


def test_prove_does_not_verify_a_property_it_never_evaluated(false_property_spec):
    result = CliRunner().invoke(
        cli, ["prove", str(false_property_spec), "--trust-specs"]
    )
    assert "Contract verified" not in result.output
    assert "not evaluated" in result.output or "no SAMPLES" in result.output


def test_prove_reports_a_violation_when_the_predicate_fails(tmp_path):
    spec = tmp_path / "spec_false_samples.py"
    spec.write_text(
        "REFERENCE = lambda x: x\n"
        "SAMPLES = [1, 2]\n"
        "PROPERTIES = [\n"
        '    ("always_false", lambda value, reference: False),\n'
        "]\n",
        encoding="utf-8",
    )
    result = CliRunner().invoke(cli, ["prove", str(spec), "--trust-specs"])
    assert result.exit_code == 1
    assert "VIOLATION" in result.output


def test_prove_confirms_a_property_that_actually_holds(tmp_path):
    spec = tmp_path / "spec_true_samples.py"
    spec.write_text(
        "REFERENCE = lambda x: x * 2\n"
        "SAMPLES = [1, 2, 3]\n"
        "PROPERTIES = [\n"
        '    ("doubles", lambda value, reference: reference(value) == value * 2),\n'
        "]\n",
        encoding="utf-8",
    )
    result = CliRunner().invoke(cli, ["prove", str(spec), "--trust-specs"])
    assert result.exit_code == 0
    assert "evaluated" in result.output
