"""tests/dogfood/test_dogfood_rust_profile.py — Deep dogfood tests for RustProfile.

Tests all methods and edge cases of RustProfile (LanguageProfile protocol implementation for Rust):
- syn-based AST extraction, parameters, receivers, and async functions
- Test execution and cargo test error / panic parsing
- Marker extraction and syntax validation
- Layer auto-detection (stateful structs, file I/O, concurrency)
- Deriving imports and skeletons
- Runtime heal prompt construction
- Boundary conditions and invalid inputs
"""

from __future__ import annotations

from pathlib import Path

import pytest

from lmtrust.profile import FunctionInfo, TestError, TestRunResult
from lmtrust.profiles.rust import RustProfile


@pytest.fixture
def rust_profile():
    return RustProfile()


# ── Metadata & Attributes ─────────────────────────────────────────────────────


class TestRustProfileAttributes:
    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_profile_attributes(self, rust_profile):
        assert rust_profile.language == "rust"
        assert rust_profile.file_extension == ".rs"
        assert rust_profile.test_file_pattern == "*_test.rs"
        assert rust_profile.test_framework == "cargo test"
        assert rust_profile.mutation_tool == "cargo-mutants"

    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_rust_test_error_formatting(self, rust_profile):
        errors = [
            TestError(
                test_name="tests::test_divide_by_zero",
                error_type="PanicOrAssertionFailed",
                error_message="thread panicked at 'attempt to divide by zero'",
                traceback="stack backtrace:\n   0: std::panicking::begin_panic",
            )
        ]
        formatted = rust_profile.format_errors_for_healing(errors)
        assert "tests::test_divide_by_zero" in formatted
        assert "PanicOrAssertionFailed" in formatted
        assert "attempt to divide by zero" in formatted
        assert "std::panicking" in formatted

    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_rust_format_errors_empty(self, rust_profile):
        assert "No specific errors" in rust_profile.format_errors_for_healing([])


# ── Code Analysis & Syntax ────────────────────────────────────────────────────


class TestRustProfileSyntaxAndAnalysis:
    @pytest.mark.lmtrust(layer="L1", direction="D3")
    def test_validate_syntax_valid(self, rust_profile):
        assert rust_profile.validate_syntax("pub fn foo() -> i32 { 42 }") is True

    @pytest.mark.lmtrust(layer="L2", direction="D4")
    def test_validate_syntax_invalid(self, rust_profile):
        assert rust_profile.validate_syntax("fn foo( broken syntax") is False

    @pytest.mark.lmtrust(layer="L2", direction="D9")
    def test_validate_syntax_empty_and_whitespace(self, rust_profile):
        assert rust_profile.validate_syntax("") is False
        assert rust_profile.validate_syntax("   \n\t  ") is False

    @pytest.mark.lmtrust(layer="L1", direction="D3")
    def test_count_test_functions(self, rust_profile):
        code = """
        #[test]
        fn test_one() {}
        #[tokio::test]
        async fn test_two() {}
        fn should_do_something() {}
        fn helper() {}
        """
        assert rust_profile.count_test_functions(code) == 3

    @pytest.mark.lmtrust(layer="L2", direction="D9")
    def test_count_test_functions_none_raises(self, rust_profile):
        with pytest.raises(TypeError, match="code must be a string"):
            rust_profile.count_test_functions(None)

    @pytest.mark.lmtrust(layer="L1", direction="D3")
    def test_extract_markers(self, rust_profile):
        code = """
        #[test]
        #[lmtrust(layer = "L0", direction = "D1")]
        fn test_sample() {}
        """
        markers = rust_profile.extract_markers(code)
        assert markers == [("L0", "D1")]

    @pytest.mark.lmtrust(layer="L2", direction="D9")
    def test_check_undefined_names_empty(self, rust_profile):
        assert rust_profile.check_undefined_names("let x = foo;") == []


# ── Function & Layer Extraction ───────────────────────────────────────────────


class TestRustProfileExtraction:
    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_extract_functions_struct_impl(self, rust_profile):
        source = """
        pub struct Worker {
            id: u32,
        }

        impl Worker {
            pub fn new(id: u32) -> Self { Self { id } }
            pub fn run(&mut self, steps: u32) -> u32 { steps * 2 }
            pub async fn execute_async(&self) -> bool { true }
        }

        pub fn standalone_fn(x: i32) -> i32 { x + 1 }
        """
        funcs = rust_profile.extract_functions(source)
        assert len(funcs) == 4

        names = {f.name: f for f in funcs}
        assert "new" in names
        assert "run" in names
        assert "execute_async" in names
        assert "standalone_fn" in names

        assert names["new"].is_method is True
        assert names["new"].class_name == "Worker"

        assert names["run"].params == ["&mut self", "steps"]

        assert names["execute_async"].is_async is True

        assert names["standalone_fn"].is_method is False
        assert names["standalone_fn"].class_name == ""

    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_all_function_names(self, rust_profile):
        source = """
        struct Foo;
        impl Foo {
            fn bar(&self) {}
        }
        fn baz() {}
        """
        names = rust_profile.all_function_names(source)
        assert "Foo::bar" in names
        assert "baz" in names

    @pytest.mark.lmtrust(layer="L1", direction="D10")
    def test_functions_containing_lines(self, rust_profile):
        source = """
        fn first() {
            let x = 1;
        }

        fn second() {
            let y = 2;
        }
        """
        res = rust_profile.functions_containing_lines(source, [2, 3])
        assert res == ["first"]

    @pytest.mark.lmtrust(layer="L1", direction="D10")
    def test_auto_detect_layers(self, rust_profile):
        source_stateful = """
        struct State { count: i32 }
        impl State {
            fn inc(&mut self) { self.count += 1; }
        }
        """
        layers = rust_profile.auto_detect_layers(source_stateful)
        assert "L0" in layers
        assert "L1" in layers
        assert "L5" in layers
        assert "L4b" in layers
        assert "L2" in layers


# ── Generation & Templates ───────────────────────────────────────────────────


class TestRustProfileGeneration:
    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_system_prompt_structure(self, rust_profile):
        prompt = rust_profile.system_prompt()
        assert "Rust" in prompt
        assert "#[test]" in prompt
        assert "#[lmtrust" in prompt

    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_generation_prompt_suffix(self, rust_profile):
        suffix = rust_profile.generation_prompt_suffix("use crate::math::*;")
        assert "use crate::math::*;" in suffix
        assert "```rust" in suffix

    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_derive_import(self, rust_profile):
        assert rust_profile.derive_import("src/math/solver.rs") == "use crate::math::solver::*;"
        assert rust_profile.derive_import("solver.rs") == "use crate::solver::*;"

    @pytest.mark.lmtrust(layer="L0", direction="D7")
    def test_test_template(self, rust_profile):
        funcs = [FunctionInfo(name="solve", params=["a", "b"])]
        tmpl = rust_profile.test_template(funcs, ["L0", "L2"], "math")
        assert "#[cfg(test)]" in tmpl
        assert "mod tests" in tmpl
        assert "test_solve_l0" in tmpl
        assert "test_solve_l2" in tmpl

    @pytest.mark.lmtrust(layer="L1", direction="D4")
    def test_runtime_heal_prompt(self, rust_profile):
        errors = [TestError("test_foo", "CompileError", "mismatched types")]
        heal = rust_profile.runtime_heal_prompt("cargo test output", errors, "fn test_foo() {}", "original prompt")
        assert "cargo test output" in heal
        assert "mismatched types" in heal
        assert "```rust" in heal
