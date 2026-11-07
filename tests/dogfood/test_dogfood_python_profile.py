"""tests/dogfood/test_dogfood_python_profile.py — Deep dogfood tests for PythonProfile.

Tests all methods of PythonProfile (LanguageProfile protocol implementation for Python):
- AST extraction and heuristics
- Test execution and error parsing
- Marker extraction and syntax validation
- Layer auto-detection
- Deriving imports and skeletons
- Runtime heal prompt construction
- Boundary conditions and invalid inputs
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from lmtrust.profile import FunctionInfo, TestError, TestRunResult
from lmtrust.profiles.python import PythonProfile


@pytest.fixture
def py_profile():
    return PythonProfile()


# ── Metadata & Attributes ─────────────────────────────────────────────────────


class TestPythonProfileAttributes:
    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_profile_attributes(self, py_profile):
        assert py_profile.language == "python"
        assert py_profile.file_extension == ".py"
        assert py_profile.test_file_pattern == "test_*.py"
        assert py_profile.test_framework == "pytest"
        assert py_profile.mutation_tool == "mutmut"

    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_test_error_str(self):
        err = TestError(
            test_name="test_foo",
            error_type="AssertionError",
            error_message="1 != 2",
        )
        assert str(err) == "test_foo: AssertionError: 1 != 2"

    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_test_run_result_summary_and_flags(self):
        res = TestRunResult(
            exit_code=0,
            output="ok",
            passed_count=5,
            failed_count=2,
            error_count=1,
            errors=[TestError("t", "E", "m")],
        )
        assert res.has_errors is True
        assert res.is_clean is False
        summary = res.summary()
        assert "5 passed" in summary
        assert "2 failed" in summary
        assert "1 errors" in summary

        empty_res = TestRunResult(exit_code=0, output="")
        assert empty_res.summary() == "no results"


# ── Code Analysis & Syntax ────────────────────────────────────────────────────


class TestPythonProfileSyntaxAndAnalysis:
    @pytest.mark.lmtrust(layer="L1", direction="D3")
    def test_validate_syntax_valid(self, py_profile):
        assert py_profile.validate_syntax("def foo():\n    return 42\n") is True

    @pytest.mark.lmtrust(layer="L2", direction="D4")
    def test_validate_syntax_invalid(self, py_profile):
        assert py_profile.validate_syntax("def foo( broken syntax") is False

    @pytest.mark.lmtrust(layer="L1", direction="D3")
    def test_count_test_functions(self, py_profile):
        code = (
            "def test_one(): pass\n"
            "def test_two(): pass\n"
            "def helper(): pass\n"
        )
        assert py_profile.count_test_functions(code) == 2

    @pytest.mark.lmtrust(layer="L1", direction="D3")
    def test_extract_markers(self, py_profile):
        code = (
            "@pytest.mark.lmtrust(layer='L0', direction='D1')\n"
            "def test_sample(): pass\n"
        )
        markers = py_profile.extract_markers(code)
        assert markers == [("L0", "D1")]

    @pytest.mark.lmtrust(layer="L1", direction="D3")
    def test_check_undefined_names(self, py_profile):
        code = "def test_x():\n    return unknown_var + 1\n"
        names = py_profile.check_undefined_names(code)
        assert any("unknown_var" in name for name in names)


# ── Source Analysis & Function Extraction ─────────────────────────────────────


class TestPythonProfileSourceAnalysis:
    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_extract_functions(self, py_profile):
        source = (
            "def top_func(a, b: int = 1) -> bool:\n"
            "    return True\n\n"
            "class MyClass:\n"
            "    def method_one(self, x):\n"
            "        pass\n"
        )
        funcs = py_profile.extract_functions(source, filename="sample.py")
        assert len(funcs) == 2
        assert funcs[0].name == "top_func"
        assert funcs[1].name == "method_one"
        assert funcs[1].is_method is True
        assert funcs[1].class_name == "MyClass"

    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_auto_detect_layers(self, py_profile):
        source = (
            "class Calculator:\n"
            "    def add(self, a, b):\n"
            "        return a + b\n"
        )
        layers = py_profile.auto_detect_layers(source)
        assert isinstance(layers, list)
        assert len(layers) > 0
        assert "L0" in layers

    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_all_function_names(self, py_profile):
        source = (
            "def first(): pass\n"
            "class Service:\n"
            "    def serve(self): pass\n"
        )
        names = py_profile.all_function_names(source)
        assert "first" in names
        assert "Service.serve" in names

    @pytest.mark.lmtrust(layer="L2", direction="D4")
    def test_all_function_names_syntax_error(self, py_profile):
        names = py_profile.all_function_names("def broken(:")
        assert names == []

    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_functions_containing_lines(self, py_profile):
        source = (
            "def outer(x):\n"  # line 1
            "    y = x + 1\n"  # line 2
            "    return y\n\n"  # line 3
            "class Engine:\n"  # line 5
            "    def start(self):\n"  # line 6
            "        self.running = True\n"  # line 7
        )
        funcs = py_profile.functions_containing_lines(source, [2, 7])
        assert "outer" in funcs
        assert "Engine.start" in funcs

    @pytest.mark.lmtrust(layer="L2", direction="D4")
    def test_functions_containing_lines_syntax_error(self, py_profile):
        funcs = py_profile.functions_containing_lines("broken def (", [1, 2])
        assert funcs == []


# ── Import Derivation & Templates ─────────────────────────────────────────────


class TestPythonProfileDerivations:
    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_derive_import_with_src(self, py_profile):
        imp = py_profile.derive_import("src/lmtrust/coverage.py")
        assert imp == "from lmtrust.coverage import *"

    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_derive_import_without_src(self, py_profile):
        imp = py_profile.derive_import("my_standalone_module.py")
        assert imp == "import my_standalone_module"

    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_generation_prompt_suffix(self, py_profile):
        suffix = py_profile.generation_prompt_suffix("from lmtrust.cache import *")
        assert "from lmtrust.cache import *" in suffix
        assert py_profile.generation_prompt_suffix("") == ""

    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_system_prompt(self, py_profile):
        prompt = py_profile.system_prompt()
        assert "blind spot" in prompt.lower()

    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_test_template(self, py_profile):
        funcs = [FunctionInfo(name="calc", params=["x", "y"], is_method=False)]
        skeleton = py_profile.test_template(funcs, ["L0", "L1"], "calc_mod")
        assert "TestSmoke" in skeleton
        assert "def test_calc" in skeleton


# ── Test Execution & Runtime Healing ──────────────────────────────────────────


class TestPythonProfileExecution:
    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_parse_coverage(self, py_profile):
        code = (
            "@pytest.mark.lmtrust(layer='L0', direction='D1')\n"
            "def test_foo(): pass\n"
        )
        items = py_profile.parse_coverage(code, filename="test_sample.py")
        assert len(items) == 1
        assert items[0].layer == "L0"
        assert items[0].direction == "D1"

    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_format_errors_for_healing(self, py_profile):
        err = TestError(
            test_name="test_bad_import",
            error_type="ModuleNotFoundError",
            error_message="No module named 'nonexistent'",
        )
        formatted = py_profile.format_errors_for_healing([err])
        assert "test_bad_import" in formatted
        assert "ModuleNotFoundError" in formatted

    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_runtime_heal_prompt(self, py_profile):
        err = TestError(
            test_name="test_err",
            error_type="NameError",
            error_message="name 'x' is not defined",
        )
        retry_prompt = py_profile.runtime_heal_prompt(
            test_output="ERROR in test_err",
            errors=[err],
            previous_code="def test_err(): x + 1",
            original_prompt="Generate tests for foo",
        )
        assert "runtime error" in retry_prompt.lower()
        assert "name 'x' is not defined" in retry_prompt

    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_run_tests_sandbox(self, py_profile, tmp_path):
        test_file = tmp_path / "test_simple.py"
        test_file.write_text("def test_ok(): assert 1 + 1 == 2\n", encoding="utf-8")
        result = py_profile.run_tests(test_file, timeout=10)
        assert result.exit_code == 0
        assert result.passed_count == 1
        assert result.is_clean is True

    @pytest.mark.lmtrust(layer="L4", direction="D4")
    def test_run_mutations_delegates_to_verify(self, py_profile, monkeypatch):
        import lmtrust.verify as verify_mod
        from lmtrust.verify import VerifyResult

        called = []

        def mock_run_mutmut(source, tests_dir="tests/", kill_threshold=0.5):
            called.append((source, tests_dir, kill_threshold))
            return VerifyResult(killed=10, survived=2)

        monkeypatch.setattr(verify_mod, "run_mutmut", mock_run_mutmut)
        res = py_profile.run_mutations("src/foo.py", tests_dir="tests/custom", kill_threshold=0.7)
        assert len(called) == 1
        assert called[0] == ("src/foo.py", "tests/custom", 0.7)
        assert res.killed == 10
