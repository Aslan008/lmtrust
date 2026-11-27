"""test_audit_dogfood_fixes.py — Rigorous verification of dogfood-discovered bug fixes.

Mathematical & logical invariants:
1. diff._parse_hunk_new_lines maps pure deletions (count=0) to the deletion locus.
2. mutation._apply correctly calculates UTF-8 character offsets from byte offsets on non-ASCII lines.
3. taint_audit detects forwarding through keyword arguments and positional-only arguments.
4. taint_audit conservative join preserves variables tainted in if/try/with branches.
5. heuristics.visit_Compare satisfies symmetry of equality (flags None == x as well as x == None).
6. profiles.python.PythonProfile preserves nested class/function qualifiers.
7. audit.run_audit discovers .lean files during directory scans.
8. generate._extract_markers is invariant to keyword argument order.
"""

from __future__ import annotations

import ast
import textwrap

import pytest

from lmtrust.audit import run_audit
from lmtrust.diff import _functions_containing_lines, _parse_hunk_new_lines
from lmtrust.generate import _extract_markers
from lmtrust.heuristics import heuristic_audit
from lmtrust.mutation import _apply, generate_mutants
from lmtrust.profiles.python import PythonProfile
from lmtrust.taint import taint_audit

# ── 1. diff.py: Pure deletion hunks ──────────────────────────────────────────


def test_diff_parse_hunk_deletion_line():
    """Hunk @@ -10,3 +9,0 @@ must map to line 9, not empty."""
    diff = "@@ -10,3 +9,0 @@\n-    a\n-    b\n-    c\n"
    lines = _parse_hunk_new_lines(diff)
    assert lines == [9], f"Expected line 9 for deletion locus, got {lines}"


def test_diff_pure_deletion_inside_function(tmp_path):
    """Deleting lines inside a function must report the function as changed."""
    file_path = tmp_path / "mod.py"
    file_path.write_text(
        textwrap.dedent("""\
            def compute(x):
                return x
        """),
        encoding="utf-8",
    )
    # diff where 3 lines were deleted inside compute, new file has return at line 2
    diff = (
        f"--- a/{file_path.name}\n"
        f"+++ b/{file_path.name}\n"
        f"@@ -2,3 +2,0 @@\n"
        f"-    y = x + 1\n"
        f"-    z = y * 2\n"
        f"-    return z\n"
    )
    changed_lines = _parse_hunk_new_lines(diff)
    funcs = _functions_containing_lines(file_path, changed_lines)
    assert "compute" in funcs, f"Expected compute to be detected, got {funcs}"


# ── 2. mutation.py: UTF-8 character vs byte offsets in _apply ────────────────


def test_mutation_apply_handles_multibyte_utf8_on_same_line():
    """Applying a mutant after Cyrillic characters must not return None or eat tokens."""
    # 6 Cyrillic chars = 12 bytes. Slicing with raw byte offsets would cause shift
    source = 'x = "\u043f\u0440\u0438\u0432\u0435\u0442" + "1"\n'
    mutants = generate_mutants(source)
    assert len(mutants) >= 2, "Expected at least 2 mutants for addition and string"

    for mutant in mutants:
        applied = _apply(source, mutant)
        assert applied is not None, f"Mutant {mutant.operator} failed to apply (returned None)"
        # Every applied mutant must be valid Python syntax
        ast.parse(applied)


# ── 3. taint.py: Keyword arg & posonlyarg forwarding ─────────────────────────


def test_taint_forwarding_via_keyword_arg():
    """Tainted input passed via keyword argument must be flagged."""
    source = textwrap.dedent("""\
        import os

        def execute_cmd(cmd):
            os.system(cmd)

        def handler():
            user_val = input()
            execute_cmd(cmd=user_val)
    """)
    findings = taint_audit(source)
    assert len(findings) == 1
    assert "reaches a sink through 'execute_cmd()'" in findings[0].title
    assert findings[0].function == "handler"


def test_taint_forwarding_posonlyargs():
    """Tainted input passed to positional-only parameter must be flagged."""
    source = textwrap.dedent("""\
        import os

        def run(cmd, /):
            os.system(cmd)

        def handler():
            x = input()
            run(x)
    """)
    findings = taint_audit(source)
    assert len(findings) == 1
    assert "reaches a sink through 'run()'" in findings[0].title


# ── 4. taint.py: Branch join preserves taint facts ───────────────────────────


def test_taint_preserved_across_if_block():
    """Variable tainted inside an if-statement must remain tainted after join."""
    source = textwrap.dedent("""\
        import os

        def handler(flag):
            if flag:
                cmd = input()
            else:
                cmd = "default"
            os.system(cmd)
    """)
    findings = taint_audit(source)
    assert any("Untrusted input reaches 'os.system()'" in f.title for f in findings)


def test_taint_preserved_across_try_block():
    """Variable tainted inside a try-block must remain tainted after join."""
    source = textwrap.dedent("""\
        import os

        def handler():
            try:
                cmd = input()
            except Exception:
                cmd = "safe"
            os.system(cmd)
    """)
    findings = taint_audit(source)
    assert any("Untrusted input reaches 'os.system()'" in f.title for f in findings)


# ── 5. heuristics.py: Symmetry of singleton equality comparison ──────────────


@pytest.mark.parametrize("expr", ["None == x", "True == x", "False != x"])
def test_heuristics_detects_lhs_singleton_equality(expr):
    """LHS singleton comparison (e.g. None == x) must be detected identically to x == None."""
    source = f"def f(x):\n    return {expr}\n"
    findings = heuristic_audit(source, "test.py")
    titles = [f.title for f in findings]
    assert "Identity compared with '==' instead of 'is'" in titles


# ── 6. profiles/python.py: Nested scopes qualified correctly ────────────────


def test_python_profile_functions_containing_lines_nested():
    """PythonProfile.functions_containing_lines must qualify Outer.Inner.method."""
    source = textwrap.dedent("""\
        class Outer:
            class Inner:
                def method(self):
                    return 42
    """)
    profile = PythonProfile()
    # Line 4 is 'return 42' inside Outer.Inner.method
    funcs = profile.functions_containing_lines(source, [4])
    assert funcs == ["Outer.Inner.method"], f"Expected Outer.Inner.method, got {funcs}"


# ── 7. audit.py: Directory scan includes .lean files ─────────────────────────


def test_audit_directory_scan_includes_lean_files(tmp_path):
    """run_audit on a directory must discover .lean files."""
    lean_file = tmp_path / "Spec.lean"
    lean_file.write_text("def x : Nat := 0 / 0\n", encoding="utf-8")
    results = run_audit(tmp_path, offline=True, recursive=False)
    filenames = [r.source_file.replace("\\", "/").rsplit("/", 1)[-1] for r in results]
    assert "Spec.lean" in filenames


# ── 8. generate.py: Marker extraction invariant to kwarg order ──────────────


def test_generate_extract_markers_direction_first():
    """_extract_markers must extract (L4, D1) when direction comes before layer."""
    code = '@pytest.mark.lmtrust(direction="D1", layer="L4")\ndef test_something(): pass\n'
    markers = _extract_markers(code)
    assert markers == [("L4", "D1")]
