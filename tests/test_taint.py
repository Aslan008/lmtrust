"""test_taint.py — one-level interprocedural taint analysis.

The rules it replaces match a source and a sink on the same line. These tests
pin the cases those rules cannot see — the value that travels through a variable
or across a function boundary — and, just as importantly, the clean cases that
must stay quiet so the analysis is usable.
"""

from __future__ import annotations

import pytest

from lmtrust.analyze import DiagnosticKind
from lmtrust.taint import taint_audit


def titles(source: str) -> list[str]:
    return [f.title for f in taint_audit(source, "m.py")]


# ── intra-function flows ────────────────────────────────────────────────────


def test_source_directly_into_a_sink():
    source = "def handler():\n    return eval(input())\n"
    found = taint_audit(source)
    assert len(found) == 1
    assert "Untrusted input reaches 'eval()'" in found[0].title
    assert found[0].kind == DiagnosticKind.VULNERABILITY
    assert found[0].severity == "HIGH"
    assert found[0].function == "handler"


def test_source_through_a_variable():
    source = (
        "import os\n"
        "def run():\n"
        "    name = input()\n"
        "    return os.system('tail -n 5 ' + name)\n"
    )
    assert "Untrusted input reaches 'os.system()'" in titles(source)


def test_source_through_an_fstring():
    source = (
        "import os\n"
        "def run():\n"
        "    user = input()\n"
        "    cmd = f'ls {user}'\n"
        "    return os.system(cmd)\n"
    )
    assert "Untrusted input reaches 'os.system()'" in titles(source)


def test_source_through_a_format_call():
    source = (
        "import os\n"
        "def run():\n"
        "    cmd = 'ls {}'.format(sys.argv[1])\n"
        "    return os.system(cmd)\n"
    )
    assert "Untrusted input reaches 'os.system()'" in titles(source)


def test_environ_hop_into_a_subprocess_shell():
    source = (
        "import os, subprocess\n"
        "def run():\n"
        "    target = os.environ['TARGET']\n"
        "    return subprocess.run('ping ' + target, shell=True)\n"
    )
    assert "Untrusted input reaches 'subprocess.run(shell=True)'" in titles(source)


def test_request_data_into_a_query():
    source = (
        "def handler(request):\n"
        "    sql = 'SELECT * FROM t WHERE id=' + request.args['id']\n"
        "    return cursor.execute(sql)\n"
    )
    assert "Untrusted input reaches 'cursor.execute()'" in titles(source)


def test_taint_survives_a_rebinding_chain():
    source = (
        "import os\n"
        "def run():\n"
        "    a = input()\n"
        "    b = a\n"
        "    c = str(b)\n"
        "    return os.system(c)\n"
    )
    assert "Untrusted input reaches 'os.system()'" in titles(source)


# ── interprocedural flows (the reason this module exists) ───────────────────


def test_input_passed_into_a_function_that_forwards_it_to_a_sink():
    source = (
        "def run_query(sql):\n"
        "    return cursor.execute(sql)\n"
        "\n"
        "def handler():\n"
        "    user = input('query: ')\n"
        "    return run_query(user)\n"
    )
    found = taint_audit(source)
    assert any("through 'run_query()'" in f.title for f in found)
    flow = next(f for f in found if "run_query" in f.title)
    assert flow.function == "handler", "the finding belongs to the caller"
    assert flow.suggested_layer == "L6"


def test_cross_function_flow_needs_an_actual_source():
    """A parameter that reaches a sink is a design smell, not a reportable flow."""
    source = (
        "def run_query(sql):\n"
        "    return cursor.execute(sql)\n"
        "\n"
        "def handler(preset):\n"
        "    return run_query(preset)\n"
    )
    assert taint_audit(source) == []


def test_direct_call_with_a_literal_is_not_a_flow():
    source = (
        "def run_query(sql):\n"
        "    return cursor.execute(sql)\n"
        "\n"
        "def handler():\n"
        "    return run_query('SELECT 1')\n"
    )
    assert taint_audit(source) == []


def test_forwarding_through_the_right_argument_index():
    """Only the parameter that actually reaches the sink counts."""
    source = (
        "def run_query(label, sql):\n"
        "    print(label)\n"
        "    return cursor.execute(sql)\n"
        "\n"
        "def handler():\n"
        "    user = input()\n"
        "    return run_query(user, 'SELECT 1')\n"
    )
    # `user` goes into `label`, which is only printed — not a flow.
    assert taint_audit(source) == []


# ── clean code stays quiet ─────────────────────────────────────────────────


def test_literal_sink_is_not_a_flow():
    source = "import os\ndef run():\n    return os.system('ls -la')\n"
    assert taint_audit(source) == []


def test_sanitized_input_is_not_a_flow():
    source = (
        "import os, shlex\n"
        "def run():\n"
        "    name = shlex.quote(input())\n"
        "    return os.system('ls ' + name)\n"
    )
    assert taint_audit(source) == []


def test_tainted_value_used_only_for_logging_is_not_a_flow():
    source = (
        "import logging\n"
        "def run():\n"
        "    value = input()\n"
        "    logging.info('got %s', value)\n"
        "    return 1\n"
    )
    assert taint_audit(source) == []


def test_comparison_is_not_a_flow():
    source = "def run():\n    return input() == 'yes'\n"
    assert taint_audit(source) == []


# ── contracts ──────────────────────────────────────────────────────────────


def test_syntax_error_yields_no_findings():
    assert taint_audit("def broken(:\n") == []


def test_empty_source_yields_no_findings():
    assert taint_audit("") == []
    assert taint_audit("   \n") == []


def test_non_string_source_is_rejected():
    with pytest.raises(TypeError):
        taint_audit(b"eval(input())")  # type: ignore[arg-type]


def test_the_same_flow_is_reported_once():
    source = (
        "import os\n"
        "def run():\n"
        "    cmd = input()\n"
        "    os.system(cmd)\n"
        "    return os.system(cmd)\n"
    )
    found = taint_audit(source)
    assert len([f for f in found if f.line == 4]) == 1


def test_taint_is_wired_into_the_heuristic_audit():
    """The two passes must combine, not replace each other."""
    from lmtrust.heuristics import heuristic_audit

    source = "def handler():\n    return eval(input())\n"
    all_titles = [f.title for f in heuristic_audit(source, "m.py")]
    assert "Dynamic code execution via 'eval()'" in all_titles
    assert "Untrusted input reaches 'eval()'" in all_titles
