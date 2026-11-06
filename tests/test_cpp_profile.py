"""Tests for CppProfile — C++ language backend for LMTrust.

Two test tiers:
  1. Unit tests (mock _call_tool) — verify Python wrapping logic, no tool execution needed.
  2. Integration tests (real lmtrust-cpp tool) — verify actual C++ analysis via built lmtrust-cpp binary.
"""

import json
import subprocess
from pathlib import Path

import pytest

from lmtrust.profiles import get_profile, detect_language
from lmtrust.profiles.cpp import CppProfile
from lmtrust.profile import FunctionInfo, TestError, TestRunResult


# ─── Fixtures ─────────────────────────────────────────────────────────────────

@pytest.fixture
def profile():
    return CppProfile()


@pytest.fixture
def sample_cpp_source():
    """A sample C++ source file with functions, classes, and methods."""
    return """\
#include <iostream>
#include <fstream>
#include <future>

class Calculator {
private:
    int counter;

public:
    Calculator() : counter(0) {}

    int add(int a, int b) {
        return a + b;
    }

    double divide(double a, double b) {
        return a / b;
    }

    std::future<int> compute_async(int x) {
        return std::async(std::launch::async, [x]() { return x * 2; });
    }
};

int square(int n) {
    return n * n;
}
"""


@pytest.fixture
def sample_cpp_tests():
    """A sample C++ test file with GoogleTest test cases and lmtrust markers."""
    return """\
#include <gtest/gtest.h>
#include "calculator.h"

TEST(TestSmoke, AddReturnsSum) {
    // [[lmtrust(layer = "L0", direction = "D1")]]
    Calculator calc;
    int result = calc.add(2, 3);
    EXPECT_EQ(result, 5);
}

TEST(TestEdgeCases, DivideByZero) {
    // [[lmtrust(layer = "L2", direction = "D1")]]
    Calculator calc;
    double result = calc.divide(10.0, 0.0);
}

TEST(TestEdgeCases, DivideOverflow) {
    Calculator calc;
    double result = calc.divide(1e300, 1.0);
}
"""


# ─── Tool availability check ──────────────────────────────────────────────────

def _tool_available() -> bool:
    """Check if lmtrust-cpp tool binary is built and available."""
    project_dir = Path(__file__).resolve().parent.parent / "lmtrust-cpp"
    for build_type in ("release", "debug"):
        for name in ("lmtrust-cpp.exe", "lmtrust-cpp"):
            bin_path = project_dir / "target" / build_type / name
            if bin_path.exists():
                return True
    return False


skip_no_tool = pytest.mark.skipif(
    not _tool_available(),
    reason="lmtrust-cpp tool not built — run 'cargo build --release' in lmtrust-cpp/",
)


# ═══════════════════════════════════════════════════════════════════════════════
# TIER 1: UNIT TESTS (mock _call_tool — no external execution required)
# ═══════════════════════════════════════════════════════════════════════════════

class TestUnitSmoke:
    """L0: Basic instantiation and identity."""

    def test_profile_instantiable(self, profile):
        assert profile is not None

    def test_language_attribute(self, profile):
        assert profile.language == "cpp"

    def test_file_extension(self, profile):
        assert profile.file_extension == ".cpp"

    def test_test_file_pattern(self, profile):
        assert profile.test_file_pattern == "*_test.cpp"

    def test_test_framework(self, profile):
        assert profile.test_framework == "GoogleTest"

    def test_mutation_tool(self, profile):
        assert profile.mutation_tool == "Mull"

    def test_get_profile_cpp(self):
        p = get_profile("cpp")
        assert isinstance(p, CppProfile)

    def test_get_profile_cplusplus(self):
        p = get_profile("c++")
        assert isinstance(p, CppProfile)

    def test_detect_language_cpp_extensions(self):
        assert detect_language("src/calculator.cpp") == "cpp"
        assert detect_language("src/calculator.cc") == "cpp"
        assert detect_language("src/calculator.cxx") == "cpp"
        assert detect_language("src/calculator.hpp") == "cpp"
        assert detect_language("src/calculator.h") == "cpp"
        assert detect_language("src/CALCULATOR.CPP") == "cpp"

    def test_detect_language_unsupported(self):
        with pytest.raises(ValueError, match="Cannot detect language"):
            detect_language("file.xyz")

    def test_get_profile_unsupported_language(self):
        with pytest.raises(ValueError, match="Unsupported language"):
            get_profile("ruby")

    def test_cpp_profile_satisfies_protocol(self, profile):
        required_methods = [
            "parse_coverage", "run_tests", "format_errors_for_healing",
            "run_mutations", "validate_syntax", "count_test_functions",
            "extract_markers", "check_undefined_names", "extract_functions",
            "auto_detect_layers", "all_function_names",
            "functions_containing_lines", "system_prompt",
            "generation_prompt_suffix", "test_template", "derive_import",
            "runtime_heal_prompt",
        ]
        for method in required_methods:
            assert hasattr(profile, method), f"Missing method: {method}"

    def test_cpp_profile_attributes(self, profile):
        assert hasattr(profile, "language")
        assert hasattr(profile, "file_extension")
        assert hasattr(profile, "test_file_pattern")
        assert hasattr(profile, "test_framework")
        assert hasattr(profile, "mutation_tool")


class TestUnitWrapping:
    """L1: Verify Python wrapping logic — JSON -> dataclass conversion."""

    def test_validate_syntax_true(self, profile, monkeypatch):
        monkeypatch.setattr(
            profile, "_call_tool",
            lambda cmd, src, extra=None: {"valid": True, "errors": []}
        )
        assert profile.validate_syntax("int add(int a, int b) { return a + b; }") is True

    def test_validate_syntax_false(self, profile, monkeypatch):
        monkeypatch.setattr(
            profile, "_call_tool",
            lambda cmd, src, extra=None: {"valid": False, "errors": ["unbalanced braces"]}
        )
        assert profile.validate_syntax("void invalid {") is False

    def test_validate_syntax_empty_no_tool_call(self, profile, monkeypatch):
        called = []
        monkeypatch.setattr(
            profile, "_call_tool",
            lambda cmd, src, extra=None: called.append(cmd) or {"valid": True, "errors": []}
        )
        assert profile.validate_syntax("") is False
        assert called == []

    def test_validate_syntax_whitespace_no_tool_call(self, profile, monkeypatch):
        called = []
        monkeypatch.setattr(
            profile, "_call_tool",
            lambda cmd, src, extra=None: called.append(cmd) or {"valid": True, "errors": []}
        )
        assert profile.validate_syntax("   \n\t  ") is False
        assert called == []

    def test_count_test_functions_returns_int(self, profile, monkeypatch):
        monkeypatch.setattr(
            profile, "_call_tool",
            lambda cmd, src, extra=None: {"count": 5}
        )
        assert profile.count_test_functions("code") == 5

    def test_count_test_functions_none_raises(self, profile):
        with pytest.raises(TypeError, match="code must be a string"):
            profile.count_test_functions(None)

    def test_extract_markers_returns_tuples(self, profile, monkeypatch):
        monkeypatch.setattr(
            profile, "_call_tool",
            lambda cmd, src, extra=None: [
                {"layer": "L0", "direction": "D1"},
                {"layer": "L2", "direction": "D1"},
            ]
        )
        markers = profile.extract_markers("code")
        assert isinstance(markers, list)
        assert ("L0", "D1") in markers
        assert ("L2", "D1") in markers
        for m in markers:
            assert isinstance(m, tuple)
            assert len(m) == 2

    def test_extract_functions_returns_function_info(self, profile, monkeypatch):
        monkeypatch.setattr(
            profile, "_call_tool",
            lambda cmd, src, extra=None: [
                {"name": "add", "params": ["a", "b"], "isMethod": True,
                 "className": "Calculator", "lineno": 10, "isAsync": False},
                {"name": "compute_async", "params": ["x"], "isMethod": True,
                 "className": "Calculator", "lineno": 18, "isAsync": True},
            ]
        )
        funcs = profile.extract_functions("source")
        assert len(funcs) == 2
        assert isinstance(funcs[0], FunctionInfo)
        assert funcs[0].name == "add"
        assert funcs[0].params == ["a", "b"]
        assert funcs[0].is_method is True
        assert funcs[0].class_name == "Calculator"
        assert funcs[0].lineno == 10
        assert funcs[0].is_async is False
        assert funcs[1].name == "compute_async"
        assert funcs[1].is_async is True

    def test_all_function_names_returns_list_of_str(self, profile, monkeypatch):
        monkeypatch.setattr(
            profile, "_call_tool",
            lambda cmd, src, extra=None: ["Calculator::add", "square"]
        )
        names = profile.all_function_names("source")
        assert names == ["Calculator::add", "square"]
        for n in names:
            assert isinstance(n, str)

    def test_functions_containing_lines_passes_lines_arg(self, profile, monkeypatch):
        captured = []
        def mock(cmd, src, extra=None):
            captured.append(extra)
            return ["Calculator::add"]
        monkeypatch.setattr(profile, "_call_tool", mock)
        result = profile.functions_containing_lines("source", [10, 11])
        assert result == ["Calculator::add"]
        assert captured[0] == ["--lines", "10,11"]

    def test_auto_detect_layers_returns_list_of_str(self, profile, monkeypatch):
        monkeypatch.setattr(
            profile, "_call_tool",
            lambda cmd, src, extra=None: ["L0", "L1", "L2", "L5"]
        )
        layers = profile.auto_detect_layers("source")
        assert layers == ["L0", "L1", "L2", "L5"]

    def test_parse_coverage_returns_test_items(self, profile, monkeypatch):
        monkeypatch.setattr(
            profile, "_call_tool",
            lambda cmd, src, extra=None: [
                {"name": "TestSmoke.AddReturnsSum", "className": "TestSmoke", "layer": "L0",
                 "direction": "D1", "source": "marker", "lineno": 4,
                 "targetFunctions": ["add"]},
            ]
        )
        from lmtrust.coverage import TestItem
        items = profile.parse_coverage("test_source")
        assert len(items) == 1
        assert isinstance(items[0], TestItem)
        assert items[0].name == "TestSmoke.AddReturnsSum"
        assert items[0].class_name == "TestSmoke"
        assert items[0].layer == "L0"
        assert items[0].direction == "D1"
        assert items[0].source == "marker"
        assert items[0].target_functions == ("add",)

    def test_parse_coverage_empty_response(self, profile, monkeypatch):
        monkeypatch.setattr(
            profile, "_call_tool",
            lambda cmd, src, extra=None: []
        )
        assert profile.parse_coverage("source") == []

    def test_tool_failure_raises_runtime_error(self, profile, monkeypatch):
        def failing(cmd, src, extra=None):
            raise RuntimeError("lmtrust-cpp failed: error message")
        monkeypatch.setattr(profile, "_call_tool", failing)
        with pytest.raises(RuntimeError, match="lmtrust-cpp failed"):
            profile.validate_syntax("code")


class TestUnitPythonOnly:
    """L1: Python-only methods."""

    def test_check_undefined_names_always_empty(self, profile):
        assert profile.check_undefined_names("int x = undefined_var;") == []

    def test_system_prompt_returns_str(self, profile):
        prompt = profile.system_prompt()
        assert isinstance(prompt, str)
        assert len(prompt) > 100

    def test_system_prompt_mentions_cpp_and_gtest(self, profile):
        prompt = profile.system_prompt()
        assert "c++" in prompt.lower() or "C++" in prompt
        assert "GoogleTest" in prompt or "TEST(" in prompt

    def test_system_prompt_no_python(self, profile):
        prompt = profile.system_prompt()
        assert "pytest" not in prompt.lower()
        assert "def test_" not in prompt

    def test_generation_prompt_suffix_returns_str(self, profile):
        suffix = profile.generation_prompt_suffix('#include "calculator.h"')
        assert isinstance(suffix, str)
        assert "calculator.h" in suffix
        assert "cpp" in suffix

    def test_generation_prompt_suffix_empty(self, profile):
        assert profile.generation_prompt_suffix("") == ""

    def test_derive_import_returns_str(self, profile):
        result = profile.derive_import("src/calculator.cpp")
        assert isinstance(result, str)
        assert result == '#include "calculator.h"'

    def test_derive_import_nested(self, profile):
        result = profile.derive_import("src/math/calculator.cpp")
        assert result == '#include "math/calculator.h"'

    def test_runtime_heal_prompt_returns_str(self, profile):
        errors = [TestError("TestSmoke.Add", "AssertionFailure", "failure message")]
        result = profile.runtime_heal_prompt("output", errors, "code", "prompt")
        assert isinstance(result, str)
        assert "cpp" in result.lower()

    def test_format_errors_for_healing_returns_str(self, profile):
        errors = [TestError("TestSmoke.Add", "AssertionFailure", "failure message")]
        result = profile.format_errors_for_healing(errors)
        assert "TestSmoke.Add" in result
        assert "failure message" in result

    def test_format_errors_empty(self, profile):
        result = profile.format_errors_for_healing([])
        assert "No specific errors" in result

    def test_test_template_generates_cpp(self, profile):
        funcs = [FunctionInfo(name="add", params=["a", "b"], is_method=False)]
        template = profile.test_template(funcs, ["L0", "L2"], "calculator")
        assert "#include <gtest/gtest.h>" in template
        assert '#include "calculator.h"' in template
        assert "TEST(" in template


class TestUnitTestExecution:
    """L1: Test execution and mutation testing — mock subprocess."""

    def test_run_tests_no_cmakelists(self, profile, tmp_path):
        result = profile.run_tests(str(tmp_path / "test.cpp"))
        assert result.exit_code == -1
        assert result.error_count == 1
        assert "No CMakeLists.txt found" in result.errors[0].error_message

    def test_parse_gtest_output_summary(self, profile):
        output = """
[==========] Running 5 tests from 2 test suites.
[----------] Global test environment set-up.
[----------] 3 tests from TestSmoke
[ RUN      ] TestSmoke.Add
[       OK ] TestSmoke.Add (0 ms)
[----------] 2 tests from TestEdgeCases
[ RUN      ] TestEdgeCases.Divide
[       OK ] TestEdgeCases.Divide (0 ms)
[==========] 5 tests from 2 test suites ran. (1 ms total)
[  PASSED  ] 5 tests.
"""
        result = profile._parse_gtest_output(output, 0)
        assert result.passed_count == 5
        assert result.failed_count == 0

    def test_parse_gtest_output_failures(self, profile):
        output = """
[==========] Running 3 tests from 2 test suites.
[----------] 2 tests from TestSmoke
[ RUN      ] TestSmoke.Add
[       OK ] TestSmoke.Add (0 ms)
[----------] 1 test from TestEdgeCases
[ RUN      ] TestEdgeCases.DivideByZero
test.cpp:25: Failure
Expected equality of these values:
  result
    Which is: 0
  10
[  FAILED  ] TestEdgeCases.DivideByZero (0 ms)
[==========] 3 tests from 2 test suites ran. (1 ms total)
[  PASSED  ] 2 tests.
[  FAILED  ] 1 test, listed below:
[  FAILED  ] TestEdgeCases.DivideByZero
"""
        result = profile._parse_gtest_output(output, 1)
        assert result.failed_count == 1
        assert result.passed_count == 2
        assert result.error_count == 1
        assert any("TestEdgeCases.DivideByZero" in e.test_name for e in result.errors)

    def test_run_mutations_no_cmakelists(self, profile, tmp_path):
        result = profile.run_mutations(str(tmp_path / "source.cpp"))
        assert result.kill_score == 0.0
        assert "No CMakeLists.txt" in result.raw_output


# ═══════════════════════════════════════════════════════════════════════════════
# TIER 2: INTEGRATION TESTS (real lmtrust-cpp tool)
# ═══════════════════════════════════════════════════════════════════════════════

@skip_no_tool
class TestIntegrationAnalysis:
    """L1/L2/L4: Verify C++ analysis with real lmtrust-cpp tool."""

    def test_validate_syntax_valid_fn(self, profile):
        assert profile.validate_syntax("int add(int a, int b) { return a + b; }") is True

    def test_validate_syntax_valid_class(self, profile, sample_cpp_source):
        assert profile.validate_syntax(sample_cpp_source) is True

    def test_validate_syntax_unbalanced_braces(self, profile):
        assert profile.validate_syntax("void broken() {") is False

    def test_validate_syntax_no_declarations(self, profile):
        assert profile.validate_syntax("xyz = 42;") is False

    def test_count_test_functions_empty(self, profile):
        assert profile.count_test_functions("") == 0

    def test_count_test_functions_no_tests(self, profile, sample_cpp_source):
        assert profile.count_test_functions(sample_cpp_source) == 0

    def test_count_test_functions_with_tests(self, profile, sample_cpp_tests):
        result = profile.count_test_functions(sample_cpp_tests)
        assert result == 3

    def test_extract_markers_empty(self, profile):
        assert profile.extract_markers("") == []

    def test_extract_markers_with_markers(self, profile, sample_cpp_tests):
        markers = profile.extract_markers(sample_cpp_tests)
        assert ("L0", "D1") in markers
        assert ("L2", "D1") in markers

    def test_extract_functions_empty(self, profile):
        assert profile.extract_functions("") == []

    def test_extract_functions_sample_source(self, profile, sample_cpp_source):
        funcs = profile.extract_functions(sample_cpp_source)
        names = [f.name for f in funcs]
        assert "add" in names
        assert "divide" in names
        assert "compute_async" in names
        assert "square" in names

        add_fn = next(f for f in funcs if f.name == "add")
        assert add_fn.is_method is True
        assert add_fn.class_name == "Calculator"

        async_fn = next(f for f in funcs if f.name == "compute_async")
        assert async_fn.is_async is True

        sq_fn = next(f for f in funcs if f.name == "square")
        assert sq_fn.is_method is False

    def test_all_function_names_qualified(self, profile, sample_cpp_source):
        names = profile.all_function_names(sample_cpp_source)
        assert "Calculator::add" in names
        assert "Calculator::divide" in names
        assert "Calculator::compute_async" in names
        assert "square" in names

    def test_functions_containing_lines(self, profile, sample_cpp_source):
        names = profile.functions_containing_lines(sample_cpp_source, [13])
        assert "Calculator::add" in names

    def test_auto_detect_layers(self, profile, sample_cpp_source):
        layers = profile.auto_detect_layers(sample_cpp_source)
        assert "L0" in layers
        assert "L1" in layers
        assert "L5" in layers
        assert "L2" in layers

    def test_parse_coverage_sample_tests(self, profile, sample_cpp_tests):
        items = profile.parse_coverage(sample_cpp_tests)
        assert len(items) == 3
        marker_items = [i for i in items if i.source == "marker"]
        assert len(marker_items) == 2
        inferred_items = [i for i in items if i.source == "inferred"]
        assert len(inferred_items) == 1
        assert inferred_items[0].layer == "L2"
