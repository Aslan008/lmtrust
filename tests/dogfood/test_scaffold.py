# test_scaffold.py — LMTrust blind-spot tests for scaffold.py
# Tests the scaffold generator itself: extract_functions, auto_detect_layers,
# scaffold_tests, _generate_skeleton, _detect_stateful_classes, _detect_file_io.
# Layers covered: L0, L1, L2, L4, L5, L9.

from __future__ import annotations

import ast
import textwrap
from pathlib import Path

import pytest

from lmtrust.scaffold import (
    FunctionInfo,
    ScaffoldResult,
    _detect_file_io,
    _detect_stateful_classes,
    _generate_skeleton,
    auto_detect_layers,
    extract_functions,
    scaffold_tests,
)


# ── Helpers ──────────────────────────────────────────────────────────────────


def _write_source(tmp_path: Path, source: str, name: str = "sample.py") -> Path:
    """Write *source* to a temp file and return its path."""
    p = tmp_path / name
    p.write_text(textwrap.dedent(source), encoding="utf-8")
    return p


# ── L0: Smoke ────────────────────────────────────────────────────────────────


@pytest.mark.lmtrust(layer="L0", direction="D1")
def test_extract_functions_is_callable():
    """extract_functions must be callable and accept a string."""
    result = extract_functions("def f():\n    pass\n")
    assert isinstance(result, list)


@pytest.mark.lmtrust(layer="L0", direction="D1")
def test_scaffold_tests_is_callable(tmp_path):
    """scaffold_tests must be callable and return a ScaffoldResult."""
    src = _write_source(tmp_path, "def f():\n    pass\n")
    result = scaffold_tests(src, output_dir=tmp_path / "out", layers="L0,L1")
    assert isinstance(result, ScaffoldResult)


# ── L1: Contract ─────────────────────────────────────────────────────────────


@pytest.mark.lmtrust(layer="L1", direction="D7")
def test_extract_functions_returns_functioninfo_with_required_fields():
    """Each item must be a FunctionInfo with name, params, is_method."""
    source = "def add(a, b):\n    return a + b\n"
    funcs = extract_functions(source)
    assert len(funcs) == 1
    f = funcs[0]
    assert isinstance(f, FunctionInfo)
    assert f.name == "add"
    assert f.params == ["a", "b"]
    assert f.is_method is False


@pytest.mark.lmtrust(layer="L1", direction="D7")
def test_extract_functions_method_has_is_method_true_and_class_name():
    """Methods must have is_method=True and a non-empty class_name."""
    source = textwrap.dedent(
        """
        class Foo:
            def bar(self, x):
                return x
        """
    )
    funcs = extract_functions(source)
    methods = [f for f in funcs if f.is_method]
    assert len(methods) == 1
    m = methods[0]
    assert m.name == "bar"
    assert m.is_method is True
    assert m.class_name == "Foo"
    # self must be excluded from params
    assert m.params == ["x"]


@pytest.mark.lmtrust(layer="L1", direction="D7")
def test_scaffold_tests_result_has_layers_and_output_file(tmp_path):
    """ScaffoldResult must expose layers and output_file fields."""
    src = _write_source(tmp_path, "def g():\n    pass\n", "sample_g.py")
    result = scaffold_tests(src, output_dir=tmp_path / "out", layers="L0,L9")
    assert result.layers == ["L0", "L9"]
    assert result.output_file != ""
    assert Path(result.output_file).exists()


# ── L2: Boundary ─────────────────────────────────────────────────────────────


@pytest.mark.lmtrust(layer="L2", direction="D1")
def test_extract_functions_empty_source_returns_empty_list():
    """An empty source string must produce zero functions."""
    assert extract_functions("") == []


@pytest.mark.lmtrust(layer="L2", direction="D1")
def test_extract_functions_single_function():
    """A single top-level function must produce exactly one FunctionInfo."""
    funcs = extract_functions("def only():\n    pass\n")
    assert len(funcs) == 1
    assert funcs[0].name == "only"


@pytest.mark.lmtrust(layer="L2", direction="D1")
def test_extract_functions_function_with_no_params():
    """A function with zero params must have an empty params list."""
    funcs = extract_functions("def noargs():\n    return 1\n")
    assert funcs[0].params == []


@pytest.mark.lmtrust(layer="L2", direction="D1")
def test_extract_functions_function_with_many_params():
    """A function with many params must preserve all of them in order."""
    source = "def many(a, b, c, d, e, f, g):\n    return a\n"
    funcs = extract_functions(source)
    assert funcs[0].params == ["a", "b", "c", "d", "e", "f", "g"]


@pytest.mark.lmtrust(layer="L2", direction="D1")
def test_extract_functions_class_with_many_methods():
    """A class with many methods must produce one FunctionInfo per method."""
    source = textwrap.dedent(
        """
        class Big:
            def m1(self): pass
            def m2(self): pass
            def m3(self): pass
            def m4(self): pass
        """
    )
    funcs = extract_functions(source)
    methods = [f for f in funcs if f.is_method]
    assert len(methods) == 4
    assert {m.name for m in methods} == {"m1", "m2", "m3", "m4"}


# ── L4: Adversarial ──────────────────────────────────────────────────────────


@pytest.mark.lmtrust(layer="L4", direction="D4")
def test_extract_functions_syntax_error_raises_valueerror():
    """Malformed Python source must raise ValueError (wrapping SyntaxError), not silently return []."""
    with pytest.raises(ValueError, match="Source has syntax errors"):
        extract_functions("def broken(:\n    pass\n")


@pytest.mark.lmtrust(layer="L4", direction="D7")
def test_extract_functions_function_named_test_prefix():
    """A function whose name starts with 'test_' must still be extracted."""
    funcs = extract_functions("def test_helper():\n    pass\n")
    assert any(f.name == "test_helper" for f in funcs)


@pytest.mark.lmtrust(layer="L4", direction="D2")
def test_extract_functions_nested_classes_methods_extracted():
    """Methods inside a nested class must be extracted with correct class_name."""
    source = textwrap.dedent(
        """
        class Outer:
            class Inner:
                def deep(self):
                    return 0
        """
    )
    funcs = extract_functions(source)
    deep = [f for f in funcs if f.name == "deep"]
    assert len(deep) == 1
    # class_name should be the immediate enclosing class (Inner)
    assert deep[0].class_name == "Inner"


@pytest.mark.lmtrust(layer="L4", direction="D2")
def test_detect_stateful_classes_init_without_state_returns_false():
    """A class with __init__ that does NOT assign self.* must not be stateful."""
    source = textwrap.dedent(
        """
        class NoState:
            def __init__(self):
                print("hello")
        """
    )
    tree = ast.parse(source)
    assert _detect_stateful_classes(tree) is False


@pytest.mark.lmtrust(layer="L4", direction="D1")
def test_extract_functions_lambda_not_collected():
    """Lambdas are not FunctionDef nodes and must NOT appear in the result."""
    source = "f = lambda x: x + 1\n"
    funcs = extract_functions(source)
    assert funcs == []


# ── L5: State ────────────────────────────────────────────────────────────────


@pytest.mark.lmtrust(layer="L5", direction="D3")
def test_scaffold_tests_creates_output_dir_if_not_exists(tmp_path):
    """scaffold_tests must create the output directory when it doesn't exist."""
    src = _write_source(tmp_path, "def f():\n    pass\n")
    out_dir = tmp_path / "deep" / "nested" / "out"
    assert not out_dir.exists()
    result = scaffold_tests(src, output_dir=out_dir, layers="L0")
    assert out_dir.exists()
    assert Path(result.output_file).exists()


@pytest.mark.lmtrust(layer="L5", direction="D3")
def test_scaffold_tests_overwrites_existing_file(tmp_path):
    """scaffold_tests must overwrite a pre-existing output file."""
    src = _write_source(tmp_path, "def f():\n    pass\n")
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    test_file = out_dir / "test_sample.py"
    test_file.write_text("OLD CONTENT", encoding="utf-8")
    scaffold_tests(src, output_dir=out_dir, layers="L0")
    content = test_file.read_text(encoding="utf-8")
    assert "OLD CONTENT" not in content
    # The new skeleton must reference the function name
    assert "f(" in content or "def f" in content or "f)" in content


@pytest.mark.lmtrust(layer="L5", direction="D7")
def test_scaffold_tests_layers_source_explicit_vs_auto(tmp_path):
    """layers_source must be 'explicit' when layers given, 'auto' otherwise."""
    src = _write_source(tmp_path, "def f():\n    pass\n")
    explicit = scaffold_tests(src, output_dir=tmp_path / "e", layers="L0,L1")
    assert explicit.layers_source == "explicit"
    auto = scaffold_tests(src, output_dir=tmp_path / "a")
    assert auto.layers_source == "auto"


@pytest.mark.lmtrust(layer="L5", direction="D2")
def test_detect_stateful_classes_with_self_assignment_returns_true():
    """A class that assigns self.x must be detected as stateful."""
    source = textwrap.dedent(
        """
        class Counter:
            def __init__(self):
                self.count = 0
        """
    )
    tree = ast.parse(source)
    assert _detect_stateful_classes(tree) is True


# ── L9: Negative Space ───────────────────────────────────────────────────────


@pytest.mark.lmtrust(layer="L9", direction="D3")
def test_extract_functions_does_not_collect_assignments():
    """Top-level assignments must NOT be collected as functions."""
    source = textwrap.dedent(
        """
        x = 42
        y = [1, 2, 3]
        def real():
            return x
        """
    )
    funcs = extract_functions(source)
    names = [f.name for f in funcs]
    assert names == ["real"]
    assert "x" not in names
    assert "y" not in names


@pytest.mark.lmtrust(layer="L9", direction="D3")
def test_generate_skeleton_contains_placeholders_not_real_assertions():
    """The skeleton must contain TODO placeholders, not real assert statements."""
    funcs = [FunctionInfo(name="foo", params=["a"], is_method=False, lineno=1)]
    content = _generate_skeleton(funcs, ["L0"], "sample")
    assert "TODO" in content
    # Real assertions are commented out (prefixed with '#'), not active
    for line in content.splitlines():
        stripped = line.strip()
        if stripped.startswith("assert "):
            pytest.fail(f"Unexpected active assertion in skeleton: {stripped}")


@pytest.mark.lmtrust(layer="L9", direction="D10")
def test_auto_detect_layers_no_duplicate_layers():
    """auto_detect_layers must never return duplicate layer identifiers."""
    # Source that triggers state, io, and pure-function branches simultaneously
    source = textwrap.dedent(
        """
        class Repo:
            def __init__(self):
                self.data = {}
            def save(self):
                with open("f.txt", "w") as fh:
                    fh.write("x")

        def util(x):
            return x * 2
        """
    )
    layers = auto_detect_layers(source)
    assert len(layers) == len(set(layers)), f"Duplicate layers: {layers}"


@pytest.mark.lmtrust(layer="L9", direction="D3")
def test_detect_file_io_returns_false_for_no_io():
    """Source without any file I/O patterns must return False."""
    tree = ast.parse("def f(x):\n    return x + 1\n")
    assert _detect_file_io(tree) is False


@pytest.mark.lmtrust(layer="L9", direction="D3")
def test_detect_file_io_returns_true_for_open_call():
    """Source with an open() call must be detected as having file I/O."""
    tree = ast.parse('def f():\n    open("x.txt")\n')
    assert _detect_file_io(tree) is True