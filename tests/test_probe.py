"""test_probe.py — executing the code to find crashes and contract breaks.

`probe` is the only bug-finding path in this project that does not ask a model to
guess: it calls the code and reports what actually happened. These tests pin the
two things that decide whether its output can be trusted — that it finds real
defects, and that it stays quiet about correct code.
"""

from __future__ import annotations

import ast
import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from lmtrust.cli import cli
from lmtrust.probe import (
    ProbeFinding,
    ProbeReport,
    build_cases,
    declared_raises,
    format_probe_report,
    probe_module,
    probe_path,
)


def _write(tmp_path, source: str, name: str = "mod.py"):
    path = tmp_path / name
    path.write_text(source, encoding="utf-8")
    return path


# ── declared_raises ────────────────────────────────────────────────────────


def test_documented_raises_are_read():
    doc = "Return the mean.\n\nRaises:\n    ZeroDivisionError: when empty.\n"
    assert "ZeroDivisionError" in declared_raises(doc)


def test_no_raises_section_means_nothing_declared():
    assert declared_raises("Just a summary.") == set()
    assert declared_raises(None) == set()


def test_raises_section_stops_at_a_blank_line():
    doc = "Raises:\n    ValueError: bad input.\n\nSomething else: not an exception."
    assert declared_raises(doc) == {"ValueError"}


def test_union_members_nested_bracket_splitting():
    from lmtrust.probe import _union_members, _values_for
    # Comma inside dict[...] must not break splitting
    members = _union_members("Union[dict[str, int], list[str]]")
    assert members == ["dict[str, int]", "list[str]"]

    # PEP 604 pipe with nested brackets
    members_pipe = _union_members("dict[str, int] | tuple[int, str]")
    assert members_pipe == ["dict[str, int]", "tuple[int, str]"]

    # Values for complex nested union must be successfully generated
    vals = _values_for("Union[dict[str, int], tuple[int, str]]", None)
    assert vals is not None
    assert "{}" in vals
    assert "()" in vals


def test_probe_async_function(tmp_path):
    source = """
async def compute(x: int) -> int:
    if x < 0:
        raise ZeroDivisionError("negative value forbidden")
    return x + 10
"""
    p = _write(tmp_path, source, "async_mod.py")
    report = probe_path(p, trust=True)[0]
    assert report.functions == 1
    assert report.cases >= 1
    assert report.crashes == 1
    assert any(f.function == "compute" and f.error_type == "ZeroDivisionError" for f in report.findings)


# ── build_cases ────────────────────────────────────────────────────────────


def _fn(source: str) -> ast.FunctionDef:
    tree = ast.parse(source)
    return next(n for n in tree.body if isinstance(n, ast.FunctionDef))


def test_annotated_parameters_get_type_correct_values():
    cases = build_cases(_fn("def f(a: int, b: str):\n    return a\n"))
    assert "f(0, '')" in cases
    assert all(call.startswith("f(") for call in cases)


def test_defaults_are_used_when_a_parameter_is_unannotated():
    cases = build_cases(_fn("def f(items=[1, 2]):\n    return items\n"))
    assert cases == ["f([1, 2])"]


def test_unannotated_parameters_fall_back_to_generic_values():
    cases = build_cases(_fn("def f(x):\n    return x\n"))
    assert any("{}" in call for call in cases)
    assert any("[]" in call for call in cases)


def test_optional_accepts_none():
    cases = build_cases(_fn("def f(a: int | None):\n    return a\n"))
    assert any("None" in call for call in cases)


def test_optional_bracket_form_also_accepts_none():
    cases = build_cases(_fn("from typing import Optional\ndef f(a: Optional[str]):\n    return a\n"))
    assert any("None" in call for call in cases)


def test_no_arguments_produces_one_call():
    assert build_cases(_fn("def f():\n    return 1\n")) == ["f()"]


def test_max_cases_caps_the_number_of_calls():
    cases = build_cases(_fn("def f(a: int, b: int, c: int):\n    return a\n"), max_cases=3)
    assert len(cases) == 3


def test_an_unsupported_annotation_skips_the_function():
    cases = build_cases(_fn("def f(cb: 'Callable'):\n    return cb\n"))
    assert cases == []


def test_a_container_of_unknown_elements_gets_only_the_empty_version():
    """`list[QualityReport]` must not receive `[0]`: the element type matters.

    Passing the wrong element type raises AttributeError inside the function,
    which is our bad argument, not a defect in the code.
    """
    cases = build_cases(_fn("def f(reports: list[QualityReport]):\n    return reports\n"))
    assert cases == ["f([])"]


def test_a_container_of_known_elements_gets_a_typed_element():
    cases = build_cases(_fn("def f(values: list[int]):\n    return values\n"))
    assert "f([])" in cases
    assert "f([0])" in cases


def test_a_typed_dict_gets_a_typed_entry():
    cases = build_cases(_fn("def f(mapping: dict[str, int]):\n    return mapping\n"))
    assert "f({})" in cases
    assert "f({'': 0})" in cases


def test_no_false_finding_for_a_typed_list_of_objects(tmp_path):
    source = (
        "class Row:\n"
        "    def __init__(self, n):\n"
        "        self.n = n\n"
        "\n"
        "def total(rows: list[Row]) -> int:\n"
        '    """Return the sum of n."""\n'
        "    return sum(row.n for row in rows)\n"
    )
    path = _write(tmp_path, source)
    report = probe_module(path, trust=True, timeout=60)
    assert report.findings == []


# ── probe_module ───────────────────────────────────────────────────────────


def test_probing_requires_explicit_trust(tmp_path):
    path = _write(tmp_path, "def f():\n    return 1\n")
    report = probe_module(path, trust=False)
    assert report.ok is False
    assert "--trust" in report.error


def test_missing_module_is_reported(tmp_path):
    report = probe_module(tmp_path / "nope.py", trust=True)
    assert report.ok is False
    assert "not found" in report.error


def test_unparseable_module_is_reported(tmp_path):
    path = _write(tmp_path, "def broken(:\n")
    report = probe_module(path, trust=True)
    assert report.ok is False
    assert "cannot parse" in report.error


def test_a_real_crash_is_found(tmp_path):
    path = _write(
        tmp_path,
        "def average(values: list) -> float:\n"
        '    """Return the mean."""\n'
        "    return sum(values) / len(values)\n",
    )
    report = probe_module(path, trust=True, timeout=60)
    assert report.ok, report.error
    assert report.crashes == 1
    finding = report.findings[0]
    assert finding.error_type == "ZeroDivisionError"
    assert finding.call == "average([])"


def test_a_documented_raise_is_not_a_finding(tmp_path):
    path = _write(
        tmp_path,
        "def average(values: list) -> float:\n"
        '    """Return the mean.\n\n    Raises:\n        ZeroDivisionError: when empty.\n    """\n'
        "    return sum(values) / len(values)\n",
    )
    report = probe_module(path, trust=True, timeout=60)
    assert report.findings == []


def test_a_wrong_return_type_is_a_contract_finding(tmp_path):
    path = _write(
        tmp_path,
        "def count_items(items: list) -> int:\n"
        '    """Return how many."""\n'
        "    if not items:\n"
        "        return None\n"
        "    return len(items)\n",
    )
    report = probe_module(path, trust=True, timeout=60)
    assert report.contracts == 1
    assert report.findings[0].error_type == "WrongReturnType"


def test_optional_return_annotation_accepts_none(tmp_path):
    path = _write(
        tmp_path,
        "def safe_ratio(a: float, b: float) -> float | None:\n"
        '    """Return a / b, or None."""\n'
        "    if b == 0:\n"
        "        return None\n"
        "    return a / b\n",
    )
    report = probe_module(path, trust=True, timeout=60)
    assert report.findings == []


def test_untyped_code_is_judged_only_on_typed_independent_failures(tmp_path):
    """A TypeError from a guessed argument type is our mistake, not a defect."""
    path = _write(tmp_path, "def f(x):\n    return x.upper()\n")
    report = probe_module(path, trust=True, timeout=60)
    assert report.findings == []


def test_untyped_code_still_reports_an_index_error(tmp_path):
    path = _write(tmp_path, "def last(items):\n    return items[-1]\n")
    report = probe_module(path, trust=True, timeout=60)
    assert report.crashes >= 1
    assert any(f.error_type == "IndexError" for f in report.findings)


def test_a_module_that_cannot_import_is_reported(tmp_path):
    path = _write(
        tmp_path,
        "import module_that_does_not_exist_xyz\n"
        "\n"
        "def f(a: int) -> int:\n"
        "    return a\n",
    )
    report = probe_module(path, trust=True, timeout=60)
    assert report.ok is False
    assert "failed to import" in report.error


def test_a_module_with_nothing_to_probe_is_not_an_error(tmp_path):
    """No public functions means nothing to call, not a failure."""
    path = _write(tmp_path, "CONSTANT = 1\n")
    report = probe_module(path, trust=True, timeout=60)
    assert report.ok is True
    assert report.functions == 0


def test_private_functions_are_not_probed(tmp_path):
    path = _write(tmp_path, "def _helper(a: int) -> int:\n    return a\n")
    report = probe_module(path, trust=True, timeout=60)
    assert report.functions == 0


# ── report rendering ───────────────────────────────────────────────────────


def test_report_summary_counts_defects():
    report = ProbeReport(module="m.py", functions=2, cases=5)
    report.findings.append(ProbeFinding("f", 1, "crash", "f(0)", "ZeroDivisionError", "x"))
    report.findings.append(ProbeFinding("g", 2, "contract", "g('')", "WrongReturnType", "y"))
    assert "1 crash(es)" in report.summary()
    assert "1 contract violation(s)" in report.summary()


def test_empty_report_states_the_limit_of_the_check(tmp_path):
    path = _write(tmp_path, "def add(a: int, b: int) -> int:\n    return a + b\n")
    report = probe_module(path, trust=True, timeout=60)
    text = format_probe_report(report)
    assert "no defect found" in text
    assert "wrong" in text, "the blind spot must be stated, not implied"


def test_report_serialises():
    report = ProbeReport(module="m.py", functions=1, cases=1)
    report.findings.append(ProbeFinding("f", 1, "crash", "f(0)", "IndexError", "boom"))
    payload = json.loads(json.dumps(report.to_dict()))
    assert payload["crashes"] == 1
    assert payload["findings"][0]["call"] == "f(0)"


def test_unavailable_report_says_why():
    report = ProbeReport(module="m.py", ok=False, error="module failed to import")
    assert "unavailable" in report.summary()
    assert "module failed to import" in format_probe_report(report)


# ── CLI ────────────────────────────────────────────────────────────────────


@pytest.fixture
def buggy(tmp_path):
    return _write(
        tmp_path,
        "def first_char(text: str) -> str:\n"
        '    """Return the first character."""\n'
        "    return text[0]\n",
    )


def test_cli_refuses_without_trust(buggy, monkeypatch):
    monkeypatch.delenv("LMTRUST_TRUST_CODE", raising=False)
    result = CliRunner().invoke(cli, ["probe", str(buggy)])
    assert result.exit_code == 1
    assert "Refusing to probe" in result.output


def test_cli_reports_findings_and_exits_one(buggy):
    result = CliRunner().invoke(cli, ["probe", str(buggy), "--trust"])
    assert result.exit_code == 1
    assert "IndexError" in result.output


def test_cli_writes_json(buggy, tmp_path):
    out = tmp_path / "probe.json"
    result = CliRunner().invoke(cli, ["probe", str(buggy), "--trust", "--json", str(out)])
    assert out.exists()
    assert json.loads(out.read_text(encoding="utf-8"))["crashes"] == 1
    assert "report written to" in result.output


def test_cli_passes_with_clean_code(tmp_path):
    clean = _write(tmp_path, "def add(a: int, b: int) -> int:\n    return a + b\n", "clean.py")
    result = CliRunner().invoke(cli, ["probe", str(clean), "--trust"])
    assert result.exit_code == 0
    assert "no defect found" in result.output


def test_cli_honours_the_trust_environment_variable(buggy, monkeypatch):
    monkeypatch.setenv("LMTRUST_TRUST_CODE", "1")
    result = CliRunner().invoke(cli, ["probe", str(buggy)])
    assert "Refusing to probe" not in result.output


# ── directories ────────────────────────────────────────────────────────────


def test_probe_path_walks_a_package(tmp_path):
    (tmp_path / "pkg").mkdir()
    _write(tmp_path / "pkg", "def a(x: int) -> int:\n    return x\n", "one.py")
    _write(tmp_path / "pkg", "def b(x: str) -> str:\n    return x[0]\n", "two.py")
    (tmp_path / "pkg" / "__pycache__").mkdir()
    (tmp_path / "pkg" / "__pycache__" / "ignored.py").write_text("x = 1\n", encoding="utf-8")

    reports = probe_path(tmp_path / "pkg", trust=True, timeout=60)

    names = sorted(Path(r.module).name for r in reports)
    assert names == ["one.py", "two.py"]


def test_probe_path_skips_files_inside_dotted_directories(tmp_path):
    """A vendored .venv is not project code: probing it took over 300 seconds."""
    (tmp_path / "pkg" / ".venv" / "lib").mkdir(parents=True)
    (tmp_path / "pkg" / ".venv" / "lib" / "vendored.py").write_text(
        "def f(a: int) -> int:\n    return a\n", encoding="utf-8"
    )
    _write(tmp_path / "pkg", "def g(a: int) -> int:\n    return a\n", "real.py")

    reports = probe_path(tmp_path / "pkg", trust=True, timeout=60)

    assert [Path(r.module).name for r in reports] == ["real.py"]


def test_probe_path_of_an_empty_string_walks_nothing(tmp_path, monkeypatch):
    """`Path('')` is the current directory, and probe itself generates that argument."""
    monkeypatch.chdir(tmp_path)
    (tmp_path / "big.py").write_text("def f(a: int) -> int:\n    return a\n", encoding="utf-8")

    assert probe_path("", trust=True, timeout=5) == []


def test_probe_module_refuses_a_directory(tmp_path):
    report = probe_module(tmp_path, trust=True, timeout=5)
    assert report.ok is False
    assert "directory" in report.error


def test_probe_path_accepts_a_single_file(tmp_path):
    path = _write(tmp_path, "def a(x: int) -> int:\n    return x\n")
    reports = probe_path(path, trust=True, timeout=60)
    assert len(reports) == 1


def test_probe_path_reports_findings_per_file(tmp_path):
    _write(tmp_path, "def bad(text: str) -> str:\n    return text[0]\n", "bad.py")
    _write(tmp_path, "def good(a: int) -> int:\n    return a\n", "good.py")
    reports = {Path(r.module).name: r for r in probe_path(tmp_path, trust=True, timeout=60)}
    assert reports["bad.py"].crashes == 1
    assert reports["good.py"].findings == []


def test_cli_probes_a_directory_and_exits_one(tmp_path):
    _write(tmp_path, "def bad(text: str) -> str:\n    return text[0]\n", "bad.py")
    _write(tmp_path, "def good(a: int) -> int:\n    return a\n", "good.py")
    result = CliRunner().invoke(cli, ["probe", str(tmp_path), "--trust"])
    assert result.exit_code == 1
    assert "IndexError" in result.output
    assert "2 file(s), 1 defect(s)" in result.output


def test_cli_directory_json_lists_every_file(tmp_path):
    _write(tmp_path, "def good(a: int) -> int:\n    return a\n", "good.py")
    _write(tmp_path, "def also(a: str) -> str:\n    return a\n", "also.py")
    out = tmp_path / "probe.json"
    result = CliRunner().invoke(cli, ["probe", str(tmp_path), "--trust", "--json", str(out)])
    assert result.exit_code == 0
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert len(payload["files"]) == 2
    assert payload["defects"] == 0
