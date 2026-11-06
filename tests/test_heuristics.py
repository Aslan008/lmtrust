"""test_heuristics.py — offline heuristic audit (no LLM required).

Covers every check in ``lmtrust.heuristics``, the false-positive baseline on
clean code, the function filter, and the language-agnostic textual pass.
"""

from __future__ import annotations

import pytest

from lmtrust.analyze import DiagnosticKind, audit_source
from lmtrust.heuristics import MAX_FINDINGS, heuristic_audit


def titles(source: str, **kwargs) -> list[str]:
    return [f.title for f in heuristic_audit(source, **kwargs)]


# ── Python AST checks ────────────────────────────────────────────────────────


def test_division_by_literal_zero():
    found = heuristic_audit("def f():\n    return 10 / 0\n", "a.py")
    assert len(found) == 1
    assert found[0].title == "Division by literal zero"
    assert found[0].kind == DiagnosticKind.LOGIC_BUG
    assert found[0].severity == "HIGH"
    assert found[0].line == 2
    assert found[0].function == "f"


@pytest.mark.parametrize("expr", ["10 // 0", "10 % 0", "10 / 0.0"])
def test_zero_divisor_variants_are_detected(expr):
    assert "Division by literal zero" in titles(f"def f():\n    return {expr}\n")


def test_mutable_default_argument():
    source = "def collect(item, bucket=[]):\n    bucket.append(item)\n    return bucket\n"
    found = heuristic_audit(source, "a.py")
    assert [f.title for f in found] == [
        "Mutable default argument is shared between calls"
    ]
    assert found[0].severity == "HIGH"


@pytest.mark.parametrize("default", ["{}", "set()", "dict()", "list()"])
def test_mutable_default_variants(default):
    source = f"def f(x={default}):\n    return x\n"
    assert "Mutable default argument is shared between calls" in titles(source)


def test_immutable_default_is_not_flagged():
    source = "def f(x=0, y='s', z=None, w=()):\n    return x\n"
    assert heuristic_audit(source, "a.py") == []


def test_bare_except_is_flagged():
    source = "def f():\n    try:\n        pass\n    except:\n        pass\n"
    found = titles(source)
    assert "Bare except swallows every exception" in found


def test_except_pass_is_flagged_as_smell():
    source = (
        "def f():\n"
        "    try:\n"
        "        g()\n"
        "    except ValueError:\n"
        "        pass\n"
    )
    found = heuristic_audit(source, "a.py")
    assert [f.title for f in found] == ["Exception silently swallowed by 'pass'"]
    assert found[0].kind == DiagnosticKind.CODE_SMELL


def test_except_that_handles_is_not_flagged():
    source = (
        "def f():\n"
        "    try:\n"
        "        g()\n"
        "    except ValueError:\n"
        "        log.warning('bad')\n"
    )
    assert heuristic_audit(source, "a.py") == []


@pytest.mark.parametrize("expr", ["x == None", "x != None", "x == True", "x != False"])
def test_equality_against_singletons(expr):
    source = f"def f(x):\n    return {expr}\n"
    assert "Identity compared with '==' instead of 'is'" in titles(source)


def test_equality_against_number_is_not_flagged():
    assert heuristic_audit("def f(x):\n    return x == 0\n", "a.py") == []


def test_unreachable_code_after_return():
    source = "def f():\n    return 1\n    print('never')\n"
    found = heuristic_audit(source, "a.py")
    assert [f.title for f in found] == [
        "Unreachable code after a terminating statement"
    ]
    assert found[0].line == 3


def test_nested_definition_after_return_is_not_unreachable_noise():
    source = "def f():\n    return 1\n\ndef g():\n    return 2\n"
    assert heuristic_audit(source, "a.py") == []


def test_assert_used_to_validate_a_parameter():
    source = "def f(x):\n    assert x > 0\n    return x\n"
    assert "'assert' used to validate a parameter" in titles(source)


def test_assert_on_internal_state_is_not_reported():
    """An assert on `self` is a debugging invariant, the idiomatic use.

    Flagging those produced 635 findings on 219k lines of third-party code —
    2.9 per KLOC of noise, and the reason the rule no longer fires on them.
    """
    source = (
        "class Counter:\n"
        "    def bump(self):\n"
        "        assert self._value >= 0\n"
        "        self._value += 1\n"
    )
    assert "'assert' used to validate a parameter" not in titles(source)


def test_assert_at_module_level_is_not_reported():
    assert titles("assert 1 + 1 == 2\n") == []


# ── Context-sensitive rules: `assert` in test code is not a defect ──────────

ASSERT_SOURCE = (
    "def withdraw(balance, amount):\n"
    "    assert amount > 0\n"
    "    return balance - amount\n"
)


def test_assert_is_flagged_in_library_code():
    assert "'assert' used to validate a parameter" in titles(
        ASSERT_SOURCE, filename="src/bank.py"
    )


@pytest.mark.parametrize(
    "filename",
    [
        "tests/test_bank.py",
        "test_bank.py",
        "pkg/tests/test_bank.py",
        "conftest.py",
        "bank_test.py",
        "tests\\test_bank.py",
    ],
)
def test_assert_is_not_flagged_in_test_files(filename):
    """`assert` is the primary idiom in pytest — flagging it is a category error."""
    assert heuristic_audit(ASSERT_SOURCE, filename) == []


def test_assert_exemption_is_file_based_not_name_based():
    """A production `test_connection()` must not be silenced by its name.

    Keying the exemption on a function name starting with `test` would hide real
    assert-guards in library code, so the rule looks at the file path only.
    """
    source = "def test_connection(port):\n    assert port > 0\n"
    assert "'assert' used to validate a parameter" in titles(
        source, filename="src/net.py"
    )


def test_while_true_without_exit():
    source = "def f():\n    while True:\n        g()\n"
    assert "'while True' without any exit path" in titles(source)


def test_while_true_with_break_is_fine():
    source = "def f():\n    while True:\n        break\n"
    assert heuristic_audit(source, "a.py") == []


def test_inconsistent_returns():
    source = "def f(x):\n    if x:\n        return 1\n    return\n"
    assert "Function returns a value on some paths and None on others" in titles(source)


def test_consistent_returns_are_not_flagged():
    source = "def f(x):\n    if x:\n        return 1\n    return 2\n"
    assert heuristic_audit(source, "a.py") == []


@pytest.mark.parametrize("call", ["eval('1+1')", "exec('x=1')", "__import__('os')"])
def test_dynamic_execution_is_flagged_for_review(call):
    """MEDIUM, like Bandit B102/B307, not HIGH.

    Measured on third-party code a coverage tool legitimately compiles and
    execs; rating that HIGH teaches readers to ignore the rule. The HIGH rating
    is reserved for the taint pass, which proves a source→sink flow.
    """
    found = heuristic_audit(f"def f():\n    return {call}\n", "a.py")
    assert found[0].kind == DiagnosticKind.CODE_SMELL
    assert found[0].severity == "MEDIUM"
    assert "Dynamic code execution" in found[0].title


def test_os_system_is_a_vulnerability():
    source = "import os\ndef f(cmd):\n    return os.system(cmd)\n"
    assert "Shell command construction via 'os.system()'" in titles(source)


def test_subprocess_shell_true_is_a_vulnerability():
    source = (
        "import subprocess\n"
        "def f(branch):\n"
        "    return subprocess.run(f'git log {branch}', shell=True)\n"
    )
    assert "subprocess call with shell=True" in titles(source)


def test_subprocess_without_shell_is_not_flagged():
    source = "import subprocess\ndef f():\n    return subprocess.run(['ls'], check=True)\n"
    assert heuristic_audit(source, "a.py") == []


def test_pickle_load_is_a_vulnerability():
    source = "import pickle\ndef f(blob):\n    return pickle.loads(blob)\n"
    assert "Unpickling data executes arbitrary code" in titles(source)


def test_yaml_load_without_loader():
    source = "import yaml\ndef f(text):\n    return yaml.load(text)\n"
    assert "yaml.load() without an explicit safe Loader" in titles(source)


def test_yaml_load_with_safe_loader_is_fine():
    source = "import yaml\ndef f(text):\n    return yaml.load(text, Loader=yaml.SafeLoader)\n"
    assert heuristic_audit(source, "a.py") == []


# ── Baseline: clean code produces nothing ────────────────────────────────────

CLEAN_SOURCE = '''\
"""A module with no planted defects."""

import math


def add(a: int, b: int) -> int:
    """Add two numbers."""
    return a + b


def safe_div(a: float, b: float) -> float:
    if b == 0:
        raise ValueError("division by zero")
    return a / b


class Counter:
    def __init__(self) -> None:
        self._value = 0

    def increment(self, by: int = 1) -> int:
        self._value += by
        return self._value
'''


def test_clean_python_source_has_no_findings():
    assert heuristic_audit(CLEAN_SOURCE, "clean.py") == []


# ── Language-agnostic textual pass ───────────────────────────────────────────


def test_markers_are_off_by_default():
    """TODO/XXX/FIXME are not defects; on 219k lines of third-party code they
    added 115 findings to the noise floor for no actionable value."""
    source = "def f():\n    # TODO: handle this\n    return 1\n"
    assert heuristic_audit(source, "a.py") == []


def test_marker_is_reported_when_opted_in():
    found = heuristic_audit(
        "def f():\n    # TODO: handle this\n    return 1\n",
        "a.py",
        include_markers=True,
    )
    assert [f.title for f in found] == ["Unresolved TODO marker"]
    assert found[0].severity == "LOW"


def test_todo_inside_a_string_literal_is_not_a_marker():
    """A file that merely *mentions* the marker must not report itself."""
    source = 'MARKERS = r"\\b(TODO|FIXME|XXX|HACK)\\b"\n'
    assert heuristic_audit(source, "a.py") == []


def test_todo_inside_a_docstring_is_not_a_marker():
    source = 'def f():\n    """Handles TODO items."""\n    return 1\n'
    assert heuristic_audit(source, "a.py") == []


def test_non_python_todo_inside_a_string_is_not_a_marker():
    source = 'const char* s = "TODO later";\n'
    assert heuristic_audit(source, "a.cpp", language="cpp") == []


def test_non_python_division_by_zero():
    source = "int f() {\n    return 10 / 0;\n}\n"
    found = heuristic_audit(source, "a.cpp", language="cpp")
    assert [f.title for f in found] == ["Division by literal zero"]
    assert found[0].line == 2


def test_non_python_comments_are_not_code():
    source = "// 10 / 0 is illegal\nint f() { return 1; }\n"
    assert heuristic_audit(source, "a.cpp", language="cpp") == []


# ── Contract details ─────────────────────────────────────────────────────────


def test_syntax_error_is_reported_instead_of_crashing():
    found = heuristic_audit("def f(:\n", "broken.py")
    assert len(found) == 1
    assert found[0].title == "File does not parse"
    assert found[0].severity == "HIGH"


def test_deeply_nested_source_does_not_crash_the_scanner():
    """A generated file with a huge nested expression must not abort the scan.

    Found by scanning a real codebase: sympy's resolvent_lookup.py overflows the
    recursive AST walk with RecursionError. Crashing the whole audit on one
    pathological file is unacceptable, so the file is reported as unanalysed —
    visibly, rather than silently counted as clean.
    """
    source = "x = " + " + ".join(["1"] * 5000) + "\n"
    found = heuristic_audit(source, "deep.py")
    assert [f.title for f in found] == ["File too deeply nested to analyse"]
    assert "not a clean result" in found[0].description or found[0].severity == "LOW"


def test_function_filter_keeps_only_requested_scope():
    source = (
        "def bad():\n    return 1 / 0\n"
        "def worse():\n    return 2 / 0\n"
    )
    found = heuristic_audit(source, "a.py", functions=["bad"])
    assert [f.function for f in found] == ["bad"]


def test_non_string_source_is_rejected():
    with pytest.raises(TypeError):
        heuristic_audit(b"def f(): pass")  # type: ignore[arg-type]


def test_findings_are_ordered_by_line():
    source = "def f():\n    assert True\n    return 1 / 0\n"
    lines = [f.line for f in heuristic_audit(source, "a.py")]
    assert lines == sorted(lines)


def test_findings_are_capped():
    source = "".join(f"def f{i}():\n    return 1 / 0\n" for i in range(MAX_FINDINGS + 50))
    assert len(heuristic_audit(source, "many.py")) <= MAX_FINDINGS


# ── Integration with the library API ────────────────────────────────────────


def test_audit_source_without_provider_uses_heuristics():
    result = audit_source("def f():\n    return 1 / 0\n", filename="a.py")
    assert [f.title for f in result.findings] == ["Division by literal zero"]


def test_audit_source_offline_flag_forces_heuristics_even_with_provider():
    class _ExplodingProvider:
        def complete(self, system_prompt, user_prompt):  # pragma: no cover
            raise AssertionError("provider must not be called in offline mode")

    result = audit_source(
        "def f():\n    return 1 / 0\n",
        filename="a.py",
        provider=_ExplodingProvider(),
        offline=True,
    )
    assert [f.title for f in result.findings] == ["Division by literal zero"]
