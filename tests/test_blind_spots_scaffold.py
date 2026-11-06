"""Tests for lmtrust.scaffold — covering blind spots B16–B19 plus baseline layers.

This test file documents both intended behavior and known blind spots in the
scaffold module.  The blind-spot tests (B16–B19) are explicitly labelled so
they can be tracked if the underlying issues are fixed.
"""

import ast
import sys

import pytest

from lmtrust.scaffold import (
    extract_functions,
    _extract_params,
    auto_detect_layers,
    _detect_stateful_classes,
    _detect_file_io,
    _detect_pure_functions,
    _load_template,
    _generate_skeleton,
    scaffold_tests,
    FunctionInfo,
    ScaffoldResult,
    ALL_LAYERS,
)


# ── L0 Smoke ──────────────────────────────────────────────────────────────────


def test_extract_functions_empty_source_returns_empty_list():
    """L0 smoke: extract_functions with empty source returns empty list."""
    result = extract_functions("")
    assert result == []
    assert isinstance(result, list)


# ── L1 Contract ───────────────────────────────────────────────────────────────


def test_extract_functions_simple_function():
    """L1 contract: a simple top-level function returns FunctionInfo with correct name and params."""
    source = "def add(a, b):\n    return a + b\n"
    result = extract_functions(source)
    assert len(result) == 1
    func = result[0]
    assert isinstance(func, FunctionInfo)
    assert func.name == "add"
    assert func.params == ["a", "b"]
    assert func.is_method is False
    assert func.class_name == ""
    assert func.lineno > 0


def test_extract_functions_class_method():
    """L1 contract: a class method has is_method=True and class_name set."""
    source = "class Foo:\n    def bar(self, x):\n        return x\n"
    result = extract_functions(source)
    assert len(result) == 1
    func = result[0]
    assert isinstance(func, FunctionInfo)
    assert func.name == "bar"
    assert func.is_method is True
    assert func.class_name == "Foo"
    assert func.params == ["x"]


# ── L2 Boundary ───────────────────────────────────────────────────────────────


def test_extract_functions_syntax_error_raises_value_error():
    """L2 boundary: extract_functions wraps SyntaxError into ValueError."""
    source = "def broken(:\n"
    with pytest.raises(ValueError):
        extract_functions(source)


def test_extract_params_excludes_self_and_cls():
    """L2 boundary: _extract_params excludes 'self' and 'cls' from the params list."""
    source = "class C:\n    def m(self, a, cls):\n        pass\n"
    tree = ast.parse(source)
    func_node = tree.body[0].body[0]  # the method ``m``
    params = _extract_params(func_node)
    assert "self" not in params
    assert "cls" not in params
    assert "a" in params


# ── L4 Adversarial ────────────────────────────────────────────────────────────


def test_detect_stateful_classes_with_self_assignment_returns_true():
    """L4 adversarial: a class that assigns self.x = ... is detected as stateful."""
    source = "class C:\n    def __init__(self):\n        self.x = 1\n"
    tree = ast.parse(source)
    assert _detect_stateful_classes(tree) is True


def test_detect_stateful_classes_no_self_assignment_returns_false():
    """L4 adversarial: a class with no self.* assignments is not stateful."""
    source = "class C:\n    def m(self):\n        return 42\n"
    tree = ast.parse(source)
    assert _detect_stateful_classes(tree) is False


def test_detect_file_io_with_open_call_returns_true():
    """L4 adversarial: an open() call is detected as file I/O."""
    source = "def f():\n    fh = open('file.txt')\n    return fh\n"
    tree = ast.parse(source)
    assert _detect_file_io(tree) is True


def test_detect_file_io_no_io_returns_false():
    """L4 adversarial: source without any file I/O patterns returns False."""
    source = "def f():\n    return 42\n"
    tree = ast.parse(source)
    assert _detect_file_io(tree) is False


def test_detect_pure_functions_with_top_level_function_returns_true():
    """L4 adversarial: a top-level function is detected as a pure-function candidate."""
    source = "def f(x):\n    return x\n"
    tree = ast.parse(source)
    assert _detect_pure_functions(tree) is True


def test_detect_pure_functions_no_functions_returns_false():
    """L4 adversarial: source with no top-level functions returns False."""
    source = "x = 1\n"
    tree = ast.parse(source)
    assert _detect_pure_functions(tree) is False


# ── L9 Negative ───────────────────────────────────────────────────────────────


def test_auto_detect_layers_always_includes_l0_l1_l9():
    """L9 negative: auto_detect_layers always includes L0, L1, and L9."""
    source = "x = 1\n"
    layers = auto_detect_layers(source)
    assert "L0" in layers
    assert "L1" in layers
    assert "L9" in layers


def test_scaffold_tests_nonexistent_source_raises_filenotfounderror(tmp_path):
    """L9 negative: scaffold_tests with a non-existent source file raises FileNotFoundError."""
    with pytest.raises(FileNotFoundError):
        scaffold_tests(tmp_path / "nonexistent_source.py", output_dir=tmp_path / "out")


def test_load_template_invalid_layer_returns_empty_string():
    """L9 negative: _load_template with an invalid layer (e.g. 'L99') returns empty string."""
    result = _load_template("L99")
    assert result == ""


# ── B16 (HIGH): auto_detect_layers does not catch SyntaxError ─────────────────


def test_auto_detect_layers_syntax_error_raises_valueerror():
    """B16 (FIXED): auto_detect_layers now wraps SyntaxError into ValueError,
    consistent with extract_functions.
    """
    source = "def broken(:\n"
    with pytest.raises(ValueError):
        auto_detect_layers(source)


# ── B17 (MEDIUM): _extract_params silently drops *args and **kwargs ───────────


def test_extract_params_includes_varargs_and_kwargs():
    """B17 (FIXED): _extract_params now includes *args and **kwargs
    so the generated test skeleton knows about variadic parameters.
    """
    source = "def f(a, *args, **kwargs):\n    pass\n"
    tree = ast.parse(source)
    func_node = tree.body[0]
    params = _extract_params(func_node)
    assert "*args" in params
    assert "**kwargs" in params
    assert params == ["a", "*args", "**kwargs"]


# ── B18 (MEDIUM): scaffold_tests catches wrong exception for file-as-dir ──────


def test_scaffold_tests_output_dir_is_file_raises_notadirerror(tmp_path):
    """B18 (MEDIUM): scaffold_tests catches FileExistsError but mkdir raises NotADirectoryError.

    When output_dir points to an existing file, Path.mkdir(parents=True,
    exist_ok=True) raises NotADirectoryError on POSIX systems, which is NOT
    caught by the ``except FileExistsError`` clause and therefore propagates
    to the caller.

    On Windows, the same operation raises FileExistsError (WinError 183),
    which IS caught by the except clause and re-raised as ValueError.
    The blind spot (wrong exception type caught) only manifests on POSIX.
    """
    # Create a valid source file so we get past the early checks
    source_file = tmp_path / "source.py"
    source_file.write_text("def f(x):\n    return x\n", encoding="utf-8")

    # Create a regular file where the output directory should be
    output_as_file = tmp_path / "output_is_file"
    output_as_file.write_text("I am a file, not a directory", encoding="utf-8")

    if sys.platform == "win32":
        # On Windows, FileExistsError is raised and caught → re-raised as ValueError
        with pytest.raises(ValueError, match="output_dir exists but is not a directory"):
            scaffold_tests(source_file, output_dir=output_as_file)
    else:
        # On POSIX, NotADirectoryError is raised and NOT caught by the except clause
        with pytest.raises(NotADirectoryError):
            scaffold_tests(source_file, output_dir=output_as_file)


# ── B19 (LOW): _generate_skeleton placeholder test name ───────────────────────


def test_generate_skeleton_contains_placeholder():
    """B19 (LOW): _generate_skeleton line 284 uses ``{ 'placeholder'}`` in the f-string.

    The expression inside the braces has a leading space (``{ 'placeholder'}``)
    which is a code smell.  The generated test method name contains the literal
    word ``placeholder``.
    """
    functions = [
        FunctionInfo(name="my_func", params=["x"], is_method=False, lineno=1),
    ]
    content = _generate_skeleton(functions, ["L0"], "example")
    # The word 'placeholder' must appear in the generated skeleton
    assert "placeholder" in content
    # Verify the test method line is generated
    assert "test_my_func" in content