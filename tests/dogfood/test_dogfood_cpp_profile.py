"""tests/dogfood/test_dogfood_cpp_profile.py — Deep dogfood tests for CppProfile.

Tests all methods and edge cases of CppProfile (LanguageProfile protocol implementation for C++):
- AST extraction, classes, methods, parameters, and async functions
- Test execution and GoogleTest / CTest error parsing
- Marker extraction and syntax validation
- Layer auto-detection (classes, member fields, file I/O, concurrency)
- Deriving includes and skeletons
- Runtime heal prompt construction
- Boundary conditions and invalid inputs
"""

from __future__ import annotations

from pathlib import Path

import pytest

from lmtrust.profile import FunctionInfo, TestError, TestRunResult
from lmtrust.profiles.cpp import CppProfile


@pytest.fixture
def cpp_profile():
    return CppProfile()


# ── Metadata & Attributes ─────────────────────────────────────────────────────


class TestCppProfileAttributes:
    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_profile_attributes(self, cpp_profile):
        assert cpp_profile.language == "cpp"
        assert cpp_profile.file_extension == ".cpp"
        assert cpp_profile.test_file_pattern == "*_test.cpp"
        assert cpp_profile.test_framework == "GoogleTest"
        assert cpp_profile.mutation_tool == "Mull"

    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_cpp_test_error_formatting(self, cpp_profile):
        errors = [
            TestError(
                test_name="TestSuite.TestCase",
                error_type="AssertionFailure",
                error_message="Value of: result Actual: 0 Expected: 10",
                traceback="test.cpp:42: Failure",
            )
        ]
        formatted = cpp_profile.format_errors_for_healing(errors)
        assert "TestSuite.TestCase" in formatted
        assert "AssertionFailure" in formatted
        assert "Value of: result" in formatted
        assert "test.cpp:42" in formatted

    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_cpp_format_errors_empty(self, cpp_profile):
        assert "No specific errors" in cpp_profile.format_errors_for_healing([])


# ── Code Analysis & Syntax ────────────────────────────────────────────────────


class TestCppProfileSyntaxAndAnalysis:
    @pytest.mark.lmtrust(layer="L1", direction="D3")
    def test_validate_syntax_valid(self, cpp_profile):
        assert cpp_profile.validate_syntax("int add(int a, int b) { return a + b; }") is True

    @pytest.mark.lmtrust(layer="L2", direction="D4")
    def test_validate_syntax_invalid(self, cpp_profile):
        assert cpp_profile.validate_syntax("int foo( { broken syntax") is False

    @pytest.mark.lmtrust(layer="L2", direction="D9")
    def test_validate_syntax_empty_and_whitespace(self, cpp_profile):
        assert cpp_profile.validate_syntax("") is False
        assert cpp_profile.validate_syntax("   \n\t  ") is False

    @pytest.mark.lmtrust(layer="L1", direction="D3")
    def test_count_test_functions(self, cpp_profile):
        code = """
        TEST(Suite1, TestA) {}
        TEST_F(Suite1, TestB) {}
        TEST_CASE("Catch2Test", "[tag]") {}
        void helper() {}
        """
        assert cpp_profile.count_test_functions(code) == 3

    @pytest.mark.lmtrust(layer="L2", direction="D9")
    def test_count_test_functions_none_raises(self, cpp_profile):
        with pytest.raises(TypeError, match="code must be a string"):
            cpp_profile.count_test_functions(None)

    @pytest.mark.lmtrust(layer="L1", direction="D3")
    def test_extract_markers(self, cpp_profile):
        code = """
        TEST(TestSmoke, Add) {
            // [[lmtrust(layer = "L0", direction = "D1")]]
        }
        """
        markers = cpp_profile.extract_markers(code)
        assert markers == [("L0", "D1")]

    @pytest.mark.lmtrust(layer="L2", direction="D9")
    def test_check_undefined_names_empty(self, cpp_profile):
        assert cpp_profile.check_undefined_names("int x = foo;") == []


# ── Function & Layer Extraction ───────────────────────────────────────────────


class TestCppProfileExtraction:
    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_extract_functions_class(self, cpp_profile):
        source = """
        class Engine {
        private:
            int speed;
        public:
            Engine() : speed(0) {}
            void accelerate(int delta) { speed += delta; }
            int get_speed() const { return speed; }
            std::future<bool> check_async() { return std::async([]() { return true; }); }
        };

        int global_helper(int x) { return x * 2; }
        """
        funcs = cpp_profile.extract_functions(source)
        assert len(funcs) == 5

        names = {f.name: f for f in funcs}
        assert "Engine" in names
        assert "accelerate" in names
        assert "get_speed" in names
        assert "check_async" in names
        assert "global_helper" in names

        assert names["accelerate"].is_method is True
        assert names["accelerate"].class_name == "Engine"
        assert names["accelerate"].params == ["delta"]

        assert names["check_async"].is_async is True

        assert names["global_helper"].is_method is False
        assert names["global_helper"].class_name == ""

    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_all_function_names(self, cpp_profile):
        source = """
        class Foo {
        public:
            void bar() {}
        };
        void baz() {}
        """
        names = cpp_profile.all_function_names(source)
        assert "Foo::bar" in names
        assert "baz" in names

    @pytest.mark.lmtrust(layer="L1", direction="D10")
    def test_functions_containing_lines(self, cpp_profile):
        source = """
        void first() {
            int x = 1;
        }

        void second() {
            int y = 2;
        }
        """
        res = cpp_profile.functions_containing_lines(source, [2, 3])
        assert res == ["first"]

    @pytest.mark.lmtrust(layer="L1", direction="D10")
    def test_auto_detect_layers(self, cpp_profile):
        source_stateful = """
        class State {
        private:
            int count;
        public:
            void inc() { count++; }
        };
        """
        layers = cpp_profile.auto_detect_layers(source_stateful)
        assert "L0" in layers
        assert "L1" in layers
        assert "L5" in layers
        assert "L4b" in layers
        assert "L2" in layers


# ── Generation & Templates ───────────────────────────────────────────────────


class TestCppProfileGeneration:
    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_system_prompt_structure(self, cpp_profile):
        prompt = cpp_profile.system_prompt()
        assert "GoogleTest" in prompt or "C++" in prompt
        assert "TEST(" in prompt

    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_generation_prompt_suffix(self, cpp_profile):
        suffix = cpp_profile.generation_prompt_suffix('#include "math.h"')
        assert '#include "math.h"' in suffix
        assert "```cpp" in suffix

    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_derive_import(self, cpp_profile):
        assert cpp_profile.derive_import("src/math/solver.cpp") == '#include "math/solver.h"'
        assert cpp_profile.derive_import("solver.h") == '#include "solver.h"'

    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_test_template(self, cpp_profile):
        funcs = [FunctionInfo(name="solve", params=["a", "b"])]
        tmpl = cpp_profile.test_template(funcs, ["L0", "L2"], "math")
        assert "#include <gtest/gtest.h>" in tmpl
        assert '#include "math.h"' in tmpl
        assert "TEST(TestSmoke, solve_L0)" in tmpl
        assert "TEST(TestEdgeCases, solve_L2)" in tmpl

    @pytest.mark.lmtrust(layer="L1", direction="D4")
    def test_runtime_heal_prompt(self, cpp_profile):
        errors = [TestError("TestSmoke.Add", "CompileError", "undefined reference")]
        heal = cpp_profile.runtime_heal_prompt("ctest output", errors, "TEST(TestSmoke, Add) {}", "original prompt")
        assert "ctest output" in heal
        assert "undefined reference" in heal
        assert "```cpp" in heal
